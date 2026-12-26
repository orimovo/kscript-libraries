//! One PostgreSQL database for the workers of many hosts. The rows mean the
//! same as in the file of one host, see sqlite.rs.
//!
//! A write changes its own row first and the totals last, right before it
//! ends. Rows of other keys are only removed if nobody has them. So no two
//! writes wait for each other, and all of them share the totals only for a
//! moment.
use super::{Allowance, Entry, Limits, MAX_EVICTIONS, Result, Store};
use crate::tables::{Args, Fault, Step, Tables, schema};
use std::time::{Duration, Instant};

const STEPS: [&str; 2] = [
    "
    CREATE TABLE entries (
        key text PRIMARY KEY, value bytea NOT NULL,
        bytes bigint NOT NULL, expires_at timestamptz NOT NULL
    );
    CREATE INDEX entry_expiry ON entries (expires_at);
    CREATE TABLE locks (
        key text PRIMARY KEY, token text NOT NULL, expires_at timestamptz NOT NULL
    );
    CREATE INDEX lock_expiry ON locks (expires_at);
    CREATE TABLE limits (
        key text NOT NULL, per bigint NOT NULL, used bigint NOT NULL,
        expires_at timestamptz NOT NULL, PRIMARY KEY (key, per)
    );
    CREATE INDEX limit_expiry ON limits (expires_at);
    CREATE TABLE totals (
        kind text PRIMARY KEY, items bigint NOT NULL, bytes bigint NOT NULL
    );
    INSERT INTO totals VALUES ('entries',0,0), ('locks',0,0), ('limits',0,0);",
    "
    CREATE TABLE names (
        key text PRIMARY KEY REFERENCES entries (key) ON DELETE CASCADE,
        grp text NOT NULL, name text COLLATE \"C\" NOT NULL
    );
    CREATE INDEX name_group ON names (grp, name);",
];

/// Never leaves this file: the write would go over a bound.
const FULL: &str = "full";
/// Of making room and trying again.
const ROUNDS: usize = 4;
/// Of what ended, for each write that adds a row, at most once in `TIDY`.
const SWEEP: i64 = 1_000;
const TIDY: Duration = Duration::from_secs(1);

/// What a window has left, from 1 ms up.
macro_rules! left {
    () => {
        "greatest(ceil(extract(epoch FROM expires_at-clock_timestamp())*1000),1)::bigint"
    };
}
/// `$n` milliseconds from now.
macro_rules! later {
    ($n:literal) => {
        concat!(
            "clock_timestamp()+",
            $n,
            "::bigint*interval '1 millisecond'"
        )
    };
}
macro_rules! millis {
    () => {
        "floor(extract(epoch FROM expires_at)*1000)::bigint"
    };
}
/// Removes what has ended, except rows that a write has right now.
macro_rules! sweep {
    ($table:literal) => {
        concat!(
            "DELETE FROM ",
            $table,
            " WHERE ctid = ANY(ARRAY(SELECT ctid FROM ",
            $table,
            " WHERE expires_at<=statement_timestamp()
              ORDER BY expires_at LIMIT $1 FOR UPDATE SKIP LOCKED))"
        )
    };
}

type Outcome<T> = std::result::Result<T, Fault>;

pub(super) struct Postgres {
    tables: Tables,
    max: Limits,
    /// The last sweep of locks and of limits.
    swept: [Option<Instant>; 2],
}

#[derive(Clone, Copy)]
enum Keys {
    Locks,
    Limits,
}

impl Keys {
    const fn table(self) -> &'static str {
        match self {
            Self::Locks => "locks",
            Self::Limits => "limits",
        }
    }
}

