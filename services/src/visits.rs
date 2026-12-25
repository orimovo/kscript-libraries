//! What a site remembers of a visitor between requests, signed in or not. One
//! private file for every worker of this host, made on the first value. It has
//! only the digest of the id that the visitor's cookie holds.
use crate::{
    identity::{bound, database, digest, token},
    state::{now_ms, storage, write},
};
use rusqlite::{Connection, OptionalExtension, params};
use std::path::PathBuf;

type Result<T> = std::result::Result<T, &'static str>;

const HOUR: i64 = 3_600_000;
const DAY: i64 = 24 * HOUR;
/// A visit ends this long after the last time it was used.
const LIFE: i64 = 14 * DAY;
/// The longest a value can ask to be kept, whether the visitor comes or not.
const KEEP: i64 = 30 * DAY;
const MAX_VALUES: i64 = 32;
const MAX_VALUE: usize = 4_096;
const MAX_VISIT: i64 = 16 * 1024;

/// What the file may hold. Those that end first make room.
#[derive(Clone, Copy)]
struct Room {
    visits: i64,
    bytes: i64,
}

const ROOM: Room = Room {
    visits: 1_000_000,
    bytes: 256 << 20,
};
/// Bounds the work, and so the time, of one write.
const BATCH: i64 = 512;

