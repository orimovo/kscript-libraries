//! One Redis or Valkey server for the workers of many hosts. The rows mean the
//! same as in the file of one host, see sqlite.rs, and redis.lua does the work.
//!
//! | Key | Holds |
//! | --- | --- |
//! | `meta` | The format and the last ID |
//! | `payloads`, `jobs` | By ID: the payload, and `name attempts most lease key` |
//! | `open:Q` | Jobs with attempts left, by the time they are due or their lease ends |
//! | `spent:Q` | Jobs without, by the time they failed or their lease ends |
//! | `openIds:Q`, `spentIds:Q` | The same jobs by ID, for pages |
//! | `openHeld:Q`, `spentHeld:Q` | Those with a lease, by its end. One that ended counts no more |
//! | `keys:Q` | The ID behind a key |
//! | `controls`, `schedules`, `crons` | Stops, intervals, and the cursors of cron tasks |
//!
//! A lease that ends moves nothing: the job is due again by its place in `open`.
use super::{Fence, New, Result, Store, Taken, Tick, Waiting};
use crate::redis::{Place, Row, Tables};
use std::collections::HashMap;

const SCRIPT: &str = include_str!("redis.lua");
/// Rows that one run of the script removes. Nobody else is served meanwhile.
const STEP: i64 = 1_000;
/// Jobs whose queue is remembered, to spare a question at the end of each.
const KNOWN: usize = 256;

pub(super) struct Redis {
    tables: Tables,
    /// The queue of each job that this process took. It never changes.
    taken: HashMap<i64, String>,
}

fn keys(name: &str) -> Vec<String> {
    let one = ["meta", "payloads", "jobs", "controls", "schedules", "crons"];
    let own = [
        "open",
        "spent",
        "openIds",
        "spentIds",
        "openHeld",
        "spentHeld",
        "keys",
    ];
    let own = own.map(|key| format!("{key}:{name}"));
    one.into_iter().map(str::to_owned).chain(own).collect()
}

/// A generation goes last, and only if there is one.
fn with<'a>(args: &[&'a str], last: Option<&'a str>) -> Vec<&'a str> {
    args.iter().copied().chain(last).collect()
}

impl Redis {
    pub(super) fn open(place: Place<'_>, name: Option<&str>) -> Result<Self> {
        Ok(Self {
            tables: Tables::new(place, "jobs", name, SCRIPT)?,
            taken: HashMap::new(),
        })
    }

