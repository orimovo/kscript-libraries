//! Values that an application keeps with a browser session. They hang on the
//! session and not on its secret, so they outlive a rotation and a sign-in.
use super::{Identity, Reply, digest};
use rusqlite::{Connection, OptionalExtension, TransactionBehavior, params};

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
                "DELETE FROM session_values WHERE sid=?1 AND ?2 IS NULL",
                None,
            ),
            ("all", []) => self.all(session),
            _ => Err("operation"),
        }
    }

    fn put(&mut self, secret: &str, key: &str, value: &str, flash: bool) -> Reply {
        if value.len() > MAX_VALUE {
            return Err("input");
        }
        // A visit too: it ends a session that was quiet for too long.
        self.visit(secret)?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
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
                    "SELECT count(*),sum(length(key)+length(CAST(value AS BLOB)))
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
        let run = |key: Option<&str>| -> rusqlite::Result<Vec<String>> {
            let mut statement = self.db.prepare(
                "SELECT key,value FROM session_values
                 WHERE sid=?1 AND NOT flash AND (?2 IS NULL OR key=?2) ORDER BY key",
            )?;
            let mut rows = statement.query(params![session, key])?;
            let mut values = vec![];
            while let Some(row) = rows.next()? {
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
        let mut run = |behaviour| -> rusqlite::Result<(Vec<String>, usize)> {
            let tx = self.db.transaction_with_behavior(behaviour)?;
            let (mut values, mut flashed) = (vec![], 0);
            {
                let mut statement = tx.prepare(
                    "SELECT key,value,flash FROM session_values WHERE sid=?1 ORDER BY key",
                )?;
                let mut rows = statement.query([session])?;
                while let Some(row) = rows.next()? {
                    values.extend([row.get(0)?, row.get(1)?]);
                    flashed += row.get::<_, usize>(2)?;
                }
            }
            if flashed > 0 && matches!(behaviour, TransactionBehavior::Immediate) {
                tx.execute(
                    "DELETE FROM session_values WHERE sid=?1 AND flash",
                    [session],
                )?;
            }
            tx.commit()?;
            Ok((values, flashed))
        };
        run(TransactionBehavior::Deferred)
            .and_then(|(values, flashed)| match flashed {
                0 => Ok(values),
                _ => run(TransactionBehavior::Immediate).map(|(values, _)| values),
            })
            .map_err(|_| "storage")
    }
}

fn take(db: &Connection, session: i64, key: &str) -> Reply {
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
fn number(db: &Connection, secret: &str) -> Result<Option<i64>, &'static str> {
    db.query_row(
        concat!(
            "UPDATE browsers SET sid=coalesce(sid,random()&9223372036854775807)
             WHERE digest=?1 AND ",
            live!(),
            " RETURNING sid"
        ),
        [digest(secret)],
        |row| row.get(0),
    )
    .optional()
    .map_err(|_| "storage")
}