/// Adds to the totals, or fails with `FULL` if that would pass `most`.
/// Nothing may wait after this until the transaction ends.
fn count(step: &mut Step<'_>, kind: &str, change: (i64, i64), most: (i64, i64)) -> Outcome<()> {
    if change == (0, 0) {
        return Ok(());
    }
    let changed = step.change(
        "UPDATE totals SET items=items+$2::bigint, bytes=bytes+$3::bigint
         WHERE kind=$1 AND ($2::bigint<=0 OR items+$2::bigint<=$4::bigint)
         AND ($3::bigint<=0 OR bytes+$3::bigint<=$5::bigint)",
        &[&kind, &change.0, &change.1, &most.0, &most.1],
    )?;
    if changed == 0 {
        return Err(FULL.into());
    }
    Ok(())
}

/// Keeps the key of a listed value beside its row.
fn list(step: &mut Step<'_>, entry: &Entry<'_>) -> Outcome<()> {
    if let Some((group, name)) = entry.named {
        step.change(
            "INSERT INTO names(key,grp,name) VALUES ($1,$2,$3)",
            &[&entry.key, &group, &name],
        )?;
    }
    Ok(())
}

/// The live value that won over this one, if there is one.
fn store(
    step: &mut Step<'_>,
    max: Limits,
    entry: &Entry<'_>,
    keep: bool,
) -> Outcome<Option<String>> {
    let size = entry.size();
    let row: Args<'_> = &[&entry.key, &entry.data.as_bytes(), &size, &entry.ttl];
    let most = (max.entries, max.bytes);
    // Again only if somebody else adds the same key at the same moment.
    for _ in 0..ROUNDS {
        let found = step.row(
            "SELECT bytes, expires_at>clock_timestamp() FROM entries WHERE key=$1 FOR UPDATE",
            &[&entry.key],
        )?;
        let Some(found) = found else {
            let added = step.change(
                concat!(
                    "INSERT INTO entries(key,value,bytes,expires_at) VALUES ($1,$2,$3,",
                    later!("$4"),
                    ") ON CONFLICT DO NOTHING"
                ),
                row,
            )?;
            if added == 0 {
                continue;
            }
            list(step, entry)?;
            count(step, "entries", (1, size), most)?;
            return Ok(None);
        };
        // The row is locked, but the value can still end before it is read.
        if keep
            && found.get(1)
            && let Some(winner) = value(step, entry.key)?
        {
            return Ok(Some(winner));
        }
        step.change(
            concat!(
                "UPDATE entries SET value=$2, bytes=$3, expires_at=",
                later!("$4"),
                " WHERE key=$1"
            ),
            row,
        )?;
        // A value written without a group is listed no more.
        step.change("DELETE FROM names WHERE key=$1", &[&entry.key])?;
        list(step, entry)?;
        count(step, "entries", (0, size - found.get::<_, i64>(0)), most)?;
        return Ok(None);
    }
    Err("unavailable".into())
}

fn value(step: &mut Step<'_>, key: &str) -> Outcome<Option<String>> {
    let row = step.row(
        "SELECT value FROM entries WHERE key=$1 AND expires_at>clock_timestamp()",
        &[&key],
    )?;
    row.map(|row| String::from_utf8(row.get(0)).map_err(|_| Fault::Code("storage")))
        .transpose()
}