    /// `name` is the queue, and the codes are those that its caller expects.
    fn run(&mut self, name: &str, args: &[&str], codes: &[&'static str]) -> Result<Row> {
        self.tables.begin();
        self.step(name, args, codes)
    }

    fn step(&mut self, name: &str, args: &[&str], codes: &[&'static str]) -> Result<Row> {
        let mut row = self.tables.run(&keys(name), args)?;
        match row.code(codes)? {
            Some(code) => Err(code),
            None => Ok(row),
        }
    }

    fn change(&mut self, name: &str, args: &[&str]) -> Result<bool> {
        self.run(name, args, &[])?.flag()
    }

    /// The end of a job that somebody took, named by its ID alone.
    fn finish(&mut self, id: i64, args: &[&str]) -> Result<bool> {
        self.tables.begin();
        let known = self.taken.remove(&id);
        let name = match known {
            Some(name) => name,
            None => {
                let row = self.tables.field("jobs", &id.to_string())?;
                let Some(row) = row else { return Ok(false) };
                row.split(' ').next().unwrap_or_default().to_owned()
            }
        };
        self.step(&name, args, &[])?.flag()
    }

    fn page(&mut self, op: &str, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        self.tables.begin();
        let (mut found, mut after) = (vec![], after.to_string());
        loop {
            let left = (limit - found.len() as i64).to_string();
            let mut row = self.step(name, &[op, &after, &left], &[])?;
            let more = row.flag()?;
            after = row.text()?;
            found.extend(row.numbers()?);
            if !more {
                return Ok(found);
            }
        }
    }

    fn missing<T>(result: Result<T>) -> Result<Option<T>> {
        match result {
            Err("missing") => Ok(None),
            other => other.map(Some),
        }
    }
}

impl Store for Redis {
    fn now(&mut self) -> Result<i64> {
        self.run("", &["now"], &[])?.number()
    }

    fn enqueue(&mut self, job: New<'_>, delay: i64, key: &str) -> Result<i64> {
        let (delay, most) = (delay.to_string(), job.max.to_string());
        let args = ["enqueue", job.name, job.payload, &delay, &most, key];
        self.run(job.name, &args, &["conflict"])?.number()
    }

    fn reserve(&mut self, name: &str, ttl: i64, lease: &str, fence: Fence<'_>) -> Result<Taken> {
        let ttl = ttl.to_string();
        let (owner, generation) = fence.unzip();
        let generation = generation.map(|number| number.to_string());
        let args = ["reserve", &ttl, lease, owner.unwrap_or_default()];
        let args = with(&args, generation.as_deref());
        let mut row = self.run(name, &args, &["empty", "stopped"])?;
        let job = Taken {
            id: row.number()?,
            payload: row.text()?,
            attempts: row.number()?,
            deadline_ms: row.number()?,
        };
        if self.taken.len() >= KNOWN {
            self.taken.clear();
        }
        self.taken.insert(job.id, name.to_owned());
        Ok(job)
    }

    fn ack(&mut self, id: i64, lease: &str) -> Result<bool> {
        self.finish(id, &["ack", &id.to_string(), lease])
    }

    fn retry(&mut self, id: i64, lease: &str, delay: i64) -> Result<bool> {
        self.finish(id, &["retry", &id.to_string(), lease, &delay.to_string()])
    }

    fn give_up(&mut self, id: i64, lease: &str) -> Result<bool> {
        self.finish(id, &["giveUp", &id.to_string(), lease])
    }

    fn failed(&mut self, name: &str) -> Result<i64> {
        self.run(name, &["failed"], &[])?.number()
    }

    fn failed_ids(&mut self, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        self.page("failedIds", name, after, limit)
    }

    fn inspect_failed(&mut self, name: &str, id: i64) -> Result<Option<(String, i64)>> {
        let args = ["inspectFailed", &id.to_string()];
        let row = Self::missing(self.run(name, &args, &["missing"]))?;
        row.map(|mut row| Ok((row.text()?, row.number()?)))
            .transpose()
    }

    fn prune_failed(&mut self, name: &str, age: i64) -> Result<i64> {
        self.tables.begin();
        let (age, step) = (age.to_string(), STEP.to_string());
        let mut gone = 0;
        loop {
            let args = ["pruneFailed", &age, &step];
            let count = self.step(name, &args, &[])?.number()?;
            gone += count;
            // The caller hears what is gone, and the rest goes the next time.
            if count < STEP || !self.tables.early() {
                return Ok(gone);
            }
        }
    }

    fn retry_failed(&mut self, name: &str, id: i64) -> Result<bool> {
        self.change(name, &["retryFailed", &id.to_string()])
    }

    fn forget_failed(&mut self, name: &str, id: i64) -> Result<bool> {
        self.change(name, &["forgetFailed", &id.to_string()])
    }

    fn waiting(&mut self, name: &str) -> Result<[i64; 3]> {
        let counts = self.run(name, &["waiting"], &[])?.numbers()?;
        counts.try_into().map_err(|_| "storage")
    }

    fn waiting_ids(&mut self, name: &str, after: i64, limit: i64) -> Result<Vec<i64>> {
        self.page("waitingIds", name, after, limit)
    }

    fn inspect_waiting(&mut self, name: &str, id: i64) -> Result<Option<Waiting>> {
        let args = ["inspectWaiting", &id.to_string()];
        let row = Self::missing(self.run(name, &args, &["missing"]))?;
        row.map(|mut row| {
            Ok(Waiting {
                payload: row.text()?,
                attempts: row.number()?,
                max: row.number()?,
                due_in_ms: row.number()?,
            })
        })
        .transpose()
    }

    fn fail_waiting(&mut self, name: &str, id: i64) -> Result<bool> {
        self.change(name, &["failWaiting", &id.to_string()])
    }

    fn clear(&mut self, name: &str, limit: i64) -> Result<i64> {
        self.tables.begin();
        let (mut gone, mut passed) = (0, 0);
        loop {
            let args = ["clear", &(limit - gone).to_string(), &passed.to_string()];
            let mut row = self.step(name, &args, &[])?;
            gone += row.number()?;
            passed += row.number()?;
            if !row.flag()? || gone == limit {
                return Ok(gone);
            }
        }
    }

    fn schedule(
        &mut self,
        task: &str,
        job: New<'_>,
        interval: i64,
        generation: Option<i64>,
    ) -> Result<i64> {
        let (most, interval) = (job.max.to_string(), interval.to_string());
        let generation = generation.map(|number| number.to_string());
        let args = ["schedule", job.name, task, job.payload, &most, &interval];
        let args = with(&args, generation.as_deref());
        self.run(job.name, &args, &["skipped", "stopped"])?.number()
    }

    fn interval_end(&mut self, name: &str, task: &str) -> Result<Option<i64>> {
        let args = ["intervalEnd", &format!("{name} {task}")];
        self.run(name, &args, &["missing"])?.number().map(Some)
    }

    fn generation(&mut self, name: &str) -> Result<i64> {
        self.run(name, &["generation", name], &[])?.number()
    }

    fn switch(&mut self, name: &str, stopped: bool) -> Result<bool> {
        self.change(name, &["switch", name, if stopped { "1" } else { "0" }])
    }

    fn cron_state(&mut self, name: &str, task: &str) -> Result<[i64; 3]> {
        let args = ["cronState", &format!("{name} {task}")];
        let state = self.run(name, &args, &[])?.numbers()?;
        state.try_into().map_err(|_| "storage")
    }

    fn cron_fire(
        &mut self,
        tick: Tick<'_>,
        payload: &str,
        max: i64,
        overlap: bool,
        generation: Option<i64>,
    ) -> Result<Option<i64>> {
        let field = format!("{} {}", tick.name, tick.task);
        let (cursor, at) = (tick.cursor.to_string(), tick.at.to_string());
        let (most, overlap) = (max.to_string(), if overlap { "1" } else { "0" });
        let generation = generation.map(|number| number.to_string());
        let args = [
            "cronFire", tick.name, &field, &cursor, &at, payload, &most, overlap,
        ];
        let args = with(&args, generation.as_deref());
        let codes = ["skipped", "stopped", "input"];
        let id = self.run(tick.name, &args, &codes)?.maybe()?;
        id.map(|id| id.parse().map_err(|_| "storage")).transpose()
    }

    fn cron_hold(
        &mut self,
        tick: Tick<'_>,
        seconds: i64,
        hold: &str,
        generation: Option<i64>,
    ) -> Result<()> {
        let field = format!("{} {}", tick.name, tick.task);
        let (cursor, at) = (tick.cursor.to_string(), tick.at.to_string());
        let seconds = seconds.to_string();
        let generation = generation.map(|number| number.to_string());
        let args = ["cronHold", tick.name, &field, &cursor, &at, &seconds, hold];
        let args = with(&args, generation.as_deref());
        let codes = ["skipped", "stopped", "input"];
        self.run(tick.name, &args, &codes).map(drop)
    }

    fn cron_done(&mut self, name: &str, task: &str, hold: &str, at: i64) -> Result<bool> {
        let field = format!("{name} {task}");
        self.change(name, &["cronDone", &field, hold, &at.to_string()])
    }

    #[cfg(test)]
    fn rewind(&mut self, millis: i64) {
        let rows = self.tables.raw("HGETALL", "crons", &[]);
        let crate::redis::Value::List(rows) = rows else {
            panic!("no tasks")
        };
        let text = |value: &crate::redis::Value| match value {
            crate::redis::Value::Text(text) => String::from_utf8(text.clone()).unwrap(),
            other => panic!("{other:?}"),
        };
        for pair in rows.chunks(2) {
            let (task, row) = (text(&pair[0]), text(&pair[1]));
            let (cursor, rest) = row.split_once(' ').unwrap();
            let cursor: i64 = cursor.parse().unwrap();
            let row = format!("{} {rest}", cursor - millis);
            self.tables.raw("HSET", "crons", &[&task, &row]);
        }
    }
}
