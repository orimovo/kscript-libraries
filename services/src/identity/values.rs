//! Values that an application keeps with a browser session. They hang on the
//! session and not on its secret, so they outlive a rotation and a sign-in.
use super::{Identity, Reply, digest};
use super::db::{self, Db, OptionalExtension, params};

const MAX_VALUES: i64 = 32;
const MAX_KEY: usize = 64;
const MAX_VALUE: usize = 4096;
const MAX_BYTES: i64 = 16_384;

fn checked_key(key: &str) -> Result<&str, &'static str> {
    let sound = (1..=MAX_KEY).contains(&key.len())
        && !key.starts_with('_')
        && key
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_-.".contains(&b));
    if sound { Ok(key) } else { Err("input") }
}

impl Identity {
    /// The caller names a session by its secret alone, so it reaches no other.
    pub(super) fn values(&mut self, op: &str, secret: &str, args: &[String]) -> Reply {
        let op = op.strip_prefix("auth.values.").ok_or("operation")?;
        if let ("put" | "flash", [key, value]) = (op, args) {
            return self.put(secret, checked_key(key)?, value, op == "flash");
        }
        if self.db.kept().is_some() {
            return self.kept_values(op, secret, args);
        }
        let (session, shown) = self.visit(secret)?;
        // Reading must not write, so a session without values has no number.
        let session = session.unwrap_or(-1);
        let changed = |sql: &str, key: Option<&str>| {
            self.db
                .execute(sql, params![session, key])
                .map(|n| vec![n.to_string()])
                .map_err(|_| "storage")
        };
        match (op, args) {
            ("get", [key]) => self.get(session, checked_key(key)?),
            // For a page that another site opened: a signed-in person's values,
            // as they are. The proof comes alone for a guest.
            ("look", keys) if shown.len() > 1 => self.look(session, keys),
            ("look", _) => Err("credentials"),
            ("pull", [key]) => take(&self.db, session, checked_key(key)?),
            ("has", [key]) => self
                .db
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM session_values WHERE sid=?1 AND key=?2)",
                    params![session, checked_key(key)?],
                    |row| row.get::<_, u8>(0),
                )
                .map(|found| vec![found.to_string()])
                .map_err(|_| "storage"),
            ("forget", [key]) => changed(
                "DELETE FROM session_values WHERE sid=?1 AND key=?2",
                Some(checked_key(key)?),
            ),
            ("flush", []) => changed(
                "DELETE FROM session_values WHERE sid=?1 AND CAST(?2 AS TEXT) IS NULL",
                None,
            ),
            ("all", []) => self.all(session),
            _ => Err("operation"),
        }
    }

    /// The same for a session that Redis holds. Each is one run there.
    fn kept_values(&self, op: &str, secret: &str, args: &[String]) -> Reply {
        // The visit ends what may not be read, and says who is signed in.
        let shown = self.visit(secret)?.1;
        let kept = self.db.kept().ok_or("storage")?;
        match (op, args) {
            ("get" | "pull" | "has" | "forget", [key]) => {
                kept.values(secret, &[op, checked_key(key)?])
            }
            ("flush", []) => kept.values(secret, &["flush"]),
            ("all", []) => kept.values(secret, &["all"]),
            ("look", _) if shown.len() <= 1 => Err("credentials"),
            ("look", []) => kept.values(secret, &["look"]),
            ("look", [key]) => {
                let key = checked_key(key)?;
                let all = kept.values(secret, &["look"])?;
                let found = all.chunks(2).find(|pair| pair[0] == key);
                found.map(|pair| vec![pair[1].clone()]).ok_or("missing")
            }
            _ => Err("operation"),
        }
    }

    fn put(&mut self, secret: &str, key: &str, value: &str, flash: bool) -> Reply {
        if value.len() > MAX_VALUE {
            return Err("input");
        }
        // A visit too: it ends a session that was quiet for too long.
        self.visit(secret)?;
        if let Some(kept) = self.db.kept() {
            if kept.visit(&self.db, secret)?.is_none() {
                self.guests.hold(&self.db, secret)?;
            }
            let (most, bytes) = (MAX_VALUES.to_string(), MAX_BYTES.to_string());
            let flash = if flash { "1" } else { "0" };
            return kept.values(secret, &["put", key, value, flash, &most, &bytes]);
        }
        let tx = self
            .db
            .write()
            .map_err(|_| "storage")?;
        let session = match number(&tx, secret)? {
            Some(session) => session,
            None => {
                self.guests.hold(&tx, secret)?;
                number(&tx, secret)?.ok_or("credentials")?
            }
        };
        let (count, bytes): (i64, i64) = tx
            .execute(
                "INSERT INTO session_values(sid,key,value,flash) VALUES(?1,?2,?3,?4)
                 ON CONFLICT(sid,key) DO UPDATE SET value=excluded.value,flash=excluded.flash",
                params![session, key, value, flash],
            )
            .and_then(|_| {
                tx.query_row(
                    "SELECT count(*),sum(octet_length(key)+octet_length(value))
                     FROM session_values WHERE sid=?1",
                    [session],
                    |row| Ok((row.get(0)?, row.get(1)?)),
                )
            })
            .map_err(|_| "storage")?;
        if count > MAX_VALUES || bytes > MAX_BYTES {
            return Err("input");
        }
        tx.commit().map_err(|_| "storage")?;
        Ok(vec![])
    }

    /// A flashed value goes at its first read.
    fn get(&self, session: i64, key: &str) -> Reply {
        let (value, flash): (String, bool) = self
            .db
            .query_row(
                "SELECT value,flash FROM session_values WHERE sid=?1 AND key=?2",
                params![session, key],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("missing")?;
        if flash {
            // Two requests at once: only one of them gets it.
            return take(&self.db, session, key);
        }
        Ok(vec![value])
    }

    /// Removes nothing, so a flashed value is not given: its one read comes later.
    fn look(&self, session: i64, keys: &[String]) -> Reply {
        let run = |key: Option<&str>| -> db::Result<Vec<String>> {
            let rows = self.db.query(
                "SELECT key,value FROM session_values
                 WHERE sid=?1 AND NOT flash AND (CAST(?2 AS TEXT) IS NULL OR key=?2) ORDER BY key",
                params![session, key],
            )?;
            let mut values = vec![];
            for row in &rows {
                values.extend([row.get(0)?, row.get(1)?]);
            }
            Ok(values)
        };
        match keys {
            [] => run(None).map_err(|_| "storage"),
            [key] => match run(Some(checked_key(key)?)).map_err(|_| "storage")?.pop() {
                Some(value) => Ok(vec![value]),
                None => Err("missing"),
            },
            _ => Err("operation"),
        }
    }

    fn all(&mut self, session: i64) -> Reply {
        // A read that finds nothing to remove takes no write lock.
        let run = |write: bool| -> db::Result<(Vec<String>, usize)> {
            let tx = if write {
                self.db.write()?
            } else {
                self.db.read()?
            };
            let (mut values, mut flashed) = (vec![], 0);
            let rows = tx.query(
                "SELECT key,value,flash FROM session_values WHERE sid=?1 ORDER BY key",
                [session],
            )?;
            for row in &rows {
                values.extend([row.get(0)?, row.get(1)?]);
                flashed += row.get::<_, usize>(2)?;
            }
            if flashed > 0 && write {
                tx.execute(
                    "DELETE FROM session_values WHERE sid=?1 AND flash",
                    [session],
                )?;
            }
            tx.commit()?;
            Ok((values, flashed))
        };
        run(false)
            .and_then(|(values, flashed)| match flashed {
                0 => Ok(values),
                _ => run(true).map(|(values, _)| values),
            })
            .map_err(|_| "storage")
    }
}

fn take(db: &Db, session: i64, key: &str) -> Reply {
    db.query_row(
        "DELETE FROM session_values WHERE sid=?1 AND key=?2 RETURNING value",
        params![session, key],
        |row| row.get(0),
    )
    .optional()
    .map_err(|_| "storage")?
    .map(|value| vec![value])
    .ok_or("missing")
}

/// The number that the values of a session hang on, made at its first value.
/// It is random and never negative, so no later session gets the same one.
fn number(db: &Db, secret: &str) -> Result<Option<i64>, &'static str> {
    let mut random = [0u8; 8];
    getrandom::fill(&mut random).map_err(|_| "random")?;
    db.query_row(
        concat!(
            "UPDATE browsers SET sid=coalesce(sid,?2)
             WHERE digest=?1 AND ",
            live!(),
            " RETURNING sid"
        ),
        params![digest(secret), i64::from_le_bytes(random) & i64::MAX],
        |row| row.get(0),
    )
    .optional()
    .map_err(|_| "storage")
}