/// Removes the entries closest to their end until `entry` fits, or as many as
/// one write may. False if there was nothing to remove.
fn evict(step: &mut Step<'_>, max: Limits, entry: &Entry<'_>) -> Outcome<bool> {
    // One at a time, or two would both remove what one of them needs.
    step.rows(
        "SELECT pg_advisory_xact_lock(1263751502, hashtext(current_schema()))",
        &[],
    )?;
    let row = step
        .row(
            "SELECT items, totals.bytes, entries.bytes
             FROM totals LEFT JOIN entries ON entries.key=$1 WHERE kind='entries'",
            &[&entry.key],
        )?
        .ok_or("storage")?;
    let (items, bytes, previous): (i64, i64, Option<i64>) = (row.get(0), row.get(1), row.get(2));
    let rows = items + i64::from(previous.is_none()) - max.entries;
    let bytes = bytes - previous.unwrap_or(0) + entry.size() - max.bytes;
    if rows <= 0 && bytes <= 0 {
        return Ok(true);
    }
    // A little more than needed, so that a full cache is not a queue here.
    let more = |need: i64, max: i64| if need > 0 { need + max / 100 } else { need };
    let (rows, bytes) = (more(rows, max.entries), more(bytes, max.bytes));
    let gone = step
        .row(
            "WITH gone AS (DELETE FROM entries WHERE key = ANY(ARRAY(
                SELECT key FROM entries WHERE key = ANY(ARRAY(
                    SELECT key FROM (
                        SELECT key,
                            sum(bytes) OVER oldest - bytes AS freed,
                            row_number() OVER oldest - 1 AS before
                        FROM (SELECT key, bytes, expires_at FROM entries
                              WHERE key<>$1 ORDER BY expires_at, key LIMIT $4) AS first
                        WINDOW oldest AS (ORDER BY expires_at, key)) AS ranked
                    WHERE before<$2::bigint OR freed<$3::bigint))
                FOR UPDATE SKIP LOCKED)) RETURNING bytes)
             SELECT count(*), coalesce(sum(bytes),0)::bigint FROM gone",
            &[&entry.key, &rows, &bytes, &MAX_EVICTIONS],
        )?
        .ok_or("storage")?;
    let (items, bytes): (i64, i64) = (gone.get(0), gone.get(1));
    count(step, "entries", (-items, -bytes), (0, 0))?;
    Ok(items > 0)
}

impl Postgres {
    pub(super) fn open(
        url: &str,
        ca: (Option<&str>, bool),
        name: Option<&str>,
        max: Limits,
    ) -> Result<Self> {
        let tables = Tables::open(url, ca, &schema("shared", name)?, &STEPS)?;
        Ok(Self {
            tables,
            max,
            swept: [None; 2],
        })
    }

