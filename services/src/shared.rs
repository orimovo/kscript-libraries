//! State shared by every worker using one database: a bounded cache, leased
//! locks and fixed-window limits. The provider owns the clock. Keys and lock
//! tokens are stored as digests only.
use crate::identity::{bound, database, digest, token};
use rusqlite::{Connection, ErrorCode, OptionalExtension, TransactionBehavior, params};
use serde::Deserialize;
use std::{
    thread,
    time::{Duration, Instant},
};

type Reply = Result<Vec<String>, &'static str>;

const MAX_KEY_CHARS: usize = 256;
const MAX_VALUE: usize = 1_000_000;
const MAX_TTL_MS: i64 = 604_800_000;
const MAX_LEASE_MS: i64 = 60_000;
// Waits and busy timeouts stay well inside the host's request deadline.
const MAX_WAIT_MS: i64 = 2_000;
const BUSY: Duration = Duration::from_secs(1);
const LAST_ATTEMPT: Duration = Duration::from_millis(50);
const MAX_LIMIT: i64 = 1_000_000;
// Bounds the work, and so the time, of one write.
const MAX_EVICTIONS: i64 = 8_192;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Config {
    pub path: String,
    #[serde(default = "entries")]
    max_entries: i64,
    #[serde(default = "bytes")]
    max_bytes: i64,
    #[serde(default = "entries")]
    max_keys: i64,
}

fn entries() -> i64 {
    65_536
}

fn bytes() -> i64 {
    64 << 20
}

// Serde also accepts a positional array for a struct. Require an object.
pub fn config<'de, D: serde::Deserializer<'de>>(input: D) -> Result<Option<Config>, D::Error> {
    struct Object;
    impl<'de> serde::de::Visitor<'de> for Object {
        type Value = Config;
        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("a shared state object")
        }
        fn visit_map<M: serde::de::MapAccess<'de>>(self, map: M) -> Result<Config, M::Error> {
            Config::deserialize(serde::de::value::MapAccessDeserializer::new(map))
        }
    }
    input.deserialize_map(Object).map(Some)
}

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

pub struct Shared {
    db: Connection,
    config: Config,
}

fn storage<T>(_: T) -> &'static str {
    "storage"
}

fn key(value: &str) -> Result<String, &'static str> {
    if value.is_empty() || value.chars().count() > MAX_KEY_CHARS {
        return Err("input");
    }
    Ok(digest(value))
}

fn value(text: &str) -> Result<&str, &'static str> {
    if text.len() > MAX_VALUE {
        return Err("limit");
    }
    Ok(text)
}

fn flag(changed: usize) -> Reply {
    Ok(vec![u8::from(changed > 0).to_string()])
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
        params![key, digest(lease), now],
        |r| r.get(0),
    )
    .map_err(storage)
}

