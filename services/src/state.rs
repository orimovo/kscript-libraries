//! What the provider keeps for itself between calls, in one private file that
//! every worker of this host opens: letters for later, caught letters, counted
//! failures, questions to a model and what may still be sent this minute.
use crate::identity::database;
use rusqlite::{Connection, OptionalExtension, Transaction, TransactionBehavior, params};
use std::{
    path::PathBuf,
    time::{SystemTime, UNIX_EPOCH},
};

type Result<T> = std::result::Result<T, &'static str>;

const SCHEMA: &str = "
    CREATE TABLE marks (name TEXT PRIMARY KEY, value INTEGER NOT NULL) STRICT;
    CREATE TABLE slots (name TEXT PRIMARY KEY, next_ms INTEGER NOT NULL) STRICT;
    CREATE TABLE kept (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
        mailer TEXT NOT NULL, people TEXT NOT NULL, body TEXT NOT NULL, size INTEGER NOT NULL,
        at_ms INTEGER NOT NULL, sent INTEGER NOT NULL DEFAULT 0, held_until_ms INTEGER NOT NULL DEFAULT 0
    ) STRICT;
    CREATE TABLE caught (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        mailer TEXT NOT NULL, people TEXT NOT NULL, body TEXT NOT NULL, size INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE reports (
        type TEXT NOT NULL, code TEXT NOT NULL, place TEXT NOT NULL, message TEXT NOT NULL,
        count INTEGER NOT NULL, taken INTEGER NOT NULL DEFAULT 0,
        first_ms INTEGER NOT NULL, last_ms INTEGER NOT NULL,
        PRIMARY KEY (type, code, place)
    ) STRICT;
    CREATE TABLE asks (
        id TEXT PRIMARY KEY, entry TEXT NOT NULL, state TEXT NOT NULL,
        talk TEXT NOT NULL, reply TEXT NOT NULL, size INTEGER NOT NULL,
        taken INTEGER NOT NULL, made_ms INTEGER NOT NULL, until_ms INTEGER NOT NULL,
        holder TEXT NOT NULL, held_until_ms INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX asks_made ON asks(made_ms);
    CREATE TABLE fakes (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, body TEXT NOT NULL, size INTEGER NOT NULL
    ) STRICT;";

/// Where the file is. Each thread opens its own connection.
#[derive(Clone)]
pub(crate) struct State(PathBuf);

pub(crate) fn storage(_: rusqlite::Error) -> &'static str {
    "storage"
}

pub(crate) fn now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |time| time.as_millis() as i64)
}

impl State {
    pub(crate) fn new(path: PathBuf) -> Self {
        Self(path)
    }

    pub(crate) fn exists(&self) -> bool {
        self.0.symlink_metadata().is_ok()
    }

    /// Makes the file on first use, so that nobody finds one who needs none.
    pub(crate) fn open(&self) -> Result<Connection> {
        let path = self.0.to_str().ok_or("storage")?;
        let db = database(path, i32::from_be_bytes(*b"KSST"), SCHEMA)?;
        // A letter that was removed is not left in the free pages.
        db.execute_batch("PRAGMA secure_delete=ON;")
            .map_err(storage)?;
        Ok(db)
    }
}

/// Holds the write lock from the start, so that what was read stays true.
pub(crate) fn write(db: &mut Connection) -> Result<Transaction<'_>> {
    db.transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(storage)
}

pub(crate) fn mark(db: &Connection, name: &str) -> Result<i64> {
    db.query_row("SELECT value FROM marks WHERE name=?1", [name], |row| {
        row.get(0)
    })
    .optional()
    .map(|value| value.unwrap_or(0))
    .map_err(storage)
}

pub(crate) fn set_mark(db: &Connection, name: &str, value: i64) -> Result<()> {
    db.execute(
        "INSERT OR REPLACE INTO marks VALUES(?1,?2)",
        params![name, value],
    )
    .map(|_| ())
    .map_err(storage)
}

/// Takes one of `per_minute` for every worker together: that many at once, and
/// then one as each comes free. Otherwise says how many milliseconds to wait.
pub(crate) fn take(
    db: &mut Connection,
    name: &str,
    per_minute: u32,
) -> Result<std::result::Result<(), i64>> {
    const MINUTE: i64 = 60_000;
    let step = MINUTE / i64::from(per_minute.max(1));
    let tx = write(db)?;
    let now = now_ms();
    let next: i64 = tx
        .query_row("SELECT next_ms FROM slots WHERE name=?1", [name], |row| {
            row.get(0)
        })
        .optional()
        .map_err(storage)?
        .unwrap_or(0)
        // A clock that was set back must not block for longer than a minute.
        .clamp(now, now + MINUTE);
    let wait = next + step - (now + MINUTE);
    if wait > 0 {
        return Ok(Err(wait));
    }
    tx.execute(
        "INSERT OR REPLACE INTO slots VALUES(?1,?2)",
        params![name, next + step],
    )
    .map_err(storage)?;
    tx.commit().map_err(storage)?;
    Ok(Ok(()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lab;

    #[test]
    fn workers_share_the_slots_of_a_minute() {
        let dir = lab::folder("state");
        let state = State::new(dir.join("state.sqlite"));
        let taken: usize = lab::race(
            || state.open().unwrap(),
            |db, _| {
                (0..3)
                    .filter(|_| take(db, "mail", 10).unwrap().is_ok())
                    .count()
            },
        )
        .into_iter()
        .sum();
        assert_eq!(taken, 10);
        let mut db = state.open().unwrap();
        let wait = take(&mut db, "mail", 10).unwrap().unwrap_err();
        assert!((1..=6000).contains(&wait), "{wait}");
        // Another name has slots of its own.
        assert!(take(&mut db, "other", 1).unwrap().is_ok());
        assert!(take(&mut db, "other", 1).unwrap().is_err());
        // Left by a clock that ran a year ahead.
        db.execute("UPDATE slots SET next_ms=next_ms+31536000000", [])
            .unwrap();
        assert!(take(&mut db, "mail", 10).unwrap().unwrap_err() <= 60_000);
        drop(db);
        std::fs::remove_dir_all(dir).unwrap();
    }
}
