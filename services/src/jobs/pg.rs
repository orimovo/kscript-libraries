//! One PostgreSQL database for the workers of many hosts. The rows mean the
//! same as in the file of one host, see sqlite.rs.
use super::{Fence, New, Result, Store, Taken, Tick, Waiting};
use crate::tables::{Args, Fault, Step, Tables, schema};
use postgres::Row;

pub(super) struct Postgres(Tables);

const STEPS: [&str; 1] = ["
    CREATE TABLE jobs (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        name text NOT NULL,
        dedup_key text,
        payload text NOT NULL,
        available_at timestamptz NOT NULL,
        attempts integer NOT NULL DEFAULT 0,
        max_attempts integer NOT NULL,
        lease_hash text,
        UNIQUE (name, dedup_key)
    );
    CREATE INDEX ready_jobs ON jobs (name, available_at, id) WHERE attempts < max_attempts;
    CREATE INDEX spent_jobs ON jobs (name, id) WHERE attempts >= max_attempts;
    CREATE TABLE queue_controls (
        name text PRIMARY KEY, generation bigint NOT NULL, stopped boolean NOT NULL
    );
    CREATE TABLE schedules (
        name text NOT NULL, task text NOT NULL,
        job_id bigint NOT NULL, next_at timestamptz NOT NULL,
        PRIMARY KEY (name, task)
    );
    CREATE TABLE crons (
        name text NOT NULL, task text NOT NULL, cursor_ms bigint NOT NULL,
        job_id bigint NOT NULL DEFAULT 0, hold_hash text, held_until_ms bigint NOT NULL DEFAULT 0,
        PRIMARY KEY (name, task)
    );"];

// Two conditions that every operation checks in the statement itself. A final
// attempt still being processed belongs exclusively to its worker.
macro_rules! failed {
    () => {
        "name=$1 AND attempts>=max_attempts
         AND (lease_hash IS NULL OR available_at<=clock_timestamp())"
    };
}
// The time the statement started, unlike the clock, can use an index.
macro_rules! waiting {
    () => {
        "name=$1 AND attempts<max_attempts
         AND (lease_hash IS NULL OR available_at<=statement_timestamp())"
    };
}
macro_rules! now {
    () => {
        "floor(extract(epoch FROM clock_timestamp())*1000)::bigint"
    };
}

impl Postgres {
    pub(super) fn open(
        url: &str,
        ca: (Option<&str>, bool),
        name: Option<&str>,
    ) -> Result<Self> {
        Tables::open(url, ca, &schema("jobs", name)?, &STEPS).map(Self)
    }

    fn change(&mut self, sql: &'static str, args: Args<'_>) -> Result<i64> {
        self.0.single(|step| step.change(sql, args))
    }

    fn ids(&mut self, sql: &'static str, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        self.0.single(|step| {
            let rows = step.rows(sql, &[&name, &after, &limit])?;
            Ok(rows.iter().map(|row| row.get(0)).collect())
        })
    }
}

/// Holds the queue's control row until the end of the transaction, so that a
/// stop waits for the write that follows, and every later write sees the stop.
fn running(
    step: &mut Step<'_>,
    name: &str,
    generation: Option<i64>,
) -> std::result::Result<(), Fault> {
    let Some(expected) = generation else {
        return Ok(());
    };
    const READ: &str = "SELECT generation, stopped FROM queue_controls WHERE name=$1 FOR SHARE";
    let mut row = step.row(READ, &[&name])?;
    if row.is_none() {
        step.change(
            "INSERT INTO queue_controls VALUES ($1,0,false) ON CONFLICT DO NOTHING",
            &[&name],
        )?;
        row = step.row(READ, &[&name])?;
    }
    let row = row.ok_or("storage")?;
    if (row.get(0), row.get(1)) != (expected, false) {
        return Err("stopped".into());
    }
    Ok(())
}

/// Locks the task. Whoever used the tick first has moved the cursor.
fn due(step: &mut Step<'_>, tick: &Tick<'_>) -> std::result::Result<i64, Fault> {
    let row = step
        .row(
            concat!(
                "SELECT cursor_ms, held_until_ms, job_id, ",
                now!(),
                " FROM crons WHERE name=$1 AND task=$2 FOR UPDATE"
            ),
            &[&tick.name, &tick.task],
        )?
        .ok_or("skipped")?;
    let (cursor, held, job, now): (i64, i64, i64, i64) =
        (row.get(0), row.get(1), row.get(2), row.get(3));
    if tick.at > now {
        return Err("input".into());
    }
    if cursor != tick.cursor || held > now {
        return Err("skipped".into());
    }
    Ok(job)
}

