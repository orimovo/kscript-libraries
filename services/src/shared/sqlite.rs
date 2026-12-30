//! One private file for the workers of one host.
use super::{Allowance, Entry, Limits, MAX_EVICTIONS, Result, Store};
use crate::identity::database;
use rusqlite::{Connection, ErrorCode, OptionalExtension, TransactionBehavior, params};
use std::time::{Duration, Instant};

// Busy timeouts stay well inside the host's request deadline.
const BUSY: Duration = Duration::from_secs(1);

// Totals are maintained by triggers so capacity checks never scan a table.
const SCHEMA: &str = "
    CREATE TABLE entries (
        key TEXT PRIMARY KEY, value TEXT NOT NULL,
        bytes INTEGER NOT NULL, expires_at INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX entry_expiry ON entries(expires_at);
    CREATE TABLE locks (
        key TEXT PRIMARY KEY, token TEXT NOT NULL, expires_at INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX lock_expiry ON locks(expires_at);
    CREATE TABLE limits (
        key TEXT NOT NULL, per INTEGER NOT NULL, used INTEGER NOT NULL,
        expires_at INTEGER NOT NULL, PRIMARY KEY (key, per)
    ) STRICT;
    CREATE INDEX limit_expiry ON limits(expires_at);
    CREATE TABLE totals (
        entries INTEGER NOT NULL, bytes INTEGER NOT NULL,
        locks INTEGER NOT NULL, limits INTEGER NOT NULL
    ) STRICT;
    INSERT INTO totals VALUES (0,0,0,0);
    CREATE TRIGGER entry_added AFTER INSERT ON entries BEGIN
        UPDATE totals SET entries=entries+1, bytes=bytes+new.bytes; END;
    CREATE TRIGGER entry_changed AFTER UPDATE ON entries BEGIN
        UPDATE totals SET bytes=bytes-old.bytes+new.bytes; END;
    CREATE TRIGGER entry_removed AFTER DELETE ON entries BEGIN
        UPDATE totals SET entries=entries-1, bytes=bytes-old.bytes; END;
    CREATE TRIGGER lock_added AFTER INSERT ON locks BEGIN
        UPDATE totals SET locks=locks+1; END;
    CREATE TRIGGER lock_removed AFTER DELETE ON locks BEGIN
        UPDATE totals SET locks=locks-1; END;
    CREATE TRIGGER limit_added AFTER INSERT ON limits BEGIN
        UPDATE totals SET limits=limits+1; END;
    CREATE TRIGGER limit_removed AFTER DELETE ON limits BEGIN
        UPDATE totals SET limits=limits-1; END;
";

/// Added to a file that may hold values already, so `user_version` says
/// whether it is there. An older program goes on beside it.
const NAMES: &str = "
    CREATE TABLE names (
        key TEXT PRIMARY KEY REFERENCES entries(key) ON DELETE CASCADE,
        grp TEXT NOT NULL, name TEXT NOT NULL
    ) STRICT;
    CREATE INDEX name_group ON names(grp, name);
    PRAGMA user_version=1;
";

pub(super) struct Sqlite {
    pub(super) db: Connection,
    max: Limits,
}

fn storage<T>(_: T) -> &'static str {
    "storage"
}

/// One write transaction and the time it took the write lock.
fn write(db: &mut Connection) -> Result<(rusqlite::Transaction<'_>, i64), rusqlite::Error> {
    let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let now = now(&tx)?;
    Ok((tx, now))
}

fn now(db: &Connection) -> Result<i64, rusqlite::Error> {
    db.query_row(
        "SELECT CAST(unixepoch('subsec')*1000 AS INTEGER)",
        [],
        |r| r.get(0),
    )
}

// Bounded work per write. Expired rows are never visible to readers.
fn expire(db: &Connection, table: &str, now: i64) -> Result<(), &'static str> {
    db.execute(
        &format!(
            "DELETE FROM {table} WHERE rowid IN (
                SELECT rowid FROM {table} WHERE expires_at<=?1 ORDER BY expires_at LIMIT 128)"
        ),
        [now],
    )
    .map_err(storage)?;
    Ok(())
}

fn total(db: &Connection, column: &str) -> Result<i64, &'static str> {
    db.query_row(&format!("SELECT {column} FROM totals"), [], |r| r.get(0))
        .map_err(storage)
}

fn leased(db: &Connection, key: &str, lease: &str, now: i64) -> Result<bool, &'static str> {
    db.query_row(
        "SELECT EXISTS(SELECT 1 FROM locks WHERE key=?1 AND token=?2 AND expires_at>?3)",
        params![key, lease, now],
        |r| r.get(0),
    )
    .map_err(storage)
}