    /// Writes an entry in one transaction and makes room for it in others, so
    /// that a refused write keeps what it freed.
    fn write<T>(
        &mut self,
        entry: &Entry<'_>,
        work: impl Fn(&mut Step<'_>) -> Outcome<T>,
    ) -> Result<T> {
        let max = self.max;
        if entry.size() > max.bytes {
            return Err("limit");
        }
        for _ in 0..ROUNDS {
            match self.tables.run(&work) {
                Err(FULL) if self.tables.run(|step| evict(step, max, entry))? => {}
                Err(FULL) => break,
                other => return other,
            }
        }
        Err("limit")
    }

    /// Adds a lock or a window, once more after removing what has ended if
    /// there is no room. Live ones are never removed.
    fn add<T>(&mut self, keys: Keys, work: impl Fn(&mut Step<'_>) -> Outcome<T>) -> Result<T> {
        let done = match self.tables.run(&work) {
            Err(FULL) if self.sweep(keys)? > 0 => self.tables.run(&work)?,
            other => other?,
        };
        if self.swept[keys as usize].is_none_or(|at| at.elapsed() > TIDY) {
            // The write is done, whatever becomes of this.
            let _ = self.sweep(keys);
        }
        Ok(done)
    }

    fn sweep(&mut self, keys: Keys) -> Result<i64> {
        self.swept[keys as usize] = Some(Instant::now());
        self.tables.run(|step| {
            let sql = match keys {
                Keys::Locks => sweep!("locks"),
                Keys::Limits => sweep!("limits"),
            };
            let gone = step.change(sql, &[&SWEEP])?;
            count(step, keys.table(), (-gone, 0), (0, 0))?;
            Ok(gone)
        })
    }

    fn remove(&mut self, keys: Keys, sql: &'static str, args: Args<'_>) -> Result<bool> {
        self.tables.run(|step| {
            let gone = step.change(sql, args)?;
            count(step, keys.table(), (-gone, 0), (0, 0))?;
            Ok(gone > 0)
        })
    }
}

impl Store for Postgres {
    fn lost(&self) -> bool {
        self.tables.lost()
    }

    fn names(&mut self, group: &str, after: &str, limit: i64) -> Result<Vec<String>> {
        self.tables.single(|step| {
            let rows = step.rows(
                "SELECT n.name FROM names n JOIN entries e ON e.key=n.key
                 WHERE n.grp=$1 AND n.name>$2 AND e.expires_at>clock_timestamp()
                 ORDER BY n.name LIMIT $3",
                &[&group, &after, &limit],
            )?;
            Ok(rows.iter().map(|row| row.get(0)).collect())
        })
    }

    fn get(&mut self, key: &str) -> Result<Option<String>> {
        self.tables.single(|step| value(step, key))
    }

    fn put(&mut self, entry: &Entry<'_>, keep: bool) -> Result<Option<String>> {
        if keep && let Some(winner) = self.get(entry.key)? {
            return Ok(Some(winner));
        }
        let max = self.max;
        self.write(entry, |step| store(step, max, entry, keep))
    }

    fn forget(&mut self, key: &str) -> Result<bool> {
        self.tables.run(|step| {
            let gone = step.row(
                "DELETE FROM entries WHERE key=$1
                 RETURNING bytes, expires_at>clock_timestamp()",
                &[&key],
            )?;
            let Some(gone) = gone else {
                return Ok(false);
            };
            count(step, "entries", (-1, -gone.get::<_, i64>(0)), (0, 0))?;
            Ok(gone.get(1))
        })
    }

    fn acquire(
        &mut self,
        key: &str,
        lease: &str,
        ttl: i64,
        _: Duration,
        _: Instant,
    ) -> Result<Option<i64>> {
        // Waits for a holder that saves right now, which still counts.
        let ended = self.tables.single(|step| {
            step.row(
                concat!(
                    "UPDATE locks SET token=$2, expires_at=",
                    later!("$3"),
                    " WHERE key=$1 AND expires_at<=clock_timestamp() RETURNING ",
                    millis!()
                ),
                &[&key, &lease, &ttl],
            )
        })?;
        if let Some(row) = ended {
            return Ok(Some(row.get(0)));
        }
        let most = (self.max.keys, 0);
        let added = self.add(Keys::Locks, |step| {
            let row = step.row(
                concat!(
                    "INSERT INTO locks(key,token,expires_at) VALUES ($1,$2,",
                    later!("$3"),
                    ") ON CONFLICT DO NOTHING RETURNING ",
                    millis!()
                ),
                &[&key, &lease, &ttl],
            )?;
            let Some(row) = row else {
                return Ok(None);
            };
            count(step, "locks", (1, 0), most)?;
            Ok(Some(row.get(0)))
        });
        // A full table fails closed.
        if added == Err(FULL) { Ok(None) } else { added }
    }

    fn free(&mut self, key: &str) -> Result<bool> {
        self.remove(
            Keys::Locks,
            "DELETE FROM locks WHERE key=$1 AND expires_at>clock_timestamp()",
            &[&key],
        )
    }

    fn left(&mut self, key: &str) -> Result<Option<i64>> {
        let row = self.tables.single(|step| {
            step.row(
                concat!(
                    "SELECT ",
                    left!(),
                    " FROM entries WHERE key=$1 AND expires_at>clock_timestamp()"
                ),
                &[&key],
            )
        })?;
        Ok(row.map(|row| row.get(0)))
    }

    fn unlock(&mut self, key: &str, lease: &str) -> Result<bool> {
        self.remove(
            Keys::Locks,
            "DELETE FROM locks WHERE key=$1 AND token=$2 AND expires_at>clock_timestamp()",
            &[&key, &lease],
        )
    }

    fn extend(&mut self, key: &str, lease: &str, ttl: i64) -> Result<bool> {
        self.tables.single(|step| {
            let changed = step.change(
                concat!(
                    "UPDATE locks SET expires_at=",
                    later!("$3"),
                    " WHERE key=$1 AND token=$2 AND expires_at>clock_timestamp()"
                ),
                &[&key, &lease, &ttl],
            )?;
            Ok(changed > 0)
        })
    }

    fn save(&mut self, lock: &str, lease: &str, entry: &Entry<'_>) -> Result<bool> {
        let max = self.max;
        self.write(entry, |step| {
            // Nobody else can take the lock before this transaction ends.
            let held = step.row(
                "SELECT 1 FROM locks WHERE key=$1 AND token=$2 AND expires_at>clock_timestamp()
                 FOR SHARE",
                &[&lock, &lease],
            )?;
            if held.is_none() {
                return Ok(false);
            }
            store(step, max, entry, false)?;
            Ok(true)
        })
    }

    fn take(&mut self, key: &str, limit: i64, per: i64, cost: i64) -> Result<Allowance> {
        let answer = |allowed: bool, used: i64, reset_ms: i64| Allowance {
            allowed,
            remaining: (limit - used).max(0),
            reset_ms,
        };
        // Almost every hit falls in a window that is there and has room.
        let hit = self.tables.single(|step| {
            step.row(
                concat!(
                    "UPDATE limits SET used=used+$4 WHERE key=$1 AND per=$2
                     AND expires_at>clock_timestamp() AND used+$4<=$3 RETURNING used, ",
                    left!()
                ),
                &[&key, &per, &limit, &cost],
            )
        })?;
        if let Some(row) = hit {
            return Ok(answer(true, row.get(0), row.get(1)));
        }
        let most = (self.max.keys, 0);
        let taken = self.add(Keys::Limits, |step| {
            for _ in 0..ROUNDS {
                let row = step.row(
                    concat!(
                        "SELECT used, ",
                        left!(),
                        ", expires_at>clock_timestamp() FROM limits
                         WHERE key=$1 AND per=$2 FOR UPDATE"
                    ),
                    &[&key, &per],
                )?;
                let Some(row) = row else {
                    if cost > limit {
                        return Ok(answer(false, 0, per));
                    }
                    let added = step.change(
                        concat!(
                            "INSERT INTO limits(key,per,used,expires_at) VALUES ($1,$2,$3,",
                            later!("$2"),
                            ") ON CONFLICT DO NOTHING"
                        ),
                        &[&key, &per, &cost],
                    )?;
                    // Somebody else opens the same window at this moment.
                    if added == 0 {
                        continue;
                    }
                    count(step, "limits", (1, 0), most)?;
                    return Ok(answer(true, cost, per));
                };
                let live = row.get(2);
                let (used, left): (i64, i64) = if live {
                    (row.get(0), row.get(1))
                } else {
                    (0, per)
                };
                if cost > limit - used {
                    return Ok(answer(false, used, left));
                }
                if live {
                    step.change(
                        "UPDATE limits SET used=used+$3 WHERE key=$1 AND per=$2",
                        &[&key, &per, &cost],
                    )?;
                } else {
                    step.change(
                        concat!(
                            "UPDATE limits SET used=$3, expires_at=",
                            later!("$2"),
                            " WHERE key=$1 AND per=$2"
                        ),
                        &[&key, &per, &cost],
                    )?;
                }
                return Ok(answer(true, used + cost, left));
            }
            Err("unavailable".into())
        });
        match taken {
            // A full table refuses new keys and never forgets a live count.
            Err(FULL) => Ok(answer(false, limit, per)),
            other => other,
        }
    }

    fn peek(&mut self, key: &str, limit: i64, per: i64) -> Result<Allowance> {
        let row = self.tables.single(|step| {
            step.row(
                concat!(
                    "SELECT used, ",
                    left!(),
                    " FROM limits WHERE key=$1 AND per=$2 AND expires_at>clock_timestamp()"
                ),
                &[&key, &per],
            )
        })?;
        let (used, reset_ms) = row.map_or((0, per), |row| (row.get(0), row.get(1)));
        let remaining = (limit - used).max(0);
        Ok(Allowance {
            allowed: remaining > 0,
            remaining,
            reset_ms,
        })
    }

    fn reset(&mut self, key: &str) -> Result<bool> {
        self.remove(Keys::Limits, "DELETE FROM limits WHERE key=$1", &[&key])
    }
}
