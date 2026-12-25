//! One private file for the workers of one host. One row per outstanding job.
//! While leased, `available_at` is the deadline. The final expired attempt
//! remains visible as a failure even after a crash.
use super::{Fence, New, Result, Store, Taken, Tick, Waiting};
use crate::identity::database;
use rusqlite::{
    Connection, OptionalExtension, Params, Row, Transaction, TransactionBehavior, params,
};

pub(super) struct Sqlite(Connection);

// A final attempt still being processed belongs exclusively to its worker.
// Every operator operation checks the same condition in the statement itself.
const FAILED: &str = "name=?1 AND attempts>=max_attempts
                     AND (lease_hash IS NULL OR available_at<=unixepoch('subsec'))";
// Not leased and with attempts left: ready or delayed.
const WAITING: &str = "name=?1 AND attempts<max_attempts
                     AND (lease_hash IS NULL OR available_at<=unixepoch('subsec'))";
const NOW: &str = "CAST(unixepoch('subsec')*1000 AS INTEGER)";

/// Each step only adds, so an older program works beside a newer one. The
/// file's `user_version` is the last step it has. Step 1 was made on first
/// use before there were steps, so its tables may be there already.
const STEPS: [&str; 2] = [
    "CREATE TABLE IF NOT EXISTS queue_controls (
        name TEXT PRIMARY KEY, generation INTEGER NOT NULL, stopped INTEGER NOT NULL
    ) STRICT;
    CREATE TABLE IF NOT EXISTS schedules (
        name TEXT NOT NULL, task TEXT NOT NULL,
        job_id INTEGER NOT NULL, next_at REAL NOT NULL,
        PRIMARY KEY (name, task)
    ) STRICT;",
    "CREATE TABLE crons (
        name TEXT NOT NULL, task TEXT NOT NULL, cursor_ms INTEGER NOT NULL,
        job_id INTEGER NOT NULL DEFAULT 0, hold_hash TEXT, held_until_ms INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (name, task)
    ) STRICT;",
];

fn storage(_: rusqlite::Error) -> &'static str {
    "storage"
}

fn count(row: &Row<'_>) -> rusqlite::Result<i64> {
    row.get(0)
}

impl Sqlite {
    pub(super) fn open(path: &str) -> Result<Self> {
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
        let mut store = Self(db);
        let step = |db: &Connection| db.query_row("PRAGMA user_version", [], count);
        if step(&store.0).map_err(storage)? < STEPS.len() as i64 {
            let tx = store.write()?;
            // Another program can have done them while this one waited.
            let done = step(&tx).map_err(storage)?.max(0) as usize;
            for sql in STEPS.iter().skip(done) {
                tx.execute_batch(sql).map_err(storage)?;
            }
            if done < STEPS.len() {
                tx.pragma_update(None, "user_version", STEPS.len() as i64)
                    .map_err(storage)?;
            }
            tx.commit().map_err(storage)?;
        }
        Ok(store)
    }

    fn write(&mut self) -> Result<Transaction<'_>> {
        self.0
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(storage)
    }

    // Check under the same write lock as the claim or scheduled enqueue.
    // Even a stop followed by an immediate resume retires the old workers.
    fn begin(&mut self, name: &str, generation: Option<i64>) -> Result<Transaction<'_>> {
        let tx = self.write()?;
        if let Some(expected) = generation
            && state(&tx, name)? != (expected, false)
        {
            return Err("stopped");
        }
        Ok(tx)
    }

    fn change(&self, sql: &str, args: impl Params) -> Result<i64> {
        self.0.execute(sql, args).map(|n| n as i64).map_err(storage)
    }

    fn ids(&self, which: &str, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        self.0
            .prepare_cached(&format!(
                "SELECT id FROM jobs WHERE {which} AND id>?2 ORDER BY id LIMIT ?3"
            ))
            .and_then(|mut query| {
                query
                    .query_map(params![name, after, limit], count)?
                    .collect()
            })
            .map_err(storage)
    }
}