fn add(step: &mut Step<'_>, job: &New<'_>) -> std::result::Result<i64, Fault> {
    let row = step.row(
        "INSERT INTO jobs(name,payload,available_at,max_attempts)
         VALUES ($1,$2,clock_timestamp(),$3::bigint::integer) RETURNING id",
        &[&job.name, &job.payload, &job.max],
    )?;
    Ok(row.ok_or("storage")?.get(0))
}

fn cron(row: &Row) -> [i64; 3] {
    let (now, cursor, held): (i64, i64, i64) = (row.get(0), row.get(1), row.get(2));
    [now, cursor, (held - now).max(0)]
}

impl Store for Postgres {
    fn lost(&self) -> bool {
        self.0.lost()
    }

    fn now(&mut self) -> Result<i64> {
        self.0.single(|step| {
            let row = step.row(concat!("SELECT ", now!()), &[])?;
            Ok(row.ok_or("storage")?.get(0))
        })
    }

    fn enqueue(&mut self, job: New<'_>, delay: i64, key: &str) -> Result<i64> {
        // An omitted key becomes NULL so every enqueue is independent.
        // Never overwrite an existing job or silently drop a different payload.
        self.0.single(|step| {
            let row = step.row(
                "INSERT INTO jobs(name,payload,available_at,max_attempts,dedup_key)
                 VALUES ($1,$2,clock_timestamp()+$3::bigint*interval '1 second',$4::bigint::integer,NULLIF($5,''))
                 ON CONFLICT (name,dedup_key) DO UPDATE SET dedup_key=excluded.dedup_key
                 WHERE jobs.payload=excluded.payload AND jobs.max_attempts=excluded.max_attempts
                 RETURNING id",
                &[&job.name, &job.payload, &delay, &job.max, &key],
            )?;
            Ok(row.ok_or("conflict")?.get(0))
        })
    }

