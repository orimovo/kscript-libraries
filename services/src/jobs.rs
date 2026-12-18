//! One row per outstanding job. While leased, available_at is the deadline.
//! The final expired attempt remains visible as a failure even after a crash.
use crate::identity::{bound, database, digest, token};
use rusqlite::{Connection, OptionalExtension, TransactionBehavior, params};

type Reply = Result<Vec<String>, &'static str>;

pub struct Jobs(Connection);

// A final attempt still being processed belongs exclusively to its worker.
// Every operator operation checks the same condition in the statement itself.
const FAILED: &str = "name=?1 AND attempts>=max_attempts
                     AND (lease_hash IS NULL OR available_at<=unixepoch('subsec'))";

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
        let db = database(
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
        )?;
        // Existing stores need no job or schedule rewrites. A queue with no
        // control record is running at generation zero.
        db.execute_batch(
            "CREATE TABLE IF NOT EXISTS queue_controls (
                name TEXT PRIMARY KEY, generation INTEGER NOT NULL, stopped INTEGER NOT NULL
            ) STRICT",
        )
        .map_err(|_| "storage")?;
        Ok(Self(db))
    }

    fn state(db: &Connection, name: &str) -> Result<(i64, bool), &'static str> {
        db.query_row(
            "SELECT generation, stopped FROM queue_controls WHERE name=?1",
            [name],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map(|state| state.unwrap_or((0, false)))
        .map_err(|_| "storage")
    }

    // Check under the same write lock as the claim or scheduled enqueue.
    // Even a stop followed by an immediate resume retires the old workers.
    fn begin(
        &mut self,
        name: &str,
        generation: Option<i64>,
    ) -> Result<rusqlite::Transaction<'_>, &'static str> {
        let tx = self
            .0
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        if let Some(expected) = generation
            && Self::state(&tx, name)? != (expected, false)
        {
            return Err("stopped");
        }
        Ok(tx)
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
                self.reserve(queue(name)?, bound(ttl, 1, 86_400)?, None)
            }
            [op, name] if op == "queue.generation" => {
                Ok(vec![Self::state(&self.0, queue(name)?)?.0.to_string()])
            }
            [op, name] if op == "queue.stop" || op == "queue.resume" => {
                let sql = if op == "queue.stop" {
                    "INSERT INTO queue_controls(name,generation,stopped) VALUES (?1,1,1)
                     ON CONFLICT(name) DO UPDATE SET generation=generation+1, stopped=1 WHERE stopped=0"
                } else {
                    "UPDATE queue_controls SET generation=generation+1, stopped=0 WHERE name=?1 AND stopped=1"
                };
                let changed = self.0.execute(sql, [queue(name)?]).map_err(|_| "storage")?;
                Ok(vec![changed.to_string()])
            }
            [op, millis] if op == "queue.wait" => {
                // Never hold a database lock during an idle wait.
                let millis = bound(millis, 10, 1000)?;
                std::thread::sleep(std::time::Duration::from_millis(millis as u64));
                Ok(vec![])
            }
            [op, name, ttl, generation] if op == "queue.poll" => self.reserve(
                queue(name)?,
                bound(ttl, 1, 86_400)?,
                Some(bound(generation, 0, i64::MAX)?),
            ),
            [op, name, task, data, interval, max] if op == "queue.schedule" => self.schedule(
                queue(name)?,
                queue(task)?,
                data,
                bound(interval, 1, 2_592_000)?,
                bound(max, 1, 100)?,
                None,
            ),
            [op, name, task, data, interval, max, generation] if op == "queue.tick" => self
                .schedule(
                    queue(name)?,
                    queue(task)?,
                    data,
                    bound(interval, 1, 2_592_000)?,
                    bound(max, 1, 100)?,
                    Some(bound(generation, 0, i64::MAX)?),
                ),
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
                        &format!("SELECT count(*) FROM jobs WHERE {FAILED}"),
                        [queue(name)?],
                        |row| row.get(0),
                    )
                    .map_err(|_| "storage")?;
                Ok(vec![count.to_string()])
            }
            [op, name, after, limit] if op == "queue.failedIds" => {
                let mut query = self
                    .0
                    .prepare_cached(&format!(
                        "SELECT id FROM jobs WHERE {FAILED} AND id>?2 ORDER BY id LIMIT ?3"
                    ))
                    .map_err(|_| "storage")?;
                query
                    .query_map(
                        params![
                            queue(name)?,
                            bound(after, 0, i64::MAX)?,
                            bound(limit, 1, 100)?
                        ],
                        |row| Ok(row.get::<_, i64>(0)?.to_string()),
                    )
                    .map_err(|_| "storage")?
                    .collect::<Result<_, _>>()
                    .map_err(|_| "storage")
            }
            [op, name, id] if op == "queue.inspectFailed" => self
                .0
                .query_row(
                    &format!("SELECT payload, attempts FROM jobs WHERE {FAILED} AND id=?2"),
                    params![queue(name)?, bound(id, 1, i64::MAX)?],
                    |row| Ok(vec![row.get(0)?, row.get::<_, i64>(1)?.to_string()]),
                )
                .optional()
                .map_err(|_| "storage")?
                .ok_or("missing"),
            // Age counts from the last lease deadline or retry time, both kept in available_at.
            [op, name, age] if op == "queue.pruneFailed" => {
                let count = self
                    .0
                    .execute(
                        &format!(
                            "DELETE FROM jobs WHERE {FAILED} AND available_at<=unixepoch('subsec')-?2"
                        ),
                        params![queue(name)?, bound(age, 0, 31_536_000)?],
                    )
                    .map_err(|_| "storage")?;
                Ok(vec![count.to_string()])
            }
            [op, name, id] if op == "queue.retryFailed" || op == "queue.forgetFailed" => {
                let action = if op == "queue.retryFailed" {
                    "UPDATE jobs SET attempts=0,lease_hash=NULL,available_at=unixepoch('subsec')"
                } else {
                    "DELETE FROM jobs"
                };
                let count = self
                    .0
                    .execute(
                        &format!("{action} WHERE {FAILED} AND id=?2"),
                        params![queue(name)?, bound(id, 1, i64::MAX)?],
                    )
                    .map_err(|_| "storage")?;
                Ok(vec![count.to_string()])
            }
            _ => Err("operation"),
        }
    }

    fn schedule(
        &mut self,
        name: &str,
        task: &str,
        data: &str,
        interval: i64,
        max: i64,
        generation: Option<i64>,
    ) -> Reply {
        if data.len() > 65_536 {
            return Err("input");
        }
        // The cursor survives acknowledgement and service restarts. Do not
        // reuse producer deduplication keys, which are released on ack.
        let tx = self.begin(name, generation)?;
        tx.execute_batch(
            "CREATE TABLE IF NOT EXISTS schedules (
                name TEXT NOT NULL, task TEXT NOT NULL,
                job_id INTEGER NOT NULL, next_at REAL NOT NULL,
                PRIMARY KEY (name, task)
            ) STRICT",
        )
        .map_err(|_| "storage")?;
        let id: Option<i64> = tx.query_row(
            "INSERT INTO jobs(name,payload,available_at,max_attempts)
             SELECT ?1,?3,unixepoch('subsec'),?4 WHERE NOT EXISTS (
                 SELECT 1 FROM schedules WHERE name=?1 AND task=?2
                 AND (next_at>unixepoch('subsec') OR EXISTS (SELECT 1 FROM jobs WHERE id=schedules.job_id))
             ) RETURNING id",
            params![name, task, data, max],
            |row| row.get(0),
        ).optional().map_err(|_| "storage")?;
        let Some(id) = id else { return Err("skipped") };
        tx.execute(
            "INSERT INTO schedules(name,task,job_id,next_at) VALUES (?1,?2,?3,unixepoch('subsec')+?4)
             ON CONFLICT(name,task) DO UPDATE SET job_id=excluded.job_id,next_at=excluded.next_at",
            params![name, task, id, interval],
        ).map_err(|_| "storage")?;
        tx.commit().map_err(|_| "storage")?;
        Ok(vec![id.to_string()])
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

    fn reserve(&mut self, name: &str, ttl: i64, generation: Option<i64>) -> Reply {
        let lease = token()?;
        // Selection, attempt counting and leasing are one write. The SQL clock
        // advances while waiting for other workers to release the write lock.
        let tx = self.begin(name, generation)?;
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