/// Whether a lease on the lock is live. A reader waits for no writer.
fn held(db: &Connection, key: &str) -> Result<bool, rusqlite::Error> {
    db.query_row(
        "SELECT EXISTS(SELECT 1 FROM locks WHERE key=?1 AND expires_at>?2)",
        params![key, now(db)?],
        |r| r.get(0),
    )
}

impl Sqlite {
    pub(super) fn open(path: &str, max: Limits) -> Result<Self> {
        let mut db = database(path, i32::from_be_bytes(*b"KSSH"), SCHEMA)?;
        db.busy_timeout(BUSY).map_err(storage)?;
        let step =
            |db: &Connection| db.query_row("PRAGMA user_version", [], |row| row.get::<_, i64>(0));
        if step(&db).map_err(storage)? < 1 {
            let tx = db
                .transaction_with_behavior(TransactionBehavior::Immediate)
                .map_err(storage)?;
            // Another program can have done it while this one waited.
            if step(&tx).map_err(storage)? < 1 {
                tx.execute_batch(NAMES).map_err(storage)?;
            }
            tx.commit().map_err(storage)?;
        }
        // A lost last write after power failure is acceptable for this state.
        db.execute_batch("PRAGMA synchronous=NORMAL;")
            .map_err(storage)?;
        Ok(Self { db, max })
    }

    fn attempt(
        &mut self,
        name: &str,
        lease: &str,
        ttl: i64,
    ) -> Result<Option<i64>, rusqlite::Error> {
        let max = self.max.keys;
        let (tx, now) = write(&mut self.db)?;
        tx.execute(
            "DELETE FROM locks WHERE key=?1 AND expires_at<=?2",
            params![name, now],
        )?;
        tx.execute(
            "DELETE FROM locks WHERE rowid IN (
                SELECT rowid FROM locks WHERE expires_at<=?1 ORDER BY expires_at LIMIT 128)",
            [now],
        )?;
        // A full table fails closed. Live leases are never evicted.
        let changed = tx.execute(
            "INSERT INTO locks(key,token,expires_at)
             SELECT ?1,?2,?3 WHERE (SELECT locks FROM totals) < ?4
             AND NOT EXISTS(SELECT 1 FROM locks WHERE key=?1)",
            params![name, lease, now + ttl, max],
        )?;
        tx.commit()?;
        Ok((changed > 0).then_some(now + ttl))
    }
}

impl Store for Sqlite {
    fn get(&mut self, name: &str) -> Result<Option<String>> {
        let now = now(&self.db).map_err(storage)?;
        self.db
            .query_row(
                "SELECT value FROM entries WHERE key=?1 AND expires_at>?2",
                params![name, now],
                |r| r.get(0),
            )
            .optional()
            .map_err(storage)
    }

    fn put(&mut self, entry: &Entry<'_>, keep: bool) -> Result<Option<String>> {
        let max = self.max;
        let (tx, now) = write(&mut self.db).map_err(storage)?;
        if keep
            && let Some(winner) = tx
                .query_row(
                    "SELECT value FROM entries WHERE key=?1 AND expires_at>?2",
                    params![entry.key, now],
                    |r| r.get(0),
                )
                .optional()
                .map_err(storage)?
        {
            return Ok(Some(winner));
        }
        let stored = store(&tx, max, entry, now)?;
        tx.commit().map_err(storage)?;
        if stored { Ok(None) } else { Err("limit") }
    }

    fn forget(&mut self, name: &str) -> Result<bool> {
        let changed = self
            .db
            .execute(
                "DELETE FROM entries WHERE key=?1 AND expires_at>?2",
                params![name, now(&self.db).map_err(storage)?],
            )
            .map_err(storage)?;
        Ok(changed > 0)
    }

    fn acquire(
        &mut self,
        name: &str,
        lease: &str,
        ttl: i64,
        left: Duration,
        _: Instant,
    ) -> Result<Option<i64>> {
        // None means that somebody holds the lock, or that the table is full.
        // A database that other writes keep busy is neither.
        if held(&self.db, name).map_err(storage)? {
            return Ok(None);
        }
        match self.attempt(name, lease, ttl) {
            // Somebody took it meanwhile, or there is time to try once more.
            Err(e)
                if e.sqlite_error_code() == Some(ErrorCode::DatabaseBusy)
                    && (left > BUSY || held(&self.db, name).map_err(storage)?) =>
            {
                Ok(None)
            }
            other => other.map_err(storage),
        }
    }

    fn free(&mut self, name: &str) -> Result<bool> {
        let (tx, now) = write(&mut self.db).map_err(storage)?;
        let changed = tx
            .execute(
                "DELETE FROM locks WHERE key=?1 AND expires_at>?2",
                params![name, now],
            )
            .map_err(storage)?;
        tx.commit().map_err(storage)?;
        Ok(changed > 0)
    }