    fn reserve(&mut self, name: &str, ttl: i64, lease: &str, fence: Fence<'_>) -> Result<Taken> {
        self.0.attempt(fence.is_none(), |step| {
            if let Some((queue, generation)) = fence {
                running(step, queue, Some(generation))?;
            }
            // Two workers never wait for one row: the second takes the next.
            let row = step
                .row(
                    "UPDATE jobs SET attempts=attempts+1, lease_hash=$2,
                         available_at=clock_timestamp()+$3::bigint*interval '1 second'
                     WHERE id=(SELECT id FROM jobs
                               WHERE name=$1 AND attempts<max_attempts AND available_at<=statement_timestamp()
                               ORDER BY available_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
                     RETURNING id,payload,attempts::bigint,round(extract(epoch FROM available_at)*1000)::bigint",
                    &[&name, &lease, &ttl],
                )?
                .ok_or("empty")?;
            Ok(Taken {
                id: row.get(0),
                payload: row.get(1),
                attempts: row.get(2),
                deadline_ms: row.get(3),
            })
        })
    }

    fn ack(&mut self, id: i64, lease: &str) -> Result<bool> {
        let sql =
            "DELETE FROM jobs WHERE id=$1 AND lease_hash=$2 AND available_at>clock_timestamp()";
        Ok(self.change(sql, &[&id, &lease])? > 0)
    }

    fn retry(&mut self, id: i64, lease: &str, delay: i64) -> Result<bool> {
        let sql = "UPDATE jobs SET lease_hash=NULL, available_at=clock_timestamp()+$3::bigint*interval '1 second'
             WHERE id=$1 AND lease_hash=$2 AND available_at>clock_timestamp()";
        Ok(self.change(sql, &[&id, &lease, &delay])? > 0)
    }

    fn give_up(&mut self, id: i64, lease: &str) -> Result<bool> {
        let sql = "UPDATE jobs SET attempts=max_attempts, lease_hash=NULL, available_at=clock_timestamp()
             WHERE id=$1 AND lease_hash=$2 AND available_at>clock_timestamp()";
        Ok(self.change(sql, &[&id, &lease])? > 0)
    }

    fn failed(&mut self, name: &str) -> Result<i64> {
        self.0.single(|step| {
            let sql = concat!("SELECT count(*) FROM jobs WHERE ", failed!());
            Ok(step.row(sql, &[&name])?.ok_or("storage")?.get(0))
        })
    }

    fn failed_ids(&mut self, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        let sql = concat!(
            "SELECT id FROM jobs WHERE ",
            failed!(),
            " AND id>$2 ORDER BY id LIMIT $3"
        );
        self.ids(sql, name, after, limit)
    }

    fn inspect_failed(&mut self, name: &str, id: i64) -> Result<Option<(String, i64)>> {
        self.0.single(|step| {
            let sql = concat!(
                "SELECT payload, attempts::bigint FROM jobs WHERE ",
                failed!(),
                " AND id=$2"
            );
            let row = step.row(sql, &[&name, &id])?;
            Ok(row.map(|row| (row.get(0), row.get(1))))
        })
    }

    fn prune_failed(&mut self, name: &str, age: i64) -> Result<i64> {
        let sql = concat!(
            "DELETE FROM jobs WHERE ",
            failed!(),
            " AND available_at<=clock_timestamp()-$2::bigint*interval '1 second'"
        );
        self.change(sql, &[&name, &age])
    }

    fn retry_failed(&mut self, name: &str, id: i64) -> Result<bool> {
        let sql = concat!(
            "UPDATE jobs SET attempts=0, lease_hash=NULL, available_at=clock_timestamp()
             WHERE ",
            failed!(),
            " AND id=$2"
        );
        Ok(self.change(sql, &[&name, &id])? > 0)
    }

    fn forget_failed(&mut self, name: &str, id: i64) -> Result<bool> {
        let sql = concat!("DELETE FROM jobs WHERE ", failed!(), " AND id=$2");
        Ok(self.change(sql, &[&name, &id])? > 0)
    }

    fn waiting(&mut self, name: &str) -> Result<[i64; 3]> {
        self.0.single(|step| {
            let row = step
                .row(
                    "SELECT count(*) FILTER (WHERE attempts<max_attempts AND available_at<=statement_timestamp()),
                        count(*) FILTER (WHERE attempts<max_attempts AND available_at>statement_timestamp() AND lease_hash IS NULL),
                        count(*) FILTER (WHERE available_at>statement_timestamp() AND lease_hash IS NOT NULL)
                     FROM jobs WHERE name=$1",
                    &[&name],
                )?
                .ok_or("storage")?;
            Ok([row.get(0), row.get(1), row.get(2)])
        })
    }

    fn waiting_ids(&mut self, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        let sql = concat!(
            "SELECT id FROM jobs WHERE ",
            waiting!(),
            " AND id>$2 ORDER BY id LIMIT $3"
        );
        self.ids(sql, name, after, limit)
    }

    fn inspect_waiting(&mut self, name: &str, id: i64) -> Result<Option<Waiting>> {
        self.0.single(|step| {
            let sql = concat!(
                "SELECT payload, attempts::bigint, max_attempts::bigint,
                     round(extract(epoch FROM available_at-statement_timestamp())*1000)::bigint
                 FROM jobs WHERE ",
                waiting!(),
                " AND id=$2"
            );
            let row = step.row(sql, &[&name, &id])?;
            Ok(row.map(|row| Waiting {
                payload: row.get(0),
                attempts: row.get(1),
                max: row.get(2),
                due_in_ms: row.get(3),
            }))
        })
    }

    fn fail_waiting(&mut self, name: &str, id: i64) -> Result<bool> {
        let sql = concat!(
            "UPDATE jobs SET attempts=max_attempts, lease_hash=NULL, available_at=clock_timestamp()
             WHERE ",
            waiting!(),
            " AND id=$2"
        );
        Ok(self.change(sql, &[&name, &id])? > 0)
    }

    fn clear(&mut self, name: &str, limit: i64) -> Result<i64> {
        // A worker that takes one of them right now keeps it.
        let sql = concat!(
            "DELETE FROM jobs WHERE id = ANY(ARRAY(
                 SELECT id FROM jobs WHERE ",
            waiting!(),
            " LIMIT $2 FOR UPDATE SKIP LOCKED))"
        );
        self.change(sql, &[&name, &limit])
    }

    fn schedule(
        &mut self,
        task: &str,
        job: New<'_>,
        interval: i64,
        generation: Option<i64>,
    ) -> Result<i64> {
        self.0.run(|step| {
            running(step, job.name, generation)?;
            // The row is there to be locked, also at the first tick.
            step.change(
                "INSERT INTO schedules VALUES ($1,$2,0,'-infinity') ON CONFLICT DO NOTHING",
                &[&job.name, &task],
            )?;
            step.row(
                "SELECT job_id FROM schedules WHERE name=$1 AND task=$2 FOR UPDATE",
                &[&job.name, &task],
            )?;
            let due = step.row(
                "SELECT 1 FROM schedules s WHERE name=$1 AND task=$2 AND next_at<=clock_timestamp()
                 AND NOT EXISTS (SELECT 1 FROM jobs WHERE id=s.job_id)",
                &[&job.name, &task],
            )?;
            due.ok_or("skipped")?;
            let id = add(step, &job)?;
            step.change(
                "UPDATE schedules SET job_id=$3, next_at=clock_timestamp()+$4::bigint*interval '1 second'
                 WHERE name=$1 AND task=$2",
                &[&job.name, &task, &id, &interval],
            )?;
            Ok(id)
        })
    }

    fn interval_end(&mut self, name: &str, task: &str) -> Result<Option<i64>> {
        self.0.single(|step| {
            // The row of a first tick that is under way has no time yet.
            let sql = "SELECT (extract(epoch FROM next_at)*1000)::bigint FROM schedules
                 WHERE name=$1 AND task=$2 AND isfinite(next_at)";
            Ok(step.row(sql, &[&name, &task])?.map(|row| row.get(0)))
        })
    }

    fn generation(&mut self, name: &str) -> Result<i64> {
        self.0.single(|step| {
            let sql = "SELECT generation FROM queue_controls WHERE name=$1";
            Ok(step.row(sql, &[&name])?.map_or(0, |row| row.get(0)))
        })
    }

    fn switch(&mut self, name: &str, stopped: bool) -> Result<bool> {
        let sql = if stopped {
            "INSERT INTO queue_controls AS q VALUES ($1,1,true)
             ON CONFLICT (name) DO UPDATE SET generation=q.generation+1, stopped=true WHERE NOT q.stopped"
        } else {
            "UPDATE queue_controls SET generation=generation+1, stopped=false WHERE name=$1 AND stopped"
        };
        Ok(self.change(sql, &[&name])? > 0)
    }

    fn cron_state(&mut self, name: &str, task: &str) -> Result<[i64; 3]> {
        self.0.run(|step| {
            const READ: &str = concat!(
                "SELECT ",
                now!(),
                ", cursor_ms, held_until_ms FROM crons WHERE name=$1 AND task=$2"
            );
            if let Some(row) = step.row(READ, &[&name, &task])? {
                return Ok(cron(&row));
            }
            step.change(
                concat!(
                    "INSERT INTO crons(name,task,cursor_ms) VALUES ($1,$2,",
                    now!(),
                    ") ON CONFLICT DO NOTHING"
                ),
                &[&name, &task],
            )?;
            Ok(cron(&step.row(READ, &[&name, &task])?.ok_or("storage")?))
        })
    }

    fn cron_fire(
        &mut self,
        tick: Tick<'_>,
        payload: &str,
        max: i64,
        overlap: bool,
        generation: Option<i64>,
    ) -> Result<Option<i64>> {
        self.0.run(|step| {
            running(step, tick.name, generation)?;
            let last = due(step, &tick)?;
            // A job that failed for good does not stand in the way of the next.
            let busy = !overlap
                && step
                    .row(
                        "SELECT 1 FROM jobs WHERE id=$1 AND (attempts<max_attempts
                         OR (lease_hash IS NOT NULL AND available_at>clock_timestamp()))",
                        &[&last],
                    )?
                    .is_some();
            let new = New {
                name: tick.name,
                payload,
                max,
            };
            let id = if busy { None } else { Some(add(step, &new)?) };
            step.change(
                "UPDATE crons SET cursor_ms=$3, job_id=coalesce($4,job_id) WHERE name=$1 AND task=$2",
                &[&tick.name, &tick.task, &tick.at, &id],
            )?;
            Ok(id)
        })
    }