// Triggers keep the totals, so that no request counts a table.
const SCHEMA: &str = "
    CREATE TABLE visits (
        id INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE,
        moved_ms INTEGER NOT NULL, ends_ms INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX visits_end ON visits(ends_ms);
    CREATE TABLE kept (
        visit INTEGER NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL,
        size INTEGER NOT NULL, ends_ms INTEGER,
        PRIMARY KEY (visit, name)
    ) STRICT, WITHOUT ROWID;
    CREATE TABLE totals (visits INTEGER NOT NULL, bytes INTEGER NOT NULL) STRICT;
    INSERT INTO totals VALUES (0,0);
    CREATE TRIGGER visit_added AFTER INSERT ON visits BEGIN
        UPDATE totals SET visits=visits+1; END;
    CREATE TRIGGER visit_removed AFTER DELETE ON visits BEGIN
        UPDATE totals SET visits=visits-1;
        DELETE FROM kept WHERE visit=old.id; END;
    CREATE TRIGGER kept_added AFTER INSERT ON kept BEGIN
        UPDATE totals SET bytes=bytes+new.size; END;
    CREATE TRIGGER kept_changed AFTER UPDATE ON kept BEGIN
        UPDATE totals SET bytes=bytes-old.size+new.size; END;
    CREATE TRIGGER kept_removed AFTER DELETE ON kept BEGIN
        UPDATE totals SET bytes=bytes-old.size; END;";

pub struct Visits {
    path: PathBuf,
    db: Option<Connection>,
    room: Room,
}

fn named(name: &str) -> Result<&str> {
    let plain = |b: u8| b.is_ascii_alphanumeric() || b"._-".contains(&b);
    if name.is_empty() || name.len() > 64 || !name.bytes().all(plain) {
        return Err("input");
    }
    Ok(name)
}

/// A visit that has not ended, by the id that its cookie holds.
fn find(db: &Connection, id: &str, now: i64) -> Result<Option<(i64, i64)>> {
    if id.len() != 64 {
        return Ok(None);
    }
    db.query_row(
        "SELECT id, moved_ms FROM visits WHERE digest=?1 AND ends_ms>?2",
        params![digest(id), now],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
    .optional()
    .map_err(storage)
}

/// Lengthens the life of a visit, at most once an hour. The answer is whether
/// the cookie has to say so too.
fn touch(db: &Connection, (visit, moved): (i64, i64), now: i64) -> Result<bool> {
    if (moved..moved + HOUR).contains(&now) {
        return Ok(false);
    }
    db.execute(
        "UPDATE visits SET moved_ms=?2, ends_ms=max(ends_ms, ?3) WHERE id=?1",
        params![visit, now, now + LIFE],
    )
    .map(|_| true)
    .map_err(storage)
}

fn flag(value: bool) -> String {
    u8::from(value).to_string()
}

impl Visits {
    pub fn new(path: PathBuf) -> Self {
        Self {
            path,
            db: None,
            room: ROOM,
        }
    }

    /// None while there is no file, so that a reader does not make one.
    fn open(&mut self, make: bool) -> Result<Option<&mut Connection>> {
        if self.db.is_none() {
            if !make && self.path.symlink_metadata().is_err() {
                return Ok(None);
            }
            let path = self.path.to_str().ok_or("storage")?;
            let db = database(path, i32::from_be_bytes(*b"KSVI"), SCHEMA)?;
            // What a visitor had removed is not left in the free pages. The
            // last write before a power failure may be lost.
            db.execute_batch("PRAGMA secure_delete=ON; PRAGMA synchronous=NORMAL;")
                .map_err(storage)?;
            self.db = Some(db);
        }
        Ok(self.db.as_mut())
    }

    pub fn call(&mut self, fields: &[String]) -> Result<Vec<String>> {
        let fields: Vec<&str> = fields.iter().map(String::as_str).collect();
        match fields[..] {
            ["visit.get", id, name] => self.get(id, named(name)?),
            ["visit.put", id, name, value, keep] => {
                let keep = bound(keep, 0, KEEP)?;
                self.put(id, named(name)?, value, keep)
            }
            ["visit.forget", id, name] => self.remove(id, Some(named(name)?)),
            ["visit.clear", id] => self.remove(id, None),
            _ => Err("operation"),
        }
    }

    /// Whether to send the cookie again, and the value when there is one.
    fn get(&mut self, id: &str, name: &str) -> Result<Vec<String>> {
        let now = now_ms();
        let Some(db) = self.open(false)? else {
            return Ok(vec![flag(false)]);
        };
        let Some(visit) = find(db, id, now)? else {
            return Ok(vec![flag(false)]);
        };
        let found: Option<String> = db
            .query_row(
                "SELECT value FROM kept WHERE visit=?1 AND name=?2 AND (ends_ms IS NULL OR ends_ms>?3)",
                params![visit.0, name, now],
                |row| row.get(0),
            )
            .optional()
            .map_err(storage)?;
        let mut reply = vec![flag(touch(db, visit, now)?)];
        reply.extend(found);
        Ok(reply)
    }

    /// The id of the visit, and whether to send its cookie. An id that nobody
    /// was given is never taken over: the visit gets one of its own.
    fn put(&mut self, id: &str, name: &str, value: &str, keep: i64) -> Result<Vec<String>> {
        if value.len() > MAX_VALUE {
            return Err("limit");
        }
        let (room, now) = (self.room, now_ms());
        let db = self.open(true)?.ok_or("storage")?;
        let tx = write(db)?;
        tx.execute(
            "DELETE FROM visits WHERE id IN (SELECT id FROM visits WHERE ends_ms<=?1 ORDER BY ends_ms LIMIT ?2)",
            params![now, BATCH],
        )
        .map_err(storage)?;
        let (id, visit, send) = match find(&tx, id, now)? {
            Some(visit) => (id.to_owned(), visit.0, touch(&tx, visit, now)?),
            None => {
                let id = token()?;
                tx.execute(
                    "INSERT INTO visits(digest,moved_ms,ends_ms) VALUES (?1,?2,?3)",
                    params![digest(&id), now, now + LIFE],
                )
                .map_err(storage)?;
                (id, tx.last_insert_rowid(), true)
            }
        };
        let ends = (keep > 0).then_some(now + keep);
        tx.execute(
            "DELETE FROM kept WHERE visit=?1 AND ends_ms<=?2",
            params![visit, now],
        )
        .map_err(storage)?;
        tx.execute(
            "INSERT INTO kept(visit,name,value,size,ends_ms) VALUES (?1,?2,?3,?4,?5)
             ON CONFLICT(visit,name) DO UPDATE SET
             value=excluded.value, size=excluded.size, ends_ms=excluded.ends_ms",
            params![visit, name, value, (name.len() + value.len()) as i64, ends],
        )
        .map_err(storage)?;
        let (values, size): (i64, i64) = tx
            .query_row(
                "SELECT count(*), sum(size) FROM kept WHERE visit=?1",
                [visit],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .map_err(storage)?;
        if values > MAX_VALUES || size > MAX_VISIT {
            return Err("limit");
        }
        // It lasts as long as the last of its values asks for.
        tx.execute(
            "UPDATE visits SET ends_ms=max(ends_ms, ?2) WHERE id=?1",
            params![visit, ends.unwrap_or(0)],
        )
        .map_err(storage)?;
        let full = |tx: &Connection| {
            tx.query_row(
                "SELECT visits>?1 OR bytes>?2 FROM totals",
                params![room.visits, room.bytes],
                |row| row.get::<_, bool>(0),
            )
            .map_err(storage)
        };
        // What is left over goes with the next writes. A refusal here would
        // hold for every visitor until a visit ends.
        let mut left = BATCH;
        while left > 0 && full(&tx)? {
            let gone = tx
                .execute(
                    "DELETE FROM visits WHERE id=(SELECT id FROM visits WHERE id<>?1 ORDER BY ends_ms LIMIT 1)",
                    [visit],
                )
                .map_err(storage)?;
            left -= 1;
            if gone == 0 {
                return Err("limit");
            }
        }
        tx.commit().map_err(storage)?;
        Ok(vec![id, flag(send)])
    }

    /// One value, or the whole visit.
    fn remove(&mut self, id: &str, name: Option<&str>) -> Result<Vec<String>> {
        let now = now_ms();
        let Some(db) = self.open(false)? else {
            return Ok(vec![]);
        };
        if let Some((visit, _)) = find(db, id, now)? {
            match name {
                Some(name) => db.execute(
                    "DELETE FROM kept WHERE visit=?1 AND name=?2",
                    params![visit, name],
                ),
                None => db.execute("DELETE FROM visits WHERE id=?1", [visit]),
            }
            .map_err(storage)?;
        }
        Ok(vec![])
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lab;

    fn ask(visits: &mut Visits, fields: &[&str]) -> Result<Vec<String>> {
        let fields: Vec<String> = fields.iter().map(|field| field.to_string()).collect();
        visits.call(&fields)
    }

    /// Windows keeps a file that is open, so the store is closed before its
    /// folder goes.
    fn removed(dir: PathBuf, open: impl Sized) {
        drop(open);
        std::fs::remove_dir_all(dir).unwrap();
    }

    fn later(visits: &mut Visits, ms: i64) {
        let db = visits.db.as_ref().unwrap();
        db.execute(
            "UPDATE visits SET moved_ms=moved_ms-?1, ends_ms=ends_ms-?1",
            [ms],
        )
        .unwrap();
        db.execute("UPDATE kept SET ends_ms=ends_ms-?1", [ms])
            .unwrap();
    }

    #[test]
    fn a_visit_keeps_its_values_for_the_one_who_has_its_id() {
        let dir = lab::folder("visits");
        let path = dir.join("visits.sqlite");
        let mut visits = Visits::new(path.clone());
        // Reading makes nothing, and neither does an id that nobody gave out.
        assert_eq!(ask(&mut visits, &["visit.get", "", "cart"]).unwrap(), ["0"]);
        assert!(!path.exists());
        let guess = "a".repeat(64);
        let made = ask(&mut visits, &["visit.put", &guess, "cart", "[7]", "0"]).unwrap();
        let [id, sent] = &made[..] else {
            panic!("{made:?}")
        };
        assert!(id != &guess && id.len() == 64 && sent == "1");
        assert_eq!(
            ask(&mut visits, &["visit.get", &guess, "cart"]).unwrap(),
            ["0"]
        );
        assert_eq!(
            ask(&mut visits, &["visit.get", id, "cart"]).unwrap(),
            ["0", "[7]"]
        );
        // Another process of the host reads the same, and the file has no id.
        let mut other = Visits::new(path.clone());
        assert_eq!(
            ask(&mut other, &["visit.get", id, "cart"]).unwrap(),
            ["0", "[7]"]
        );
        let again = ask(&mut other, &["visit.put", id, "cart", "[8]", "0"]).unwrap();
        assert_eq!(again, [id.as_str(), "0"]);
        let known = |id: &str| -> i64 {
            let db = visits.db.as_ref().unwrap();
            db.query_row("SELECT count(*) FROM visits WHERE digest=?1", [id], |row| {
                row.get(0)
            })
            .unwrap()
        };
        assert_eq!((known(id), known(&digest(id))), (0, 1));
        ask(&mut visits, &["visit.forget", id, "cart"]).unwrap();
        assert_eq!(ask(&mut visits, &["visit.get", id, "cart"]).unwrap(), ["0"]);
        ask(&mut visits, &["visit.clear", id]).unwrap();
        let fresh = ask(&mut visits, &["visit.put", id, "cart", "1", "0"]).unwrap();
        assert!(&fresh[0] != id && fresh[1] == "1");
        removed(dir, (visits, other));
    }

    #[test]
    fn many_small_visits_never_refuse_a_large_one() {
        let dir = lab::folder("visits-small");
        let mut visits = Visits::new(dir.join("visits.sqlite"));
        ask(&mut visits, &["visit.put", "", "a", "1", "0"]).unwrap();
        let db = visits.db.as_ref().unwrap();
        db.execute_batch(
            "WITH RECURSIVE n(i) AS (SELECT 2 UNION ALL SELECT i+1 FROM n WHERE i<2000)
             INSERT INTO visits(digest,moved_ms,ends_ms) SELECT i, moved_ms, ends_ms FROM n, visits;
             INSERT OR IGNORE INTO kept SELECT id, 'a', '1', 2, NULL FROM visits;",
        )
        .unwrap();
        visits.room.bytes = 5_000;
        let held = |visits: &Visits| -> i64 {
            let db = visits.db.as_ref().unwrap();
            db.query_row("SELECT bytes FROM totals", [], |row| row.get(0))
                .unwrap()
        };
        assert_eq!(held(&visits), 4_000);
        let long = "x".repeat(MAX_VALUE);
        let id = ask(&mut visits, &["visit.put", "", "b", &long, "0"])
            .unwrap()
            .remove(0);
        // One write makes a part of the room, and the next ones the rest.
        for _ in 0..4 {
            ask(&mut visits, &["visit.put", &id, "b", &long, "0"]).unwrap();
        }
        assert!(held(&visits) <= 5_000);
        removed(dir, visits);
    }

    #[test]
    fn a_visit_ends_two_weeks_after_its_last_use() {
        let dir = lab::folder("visits-life");
        let mut visits = Visits::new(dir.join("visits.sqlite"));
        let id = ask(&mut visits, &["visit.put", "", "a", "1", "0"])
            .unwrap()
            .remove(0);
        ask(&mut visits, &["visit.put", &id, "short", "1", "1000"]).unwrap();
        later(&mut visits, 1000);
        assert_eq!(
            ask(&mut visits, &["visit.get", &id, "short"]).unwrap(),
            ["0"]
        );
        // The cookie is told once an hour, not at every request.
        later(&mut visits, HOUR);
        assert_eq!(
            ask(&mut visits, &["visit.get", &id, "a"]).unwrap(),
            ["1", "1"]
        );
        assert_eq!(
            ask(&mut visits, &["visit.get", &id, "a"]).unwrap(),
            ["0", "1"]
        );
        later(&mut visits, LIFE - HOUR);
        assert_eq!(
            ask(&mut visits, &["visit.get", &id, "a"]).unwrap(),
            ["1", "1"]
        );
        // A value can ask for more than that, whether the visitor comes or not.
        ask(
            &mut visits,
            &["visit.put", &id, "long", "2", &KEEP.to_string()],
        )
        .unwrap();
        later(&mut visits, KEEP - HOUR);
        assert_eq!(
            ask(&mut visits, &["visit.get", &id, "long"]).unwrap(),
            ["1", "2"]
        );
        later(&mut visits, LIFE);
        assert_eq!(ask(&mut visits, &["visit.get", &id, "a"]).unwrap(), ["0"]);
        // The next write takes away what has ended.
        ask(&mut visits, &["visit.put", "", "a", "1", "0"]).unwrap();
        let db = visits.db.as_ref().unwrap();
        let left: (i64, i64) = db
            .query_row("SELECT visits, bytes FROM totals", [], |row| {
                Ok((row.get(0)?, row.get(1)?))
            })
            .unwrap();
        assert_eq!(left, (1, 2));
        removed(dir, visits);
    }

    #[test]
    fn sizes_and_names_have_limits_and_the_first_to_end_makes_room() {
        let dir = lab::folder("visits-limits");
        let mut visits = Visits::new(dir.join("visits.sqlite"));
        let long = "x".repeat(MAX_VALUE);
        for (name, value, keep, code) in [
            ("", "1", "0", "input"),
            ("a b", "1", "0", "input"),
            ("a\n", "1", "0", "input"),
            (&*"n".repeat(65), "1", "0", "input"),
            ("a", "1", "-1", "input"),
            ("a", "1", &(KEEP + 1).to_string(), "input"),
            ("a", &format!("{long}x"), "0", "limit"),
        ] {
            assert_eq!(
                ask(&mut visits, &["visit.put", "", name, value, keep]),
                Err(code),
                "{name}"
            );
        }
        let id = ask(&mut visits, &["visit.put", "", "v0", &long, "0"])
            .unwrap()
            .remove(0);
        for n in 1..3 {
            ask(
                &mut visits,
                &["visit.put", &id, &format!("v{n}"), &long, "0"],
            )
            .unwrap();
        }
        // The fourth does not fit, and leaves the others as they were.
        assert_eq!(
            ask(&mut visits, &["visit.put", &id, "v3", &long, "0"]),
            Err("limit")
        );
        assert_eq!(
            ask(&mut visits, &["visit.get", &id, "v2"]).unwrap().len(),
            2
        );
        let many = ask(&mut visits, &["visit.put", "", "v0", "1", "0"])
            .unwrap()
            .remove(0);
        for n in 1..MAX_VALUES {
            ask(
                &mut visits,
                &["visit.put", &many, &format!("v{n}"), "1", "0"],
            )
            .unwrap();
        }
        assert_eq!(
            ask(&mut visits, &["visit.put", &many, "one-more", "1", "0"]),
            Err("limit")
        );
        visits.room = Room {
            visits: 2,
            bytes: 1 << 20,
        };
        let last = ask(&mut visits, &["visit.put", "", "a", "1", "0"])
            .unwrap()
            .remove(0);
        assert_eq!(ask(&mut visits, &["visit.get", &id, "v0"]).unwrap(), ["0"]);
        assert_eq!(
            ask(&mut visits, &["visit.get", &last, "a"]).unwrap(),
            ["0", "1"]
        );
        visits.room.bytes = 1;
        assert_eq!(
            ask(&mut visits, &["visit.put", &last, "a", "1", "0"]),
            Err("limit")
        );
        removed(dir, visits);
    }
}