impl Shared {
    pub fn open(config: Config) -> Result<Self, &'static str> {
        if !(1..=1_048_576).contains(&config.max_entries)
            || !(1..=1 << 30).contains(&config.max_bytes)
            || !(1..=1_048_576).contains(&config.max_keys)
        {
            return Err("configuration");
        }
        let db = database(&config.path, i32::from_be_bytes(*b"KSSH"), SCHEMA)?;
        db.busy_timeout(BUSY).map_err(storage)?;
        // A lost last write after power failure is acceptable for this state.
        db.execute_batch("PRAGMA synchronous=NORMAL;")
            .map_err(storage)?;
        Ok(Self { db, config })
    }

    pub fn call(&mut self, fields: &[String]) -> Reply {
        match fields {
            [op, name] if op == "shared.get" => self.get(&key(name)?),
            [op, name, data, ttl] if op == "shared.put" || op == "shared.add" => self.put(
                &key(name)?,
                value(data)?,
                bound(ttl, 1, MAX_TTL_MS)?,
                op == "shared.add",
            ),
            [op, name] if op == "shared.forget" => flag(
                self.db
                    .execute(
                        "DELETE FROM entries WHERE key=?1 AND expires_at>?2",
                        params![key(name)?, now(&self.db).map_err(storage)?],
                    )
                    .map_err(storage)?,
            ),
            [op, name, ttl, wait] if op == "shared.lock" => self.lock(
                &key(name)?,
                bound(ttl, 1, MAX_LEASE_MS)?,
                bound(wait, 0, MAX_WAIT_MS)?,
            ),
            [op, name, lease] if op == "shared.unlock" => {
                let name = key(name)?;
                let (tx, now) = write(&mut self.db).map_err(storage)?;
                let changed = tx
                    .execute(
                        "DELETE FROM locks WHERE key=?1 AND token=?2 AND expires_at>?3",
                        params![name, digest(lease), now],
                    )
                    .map_err(storage)?;
                tx.commit().map_err(storage)?;
                flag(changed)
            }
            [op, name, lease, ttl] if op == "shared.extend" => {
                let name = key(name)?;
                let ttl = bound(ttl, 1, MAX_LEASE_MS)?;
                let (tx, now) = write(&mut self.db).map_err(storage)?;
                let changed = tx
                    .execute(
                        "UPDATE locks SET expires_at=?4
                         WHERE key=?1 AND token=?2 AND expires_at>?3",
                        params![name, digest(lease), now, now + ttl],
                    )
                    .map_err(storage)?;
                tx.commit().map_err(storage)?;
                flag(changed)
            }
            [op, lock, lease, name, data, ttl] if op == "shared.save" => {
                let lock = key(lock)?;
                let name = key(name)?;
                let data = value(data)?;
                let ttl = bound(ttl, 1, MAX_TTL_MS)?;
                let max = (self.config.max_entries, self.config.max_bytes);
                let (tx, now) = write(&mut self.db).map_err(storage)?;
                // Checked under the write lock: a newer holder cannot slip in.
                if !leased(&tx, &lock, lease, now)? {
                    return flag(0);
                }
                let stored = store(&tx, max, &name, data, now, ttl)?;
                tx.commit().map_err(storage)?;
                if stored { flag(1) } else { Err("limit") }
            }
            [op, name, limit, per, cost] if op == "shared.take" => self.take(
                &key(name)?,
                bound(limit, 1, MAX_LIMIT)?,
                bound(per, 1, MAX_TTL_MS)?,
                bound(cost, 1, MAX_LIMIT)?,
            ),
            [op, name, limit, per] if op == "shared.peek" => self.peek(
                &key(name)?,
                bound(limit, 1, MAX_LIMIT)?,
                bound(per, 1, MAX_TTL_MS)?,
            ),
            [op, name] if op == "shared.reset" => flag(
                self.db
                    .execute("DELETE FROM limits WHERE key=?1", [key(name)?])
                    .map_err(storage)?,
            ),
            _ => Err("operation"),
        }
    }

    fn get(&self, name: &str) -> Reply {
        let now = now(&self.db).map_err(storage)?;
        let found = self
            .db
            .query_row(
                "SELECT value FROM entries WHERE key=?1 AND expires_at>?2",
                params![name, now],
                |r| r.get(0),
            )
            .optional()
            .map_err(storage)?;
        Ok(found.into_iter().collect())
    }

    // With `keep`, a live value wins and is returned unchanged.
    fn put(&mut self, name: &str, data: &str, ttl: i64, keep: bool) -> Reply {
        let max = (self.config.max_entries, self.config.max_bytes);
        let (tx, now) = write(&mut self.db).map_err(storage)?;
        if keep
            && let Some(winner) = tx
                .query_row(
                    "SELECT value FROM entries WHERE key=?1 AND expires_at>?2",
                    params![name, now],
                    |r| r.get(0),
                )
                .optional()
                .map_err(storage)?
        {
            return Ok(vec![winner]);
        }
        let stored = store(&tx, max, name, data, now, ttl)?;
        tx.commit().map_err(storage)?;
        if !stored {
            return Err("limit");
        }
        Ok(vec![data.to_owned()])
    }

    fn lock(&mut self, name: &str, ttl: i64, wait: i64) -> Reply {
        let lease = token()?;
        let until = Instant::now() + Duration::from_millis(wait as u64);
        let mut pause = Duration::from_millis(2);
        loop {
            let left = until.saturating_duration_since(Instant::now());
            self.db
                .busy_timeout(left.clamp(LAST_ATTEMPT, BUSY))
                .map_err(storage)?;
            let attempt = self.acquire(name, &lease, ttl);
            self.db.busy_timeout(BUSY).map_err(storage)?;
            match attempt {
                Ok(Some(expires)) => return Ok(vec![lease, expires.to_string()]),
                Ok(None) => {}
                Err(e) if e.sqlite_error_code() == Some(ErrorCode::DatabaseBusy) => {}
                Err(_) => return Err("storage"),
            }
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return Err("busy");
            }
            // No transaction or database lock is held while sleeping.
            thread::sleep(pause.min(left));
            pause = (pause * 2).min(Duration::from_millis(50));
        }
    }

    fn acquire(
        &mut self,
        name: &str,
        lease: &str,
        ttl: i64,
    ) -> Result<Option<i64>, rusqlite::Error> {
        let max = self.config.max_keys;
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
            params![name, digest(lease), now + ttl, max],
        )?;
        tx.commit()?;
        Ok((changed > 0).then_some(now + ttl))
    }

    // A fixed window from the first counted hit. Refused calls cost nothing.
    fn take(&mut self, name: &str, limit: i64, per: i64, cost: i64) -> Reply {
        let max = self.config.max_keys;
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
        Ok(allowance(allowed, remaining, ends - now))
    }

    fn peek(&self, name: &str, limit: i64, per: i64) -> Reply {
        let now = now(&self.db).map_err(storage)?;
        let (used, ends) = window(&self.db, name, per, now)?.unwrap_or((0, now + per));
        let remaining = (limit - used).max(0);
        Ok(allowance(remaining > 0, remaining, ends - now))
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

fn allowance(allowed: bool, remaining: i64, reset_ms: i64) -> Vec<String> {
    vec![
        u8::from(allowed).to_string(),
        remaining.to_string(),
        reset_ms.to_string(),
    ]
}

// Call inside a write transaction. Expired entries go first, then those
// closest to expiry. False means the eviction bound was reached first: commit
// the progress and refuse the value, so that a later write can finish.
fn store(
    db: &Connection,
    (max_entries, max_bytes): (i64, i64),
    name: &str,
    data: &str,
    now: i64,
    ttl: i64,
) -> Result<bool, &'static str> {
    let size = data.len() as i64;
    if size > max_bytes {
        return Err("limit");
    }
    expire(db, "entries", now)?;
    let previous: Option<i64> = db
        .query_row("SELECT bytes FROM entries WHERE key=?1", [name], |r| {
            r.get(0)
        })
        .optional()
        .map_err(storage)?;
    let rows = total(db, "entries")? + i64::from(previous.is_none()) - max_entries;
    let bytes = total(db, "bytes")? - previous.unwrap_or(0) + size - max_bytes;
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
        if total(db, "entries")? + extra > max_entries
            || total(db, "bytes")? - previous.unwrap_or(0) + size > max_bytes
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
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    struct Temp(std::path::PathBuf);
    impl Drop for Temp {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn temp() -> Temp {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let dir = std::env::temp_dir().join(format!(
            "kscript-shared-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::create_dir(&dir).unwrap();
        // The database opens without following links, including macOS /var.
        Temp(dir.canonicalize().unwrap())
    }

    fn open(dir: &Temp, limits: serde_json::Value) -> Shared {
        let mut json = limits;
        json["path"] = dir.0.join("shared.sqlite").to_str().unwrap().into();
        Shared::open(serde_json::from_value(json).unwrap()).unwrap()
    }

    fn run(shared: &mut Shared, fields: &[&str]) -> Reply {
        let fields: Vec<String> = fields.iter().map(|f| f.to_string()).collect();
        shared.call(&fields)
    }

    fn pause(ms: u64) {
        thread::sleep(Duration::from_millis(ms));
    }

    #[test]
    fn values_expire_and_add_keeps_the_winner() {
        let dir = temp();
        let mut s = open(&dir, serde_json::json!({}));
        assert_eq!(
            run(&mut s, &["shared.add", "k", "one", "60000"]).unwrap(),
            ["one"]
        );
        assert_eq!(
            run(&mut s, &["shared.add", "k", "two", "60000"]).unwrap(),
            ["one"]
        );
        run(&mut s, &["shared.put", "k", "three", "2000"]).unwrap();
        assert_eq!(run(&mut s, &["shared.get", "k"]).unwrap(), ["three"]);
        pause(2100);
        assert!(run(&mut s, &["shared.get", "k"]).unwrap().is_empty());
        assert_eq!(run(&mut s, &["shared.forget", "k"]).unwrap(), ["0"]);
        assert_eq!(
            run(&mut s, &["shared.add", "k", "four", "60000"]).unwrap(),
            ["four"]
        );
    }

    #[test]
    fn entry_and_byte_limits_evict_the_soonest_to_expire() {
        let dir = temp();
        let mut s = open(&dir, serde_json::json!({"maxEntries": 3, "maxBytes": 10}));
        for (name, ttl) in [("late", "90000"), ("soon", "10000"), ("mid", "50000")] {
            run(&mut s, &["shared.put", name, "aa", ttl]).unwrap();
        }
        run(&mut s, &["shared.put", "new", "aa", "1000"]).unwrap();
        assert!(run(&mut s, &["shared.get", "soon"]).unwrap().is_empty());
        assert_eq!(run(&mut s, &["shared.get", "new"]).unwrap(), ["aa"]);
        run(&mut s, &["shared.put", "big", "aaaaaaaa", "1000"]).unwrap();
        assert!(run(&mut s, &["shared.get", "late"]).unwrap() == ["aa"]);
        assert!(run(&mut s, &["shared.get", "mid"]).unwrap().is_empty());
        assert_eq!(total(&s.db, "bytes").unwrap(), 10);
        assert_eq!(
            run(&mut s, &["shared.put", "huge", "aaaaaaaaaaa", "1000"]),
            Err("limit")
        );
    }

    #[test]
    fn leases_exclude_expire_and_fence_writes() {
        let dir = temp();
        let mut s = open(&dir, serde_json::json!({}));
        let mut other = open(&dir, serde_json::json!({}));
        let old = run(&mut s, &["shared.lock", "job", "60000", "0"]).unwrap();
        assert_eq!(
            run(&mut other, &["shared.lock", "job", "60000", "0"]),
            Err("busy")
        );
        assert_eq!(
            run(&mut s, &["shared.extend", "job", &old[0], "60"]).unwrap(),
            ["1"]
        );
        let new = run(&mut other, &["shared.lock", "job", "60000", "2000"]).unwrap();
        assert_ne!(old[0], new[0]);
        assert_eq!(
            run(
                &mut s,
                &["shared.save", "job", &old[0], "k", "stale", "1000"]
            )
            .unwrap(),
            ["0"]
        );
        assert!(run(&mut s, &["shared.get", "k"]).unwrap().is_empty());
        assert_eq!(
            run(&mut s, &["shared.unlock", "job", &old[0]]).unwrap(),
            ["0"]
        );
        assert_eq!(
            run(&mut s, &["shared.extend", "job", &old[0], "1000"]).unwrap(),
            ["0"]
        );
        assert_eq!(
            run(&mut s, &["shared.extend", "job", &new[0], "60000"]).unwrap(),
            ["1"]
        );
        assert_eq!(
            run(
                &mut s,
                &["shared.save", "job", &new[0], "k", "fresh", "1000"]
            )
            .unwrap(),
            ["1"]
        );
        let stored: String =
            s.db.query_row("SELECT token FROM locks", [], |r| r.get(0))
                .unwrap();
        assert!(stored != new[0] && stored == digest(&new[0]));
        assert_eq!(
            run(&mut s, &["shared.unlock", "job", &new[0]]).unwrap(),
            ["1"]
        );
    }

    #[test]
    fn concurrent_takes_never_exceed_the_limit() {
        let dir = temp();
        drop(open(&dir, serde_json::json!({})));
        let allowed = AtomicUsize::new(0);
        thread::scope(|scope| {
            for _ in 0..8 {
                scope.spawn(|| {
                    let mut s = open(&dir, serde_json::json!({}));
                    for _ in 0..10 {
                        let reply = run(&mut s, &["shared.take", "ip", "20", "60000", "1"]);
                        if reply.unwrap()[0] == "1" {
                            allowed.fetch_add(1, Ordering::Relaxed);
                        }
                    }
                });
            }
        });
        assert_eq!(allowed.load(Ordering::Relaxed), 20);
    }

    #[test]
    fn windows_count_only_admitted_calls_and_reset() {
        let dir = temp();
        let mut s = open(&dir, serde_json::json!({}));
        let peek = ["shared.peek", "k", "3", "60000"];
        assert_eq!(run(&mut s, &peek).unwrap()[..2], ["1", "3"]);
        let take = ["shared.take", "k", "3", "60000", "2"];
        assert_eq!(run(&mut s, &take).unwrap()[..2], ["1", "1"]);
        assert_eq!(run(&mut s, &take).unwrap()[..2], ["0", "1"]);
        assert_eq!(run(&mut s, &peek).unwrap()[..2], ["1", "1"]);
        assert_eq!(run(&mut s, &["shared.reset", "k"]).unwrap(), ["1"]);
        assert_eq!(run(&mut s, &take).unwrap()[..2], ["1", "1"]);
        let short = ["shared.take", "s", "1", "2000", "1"];
        assert_eq!(run(&mut s, &short).unwrap()[0], "1");
        assert_eq!(run(&mut s, &short).unwrap()[0], "0");
        pause(2100);
        assert_eq!(run(&mut s, &short).unwrap()[0], "1");
    }

    #[test]
    fn full_lock_and_limit_tables_fail_closed() {
        let dir = temp();
        let mut s = open(&dir, serde_json::json!({"maxKeys": 1}));
        assert!(run(&mut s, &["shared.lock", "a", "60000", "0"]).is_ok());
        assert_eq!(
            run(&mut s, &["shared.lock", "b", "60000", "0"]),
            Err("busy")
        );
        let a = ["shared.take", "a", "5", "60000", "1"];
        assert_eq!(run(&mut s, &a).unwrap()[0], "1");
        let b = ["shared.take", "b", "5", "60000", "1"];
        assert_eq!(run(&mut s, &b).unwrap()[..2], ["0", "0"]);
        assert_eq!(run(&mut s, &a).unwrap()[0], "1");
    }

    #[test]
    fn malformed_input_is_refused() {
        let dir = temp();
        let mut s = open(&dir, serde_json::json!({}));
        let long = "k".repeat(MAX_KEY_CHARS + 1);
        for fields in [
            vec!["shared.get", ""],
            vec!["shared.get", &long],
            vec!["shared.put", "k", "v", "0"],
            vec!["shared.put", "k", "v", "604800001"],
            vec!["shared.lock", "k", "60001", "0"],
            vec!["shared.lock", "k", "1000", "2001"],
            vec!["shared.take", "k", "0", "1000", "1"],
            vec!["shared.take", "k", "1", "1000", "-1"],
            vec!["shared.take", "k", "01", "1000", "1"],
        ] {
            assert_eq!(run(&mut s, &fields), Err("input"), "{fields:?}");
        }
        assert_eq!(run(&mut s, &["shared.get"]), Err("operation"));
        let value = "v".repeat(MAX_VALUE + 1);
        assert_eq!(
            run(&mut s, &["shared.put", "k", &value, "1000"]),
            Err("limit")
        );
        for json in [r#"{"path":"/x","extra":1}"#, r#"["/x",1,1,1]"#, "null"] {
            let mut input = serde_json::Deserializer::from_str(json);
            assert!(config(&mut input).is_err(), "{json}");
        }
    }

    #[test]
    fn a_large_write_evicts_in_bounded_steps() {
        let dir = temp();
        let rows = MAX_EVICTIONS * 2 + 10;
        let mut s = open(&dir, serde_json::json!({"maxBytes": rows}));
        s.db.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<?1)
             INSERT INTO entries(key,value,bytes,expires_at)
             SELECT 'row' || i, 'v', 1, 9000000000000 FROM n",
            [rows],
        )
        .unwrap();
        let large = "v".repeat(rows as usize);
        let put = ["shared.put", "large", &large, "1000"];
        // Each refused write keeps what it freed, so retrying makes progress.
        assert_eq!(run(&mut s, &put), Err("limit"));
        assert_eq!(total(&s.db, "entries").unwrap(), rows - MAX_EVICTIONS);
        assert_eq!(run(&mut s, &put), Err("limit"));
        assert!(run(&mut s, &put).is_ok());
        assert_eq!(total(&s.db, "entries").unwrap(), 1);
    }

    #[test]
    fn a_blocked_lock_stays_close_to_its_wait() {
        let dir = temp();
        let mut s = open(&dir, serde_json::json!({}));
        let mut writer = open(&dir, serde_json::json!({}));
        let held = writer
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .unwrap();
        let started = Instant::now();
        assert_eq!(
            run(&mut s, &["shared.lock", "k", "1000", "100"]),
            Err("busy")
        );
        assert!(started.elapsed() < BUSY);
        drop(held);
        assert!(run(&mut s, &["shared.lock", "k", "1000", "0"]).is_ok());
    }
}