    fn left(&mut self, name: &str) -> Result<Option<i64>> {
        let now = now(&self.db).map_err(storage)?;
        let ends: Option<i64> = self
            .db
            .query_row(
                "SELECT expires_at FROM entries WHERE key=?1 AND expires_at>?2",
                params![name, now],
                |r| r.get(0),
            )
            .optional()
            .map_err(storage)?;
        Ok(ends.map(|ends| ends - now))
    }

    fn unlock(&mut self, name: &str, lease: &str) -> Result<bool> {
        let (tx, now) = write(&mut self.db).map_err(storage)?;
        let changed = tx
            .execute(
                "DELETE FROM locks WHERE key=?1 AND token=?2 AND expires_at>?3",
                params![name, lease, now],
            )
            .map_err(storage)?;
        tx.commit().map_err(storage)?;
        Ok(changed > 0)
    }

    fn extend(&mut self, name: &str, lease: &str, ttl: i64) -> Result<bool> {
        let (tx, now) = write(&mut self.db).map_err(storage)?;
        let changed = tx
            .execute(
                "UPDATE locks SET expires_at=?4
                 WHERE key=?1 AND token=?2 AND expires_at>?3",
                params![name, lease, now, now + ttl],
            )
            .map_err(storage)?;
        tx.commit().map_err(storage)?;
        Ok(changed > 0)
    }

    fn save(&mut self, lock: &str, lease: &str, entry: &Entry<'_>) -> Result<bool> {
        let max = self.max;
        let (tx, now) = write(&mut self.db).map_err(storage)?;
        // Checked under the write lock: a newer holder cannot slip in.
        if !leased(&tx, lock, lease, now)? {
            return Ok(false);
        }
        let stored = store(&tx, max, entry, now)?;
        tx.commit().map_err(storage)?;
        if stored { Ok(true) } else { Err("limit") }
    }

    fn take(&mut self, name: &str, limit: i64, per: i64, cost: i64) -> Result<Allowance> {
        let max = self.max.keys;
        let (tx, now) = write(&mut self.db).map_err(storage)?;
        tx.execute(
            "DELETE FROM limits WHERE key=?1 AND per=?2 AND expires_at<=?3",
            params![name, per, now],
        )
        .map_err(storage)?;
        expire(&tx, "limits", now)?;
        let window = window(&tx, name, per, now)?;
        let (used, ends) = window.unwrap_or((0, now + per));
        // A full table refuses new keys and never forgets a live count.
        let room = window.is_some() || total(&tx, "limits")? < max;
        let allowed = room && cost <= limit - used;
        if allowed {
            tx.execute(
                "INSERT INTO limits(key,per,used,expires_at) VALUES (?1,?2,?3,?4)
                 ON CONFLICT(key,per) DO UPDATE SET used=excluded.used",
                params![name, per, used + cost, ends],
            )
            .map_err(storage)?;
        }
        tx.commit().map_err(storage)?;
        let used = if allowed { used + cost } else { used };
        let remaining = if room { (limit - used).max(0) } else { 0 };
        Ok(Allowance {
            allowed,
            remaining,
            reset_ms: ends - now,
        })
    }

    fn peek(&mut self, name: &str, limit: i64, per: i64) -> Result<Allowance> {
        let now = now(&self.db).map_err(storage)?;
        let (used, ends) = window(&self.db, name, per, now)?.unwrap_or((0, now + per));
        let remaining = (limit - used).max(0);
        Ok(Allowance {
            allowed: remaining > 0,
            remaining,
            reset_ms: ends - now,
        })
    }

    fn reset(&mut self, name: &str) -> Result<bool> {
        let changed = self
            .db
            .execute("DELETE FROM limits WHERE key=?1", [name])
            .map_err(storage)?;
        Ok(changed > 0)
    }

    fn names(&mut self, group: &str, after: &str, limit: i64) -> Result<Vec<String>> {
        let now = now(&self.db).map_err(storage)?;
        let mut found = self
            .db
            .prepare_cached(
                "SELECT n.name FROM names n JOIN entries e ON e.key=n.key
                 WHERE n.grp=?1 AND n.name>?2 AND e.expires_at>?3 ORDER BY n.name LIMIT ?4",
            )
            .map_err(storage)?;
        found
            .query_map(params![group, after, now, limit], |row| row.get(0))
            .map_err(storage)?
            .collect::<rusqlite::Result<_>>()
            .map_err(storage)
    }
}

fn window(
    db: &Connection,
    name: &str,
    per: i64,
    now: i64,
) -> Result<Option<(i64, i64)>, &'static str> {
    db.query_row(
        "SELECT used,expires_at FROM limits WHERE key=?1 AND per=?2 AND expires_at>?3",
        params![name, per, now],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )
    .optional()
    .map_err(storage)
}