// A queue with no control record is running at generation zero.
fn state(db: &Connection, name: &str) -> Result<(i64, bool)> {
    db.query_row(
        "SELECT generation, stopped FROM queue_controls WHERE name=?1",
        [name],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
    .optional()
    .map(|state| state.unwrap_or((0, false)))
    .map_err(storage)
}

struct Cron {
    now: i64,
    cursor: i64,
    held_until: i64,
}

fn cron(db: &Connection, name: &str, task: &str) -> Result<Option<Cron>> {
    db.query_row(
        &format!("SELECT {NOW}, cursor_ms, held_until_ms FROM crons WHERE name=?1 AND task=?2"),
        [name, task],
        |row| {
            Ok(Cron {
                now: row.get(0)?,
                cursor: row.get(1)?,
                held_until: row.get(2)?,
            })
        },
    )
    .optional()
    .map_err(storage)
}

// Under the write lock. Whoever used the tick first has moved the cursor.
fn due(db: &Connection, tick: &Tick<'_>) -> Result<i64> {
    let found = cron(db, tick.name, tick.task)?.ok_or("skipped")?;
    if tick.at > found.now {
        return Err("input");
    }
    if found.cursor != tick.cursor || found.held_until > found.now {
        return Err("skipped");
    }
    Ok(found.now)
}

impl Store for Sqlite {
    fn now(&mut self) -> Result<i64> {
        self.0
            .query_row(&format!("SELECT {NOW}"), [], count)
            .map_err(storage)
    }

    fn enqueue(&mut self, job: New<'_>, delay: i64, key: &str) -> Result<i64> {
        // An omitted key becomes NULL so every enqueue is independent.
        // Never overwrite an existing job or silently drop a different payload.
        self.0
            .query_row(
                "INSERT INTO jobs(name,payload,available_at,max_attempts,dedup_key)
             VALUES(?1,?2,unixepoch('subsec')+?3,?4,NULLIF(?5,''))
             ON CONFLICT(name,dedup_key) DO UPDATE SET dedup_key=excluded.dedup_key
             WHERE jobs.payload=excluded.payload AND jobs.max_attempts=excluded.max_attempts
             RETURNING id",
                params![job.name, job.payload, delay, job.max, key],
                count,
            )
            .optional()
            .map_err(storage)?
            .ok_or("conflict")
    }

    fn reserve(&mut self, name: &str, ttl: i64, lease: &str, fence: Fence<'_>) -> Result<Taken> {
        // Selection, attempt counting and leasing are one write. The SQL clock
        // advances while waiting for other workers to release the write lock.
        let (queue, generation) = fence.unzip();
        let tx = self.begin(queue.unwrap_or(name), generation)?;
        let job = tx
            .prepare_cached(
                "UPDATE jobs SET attempts=attempts+1, lease_hash=?2, available_at=unixepoch('subsec')+?3
             WHERE id=(SELECT id FROM jobs
                       WHERE name=?1 AND available_at<=unixepoch('subsec') AND attempts<max_attempts
                       ORDER BY available_at,id LIMIT 1)
             RETURNING id,payload,attempts,CAST(round(available_at*1000) AS INTEGER)",
            )
            .map_err(storage)?
            .query_row(params![name, lease, ttl], |row| {
                Ok(Taken {
                    id: row.get(0)?,
                    payload: row.get(1)?,
                    attempts: row.get(2)?,
                    deadline_ms: row.get(3)?,
                })
            })
            .optional()
            .map_err(storage)?
            .ok_or("empty")?;
        tx.commit().map_err(storage)?;
        Ok(job)
    }

    fn ack(&mut self, id: i64, lease: &str) -> Result<bool> {
        let sql =
            "DELETE FROM jobs WHERE id=?1 AND lease_hash=?2 AND available_at>unixepoch('subsec')";
        Ok(self.change(sql, params![id, lease])? > 0)
    }

    fn retry(&mut self, id: i64, lease: &str, delay: i64) -> Result<bool> {
        let sql = "UPDATE jobs SET lease_hash=NULL, available_at=unixepoch('subsec')+?3
             WHERE id=?1 AND lease_hash=?2 AND available_at>unixepoch('subsec')";
        Ok(self.change(sql, params![id, lease, delay])? > 0)
    }

    fn give_up(&mut self, id: i64, lease: &str) -> Result<bool> {
        let sql = "UPDATE jobs SET attempts=max_attempts, lease_hash=NULL, available_at=unixepoch('subsec')
             WHERE id=?1 AND lease_hash=?2 AND available_at>unixepoch('subsec')";
        Ok(self.change(sql, params![id, lease])? > 0)
    }

    fn failed(&mut self, name: &str) -> Result<i64> {
        let sql = format!("SELECT count(*) FROM jobs WHERE {FAILED}");
        self.0.query_row(&sql, [name], count).map_err(storage)
    }

    fn failed_ids(&mut self, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        self.ids(FAILED, name, after, limit)
    }

    fn inspect_failed(&mut self, name: &str, id: i64) -> Result<Option<(String, i64)>> {
        let sql = format!("SELECT payload, attempts FROM jobs WHERE {FAILED} AND id=?2");
        self.0
            .query_row(&sql, params![name, id], |row| {
                Ok((row.get(0)?, row.get(1)?))
            })
            .optional()
            .map_err(storage)
    }

    fn prune_failed(&mut self, name: &str, age: i64) -> Result<i64> {
        let sql =
            format!("DELETE FROM jobs WHERE {FAILED} AND available_at<=unixepoch('subsec')-?2");
        self.change(&sql, params![name, age])
    }

    fn retry_failed(&mut self, name: &str, id: i64) -> Result<bool> {
        let sql = format!(
            "UPDATE jobs SET attempts=0,lease_hash=NULL,available_at=unixepoch('subsec')
             WHERE {FAILED} AND id=?2"
        );
        Ok(self.change(&sql, params![name, id])? > 0)
    }

    fn forget_failed(&mut self, name: &str, id: i64) -> Result<bool> {
        let sql = format!("DELETE FROM jobs WHERE {FAILED} AND id=?2");
        Ok(self.change(&sql, params![name, id])? > 0)
    }

    fn waiting(&mut self, name: &str) -> Result<[i64; 3]> {
        self.0
            .query_row(
                "SELECT count(*) FILTER (WHERE attempts<max_attempts AND available_at<=now),
                    count(*) FILTER (WHERE attempts<max_attempts AND available_at>now AND lease_hash IS NULL),
                    count(*) FILTER (WHERE available_at>now AND lease_hash IS NOT NULL)
             FROM jobs, (SELECT unixepoch('subsec') AS now) WHERE name=?1",
                [name],
                |row| Ok([row.get(0)?, row.get(1)?, row.get(2)?]),
            )
            .map_err(storage)
    }

    fn waiting_ids(&mut self, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        self.ids(WAITING, name, after, limit)
    }

    fn inspect_waiting(&mut self, name: &str, id: i64) -> Result<Option<Waiting>> {
        let sql = format!(
            "SELECT payload, attempts, max_attempts,
                CAST(round((available_at-unixepoch('subsec'))*1000) AS INTEGER)
             FROM jobs WHERE {WAITING} AND id=?2"
        );
        self.0
            .query_row(&sql, params![name, id], |row| {
                Ok(Waiting {
                    payload: row.get(0)?,
                    attempts: row.get(1)?,
                    max: row.get(2)?,
                    due_in_ms: row.get(3)?,
                })
            })
            .optional()
            .map_err(storage)
    }

    fn fail_waiting(&mut self, name: &str, id: i64) -> Result<bool> {
        let sql = format!(
            "UPDATE jobs SET attempts=max_attempts,lease_hash=NULL,available_at=unixepoch('subsec')
             WHERE {WAITING} AND id=?2"
        );
        Ok(self.change(&sql, params![name, id])? > 0)
    }

    fn clear(&mut self, name: &str, limit: i64) -> Result<i64> {
        let sql =
            format!("DELETE FROM jobs WHERE id IN (SELECT id FROM jobs WHERE {WAITING} LIMIT ?2)");
        self.change(&sql, params![name, limit])
    }

    fn schedule(
        &mut self,
        task: &str,
        job: New<'_>,
        interval: i64,
        generation: Option<i64>,
    ) -> Result<i64> {
        // The cursor survives acknowledgement and service restarts. Do not
        // reuse producer deduplication keys, which are released on ack.
        let tx = self.begin(job.name, generation)?;
        let id: i64 = tx.query_row(
            "INSERT INTO jobs(name,payload,available_at,max_attempts)
             SELECT ?1,?3,unixepoch('subsec'),?4 WHERE NOT EXISTS (
                 SELECT 1 FROM schedules WHERE name=?1 AND task=?2
                 AND (next_at>unixepoch('subsec') OR EXISTS (SELECT 1 FROM jobs WHERE id=schedules.job_id))
             ) RETURNING id",
            params![job.name, task, job.payload, job.max],
            count,
        ).optional().map_err(storage)?.ok_or("skipped")?;
        tx.execute(
            "INSERT INTO schedules(name,task,job_id,next_at) VALUES (?1,?2,?3,unixepoch('subsec')+?4)
             ON CONFLICT(name,task) DO UPDATE SET job_id=excluded.job_id,next_at=excluded.next_at",
            params![job.name, task, id, interval],
        ).map_err(storage)?;
        tx.commit().map_err(storage)?;
        Ok(id)
    }

    fn interval_end(&mut self, name: &str, task: &str) -> Result<Option<i64>> {
        self.0
            .query_row(
                "SELECT CAST(next_at*1000 AS INTEGER) FROM schedules WHERE name=?1 AND task=?2",
                [name, task],
                |row| row.get(0),
            )
            .optional()
            .map_err(storage)
    }

    fn generation(&mut self, name: &str) -> Result<i64> {
        Ok(state(&self.0, name)?.0)
    }

    fn switch(&mut self, name: &str, stopped: bool) -> Result<bool> {
        let sql = if stopped {
            "INSERT INTO queue_controls(name,generation,stopped) VALUES (?1,1,1)
             ON CONFLICT(name) DO UPDATE SET generation=generation+1, stopped=1 WHERE stopped=0"
        } else {
            "UPDATE queue_controls SET generation=generation+1, stopped=0 WHERE name=?1 AND stopped=1"
        };
        Ok(self.change(sql, [name])? > 0)
    }

    fn cron_state(&mut self, name: &str, task: &str) -> Result<[i64; 3]> {
        let mut found = cron(&self.0, name, task)?;
        if found.is_none() {
            let sql = format!(
                "INSERT INTO crons(name,task,cursor_ms) VALUES (?1,?2,{NOW}) ON CONFLICT DO NOTHING"
            );
            self.change(&sql, [name, task])?;
            found = cron(&self.0, name, task)?;
        }
        let found = found.ok_or("storage")?;
        let held = (found.held_until - found.now).max(0);
        Ok([found.now, found.cursor, held])
    }

    fn cron_fire(
        &mut self,
        tick: Tick<'_>,
        payload: &str,
        max: i64,
        overlap: bool,
        generation: Option<i64>,
    ) -> Result<Option<i64>> {
        let tx = self.begin(tick.name, generation)?;
        due(&tx, &tick)?;
        // A job that failed for good does not stand in the way of the next.
        let id = tx
            .query_row(
                "INSERT INTO jobs(name,payload,available_at,max_attempts)
             SELECT ?1,?3,unixepoch('subsec'),?4 WHERE ?5 OR NOT EXISTS (
                 SELECT 1 FROM jobs WHERE id=(SELECT job_id FROM crons WHERE name=?1 AND task=?2)
                 AND (attempts<max_attempts OR (lease_hash IS NOT NULL AND available_at>unixepoch('subsec')))
             ) RETURNING id",
                params![tick.name, tick.task, payload, max, overlap],
                count,
            )
            .optional()
            .map_err(storage)?;
        tx.execute(
            "UPDATE crons SET cursor_ms=?3, job_id=coalesce(?4,job_id) WHERE name=?1 AND task=?2",
            params![tick.name, tick.task, tick.at, id],
        )
        .map_err(storage)?;
        tx.commit().map_err(storage)?;
        Ok(id)
    }

    fn cron_hold(
        &mut self,
        tick: Tick<'_>,
        seconds: i64,
        hold: &str,
        generation: Option<i64>,
    ) -> Result<()> {
        let tx = self.begin(tick.name, generation)?;
        let now = due(&tx, &tick)?;
        tx.execute(
            "UPDATE crons SET hold_hash=?3, held_until_ms=?4 WHERE name=?1 AND task=?2",
            params![tick.name, tick.task, hold, now + seconds * 1000],
        )
        .map_err(storage)?;
        tx.commit().map_err(storage)
    }

    fn cron_done(&mut self, name: &str, task: &str, hold: &str, at: i64) -> Result<bool> {
        let sql = format!(
            "UPDATE crons SET cursor_ms=?4, hold_hash=NULL, held_until_ms=0
             WHERE name=?1 AND task=?2 AND hold_hash=?3 AND cursor_ms<?4 AND ?4<={NOW}"
        );
        Ok(self.change(&sql, params![name, task, hold, at])? > 0)
    }

    #[cfg(test)]
    fn rewind(&mut self, millis: i64) {
        let sql = "UPDATE crons SET cursor_ms=cursor_ms-?1";
        self.change(sql, [millis]).unwrap();
    }
}