    fn cron_hold(
        &mut self,
        tick: Tick<'_>,
        seconds: i64,
        hold: &str,
        generation: Option<i64>,
    ) -> Result<()> {
        self.0.run(|step| {
            running(step, tick.name, generation)?;
            due(step, &tick)?;
            step.change(
                concat!(
                    "UPDATE crons SET hold_hash=$3, held_until_ms=$4::bigint*1000+",
                    now!(),
                    " WHERE name=$1 AND task=$2"
                ),
                &[&tick.name, &tick.task, &hold, &seconds],
            )?;
            Ok(())
        })
    }

    fn cron_done(&mut self, name: &str, task: &str, hold: &str, at: i64) -> Result<bool> {
        let sql = concat!(
            "UPDATE crons SET cursor_ms=$4, hold_hash=NULL, held_until_ms=0
             WHERE name=$1 AND task=$2 AND hold_hash=$3 AND cursor_ms<$4 AND $4<=",
            now!()
        );
        Ok(self.change(sql, &[&name, &task, &hold, &at])? > 0)
    }

    #[cfg(test)]
    fn rewind(&mut self, millis: i64) {
        let sql = "UPDATE crons SET cursor_ms=cursor_ms-$1";
        self.change(sql, &[&millis]).unwrap();
    }
}