// Call inside a write transaction. Expired entries go first, then those
// closest to expiry. False means the eviction bound was reached first: commit
// the progress and refuse the value, so that a later write can finish.
fn store(db: &Connection, max: Limits, entry: &Entry<'_>, now: i64) -> Result<bool, &'static str> {
    let &Entry {
        key: name,
        data,
        ttl,
        named,
    } = entry;
    let size = entry.size();
    if size > max.bytes {
        return Err("limit");
    }
    expire(db, "entries", now)?;
    let previous: Option<i64> = db
        .query_row("SELECT bytes FROM entries WHERE key=?1", [name], |r| {
            r.get(0)
        })
        .optional()
        .map_err(storage)?;
    let rows = total(db, "entries")? + i64::from(previous.is_none()) - max.entries;
    let bytes = total(db, "bytes")? - previous.unwrap_or(0) + size - max.bytes;
    if rows > 0 || bytes > 0 {
        // One statement removes only as many of the oldest as are needed.
        db.execute(
            "DELETE FROM entries WHERE rowid IN (
                SELECT id FROM (
                    SELECT id,
                        sum(bytes) OVER oldest - bytes AS freed,
                        row_number() OVER oldest - 1 AS before
                    FROM (SELECT rowid AS id, bytes, expires_at FROM entries
                          WHERE key<>?1 ORDER BY expires_at, rowid LIMIT ?4)
                    WINDOW oldest AS (ORDER BY expires_at, id))
                WHERE before<?2 OR freed<?3)",
            params![name, rows, bytes, MAX_EVICTIONS],
        )
        .map_err(storage)?;
        let extra = i64::from(previous.is_none());
        if total(db, "entries")? + extra > max.entries
            || total(db, "bytes")? - previous.unwrap_or(0) + size > max.bytes
        {
            return Ok(false);
        }
    }
    db.execute(
        "INSERT INTO entries(key,value,bytes,expires_at) VALUES (?1,?2,?3,?4)
         ON CONFLICT(key) DO UPDATE SET
         value=excluded.value, bytes=excluded.bytes, expires_at=excluded.expires_at",
        params![name, data, size, now + ttl],
    )
    .map_err(storage)?;
    // A value written without a group is listed no more.
    db.execute("DELETE FROM names WHERE key=?1", [name])
        .map_err(storage)?;
    if let Some((group, plain)) = named {
        db.execute(
            "INSERT INTO names(key,grp,name) VALUES (?1,?2,?3)",
            params![name, group, plain],
        )
        .map_err(storage)?;
    }
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lab::{Kind, Lab};

    #[test]
    fn a_busy_database_is_not_a_held_lock() {
        let lab = Lab::file("shared");
        let Kind::File(path) = &lab.kind else {
            unreachable!()
        };
        let max = Limits {
            entries: 9,
            bytes: 9,
            keys: 9,
        };
        let open = || Sqlite::open(path.to_str().unwrap(), max).unwrap();
        let (mut s, mut writer) = (open(), open());
        let held = writer
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .unwrap();
        // Another write holds the database for a while. Nobody holds the lock,
        // so a call that does not wait for a holder still gets it.
        std::thread::scope(|scope| {
            let taken =
                scope.spawn(|| s.acquire("k", "lease", 1000, Duration::ZERO, Instant::now()));
            std::thread::sleep(Duration::from_millis(200));
            drop(held);
            assert!(taken.join().unwrap().unwrap().is_some());
        });
    }

    #[test]
    fn a_held_lock_answers_within_its_wait_while_the_database_is_busy() {
        let lab = Lab::file("shared");
        let Kind::File(path) = &lab.kind else {
            unreachable!()
        };
        let max = Limits {
            entries: 9,
            bytes: 9,
            keys: 9,
        };
        let open = || Sqlite::open(path.to_str().unwrap(), max).unwrap();
        let (mut s, mut writer) = (open(), open());
        let wait = Duration::from_millis(100);
        assert!(
            s.acquire("k", "first", 60000, wait, Instant::now())
                .unwrap()
                .is_some()
        );
        let blocked = writer
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .unwrap();
        let started = Instant::now();
        assert_eq!(s.acquire("k", "lease", 1000, wait, started), Ok(None));
        assert!(started.elapsed() < BUSY);
        // A free lock that the database cannot give is an error, not a holder.
        assert_eq!(
            s.acquire("free", "lease", 1000, wait, Instant::now()),
            Err("storage")
        );
        drop(blocked);
        let taken = s.acquire("free", "lease", 1000, wait, Instant::now());
        assert!(taken.unwrap().is_some());
    }
}
