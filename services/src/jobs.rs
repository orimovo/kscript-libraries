//! One row per outstanding job. While leased, available_at is the deadline.
//! The final expired attempt remains visible as a failure even after a crash.
use crate::identity::{bound, database, digest, token};
use rusqlite::{Connection, OptionalExtension, params};

type Reply = Result<Vec<String>, &'static str>;

pub struct Jobs(Connection);

fn queue(name: &str) -> Result<&str, &'static str> {
    if name.len() > 128
        || !name.split('-').all(|word| {
            !word.is_empty()
                && word
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        })
    {
        return Err("input");
    }
    Ok(name)
}

impl Jobs {
    pub fn open(path: &str) -> Result<Self, &'static str> {
        database(
            path,
            i32::from_be_bytes(*b"KSJB"),
            "
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                dedup_key TEXT,
                payload TEXT NOT NULL,
                available_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL,
                lease_hash TEXT,
                UNIQUE(name, dedup_key)
            ) STRICT;
            CREATE INDEX ready_jobs ON jobs(name,available_at,id) WHERE attempts<max_attempts;
        ",
        )
        .map(Self)
    }

    pub fn call(&mut self, fields: &[String]) -> Reply {
        match fields {
            [op, name, data, delay, max, key] if op == "queue.enqueue" => self.enqueue(
                queue(name)?,
                data,
                bound(delay, 0, 2_592_000)?,
                bound(max, 1, 100)?,
                key,
            ),
            [op, name, ttl] if op == "queue.reserve" => {
                self.reserve(queue(name)?, bound(ttl, 1, 86_400)?)
            }
            [op, id, lease] if op == "queue.ack" => {
                let count = self.0.execute(
                    "DELETE FROM jobs WHERE id=?1 AND lease_hash=?2 AND available_at>unixepoch('subsec')",
                    params![bound(id, 1, i64::MAX)?, digest(lease)],
                ).map_err(|_| "storage")?;
                Ok(vec![count.to_string()])
            }
            [op, id, lease, delay] if op == "queue.retry" => {
                // A failed final attempt is terminal even if the caller asks for a delay.
                let count = self
                    .0
                    .execute(
                        "UPDATE jobs SET lease_hash=NULL, available_at=unixepoch('subsec')+?3
                     WHERE id=?1 AND lease_hash=?2 AND available_at>unixepoch('subsec')",
                        params![
                            bound(id, 1, i64::MAX)?,
                            digest(lease),
                            bound(delay, 0, 2_592_000)?
                        ],
                    )
                    .map_err(|_| "storage")?;
                Ok(vec![count.to_string()])
            }
            [op, name] if op == "queue.failed" => {
                let count: i64 = self
                    .0
                    .query_row(
                        "SELECT count(*) FROM jobs WHERE name=?1 AND attempts>=max_attempts
                     AND (lease_hash IS NULL OR available_at<=unixepoch('subsec'))",
                        [queue(name)?],
                        |row| row.get(0),
                    )
                    .map_err(|_| "storage")?;
                Ok(vec![count.to_string()])
            }
            _ => Err("operation"),
        }
    }

    fn enqueue(&mut self, name: &str, data: &str, delay: i64, max: i64, key: &str) -> Reply {
        if data.len() > 65_536 || key.len() > 256 {
            return Err("input");
        }
        // An omitted key becomes NULL so every enqueue is independent.
        // Never overwrite an existing job or silently drop a different payload.
        let tx = self.0.transaction().map_err(|_| "storage")?;
        let id: i64 = tx
            .query_row(
                "INSERT INTO jobs(name,payload,available_at,max_attempts,dedup_key)
             VALUES(?1,?2,unixepoch('subsec')+?3,?4,NULLIF(?5,''))
             ON CONFLICT(name,dedup_key) DO UPDATE SET dedup_key=excluded.dedup_key
             WHERE jobs.payload=excluded.payload AND jobs.max_attempts=excluded.max_attempts
             RETURNING id",
                params![name, data, delay, max, key],
                |row| row.get(0),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("conflict")?;
        tx.commit().map_err(|_| "storage")?;
        Ok(vec![id.to_string()])
    }

    fn reserve(&mut self, name: &str, ttl: i64) -> Reply {
        let lease = token()?;
        // Selection, attempt counting and leasing are one write. The SQL clock
        // advances while waiting for other workers to release the write lock.
        let tx = self.0.transaction().map_err(|_| "storage")?;
        let job = tx.prepare_cached(
            "UPDATE jobs SET attempts=attempts+1, lease_hash=?2, available_at=unixepoch('subsec')+?3
             WHERE id=(SELECT id FROM jobs
                       WHERE name=?1 AND available_at<=unixepoch('subsec') AND attempts<max_attempts
                       ORDER BY available_at,id LIMIT 1)
             RETURNING id,payload,attempts,CAST(round(available_at*1000) AS INTEGER)",
        ).map_err(|_| "storage")?.query_row(
            params![name, digest(&lease), ttl],
            |row| Ok(vec![
                row.get::<_, i64>(0)?.to_string(), row.get(1)?,
                row.get::<_, i64>(2)?.to_string(), lease, row.get::<_, i64>(3)?.to_string(),
            ]),
        ).optional().map_err(|_| "storage")?.ok_or("empty")?;
        tx.commit().map_err(|_| "storage")?;
        Ok(job)
    }
}
