//! The persistent queue. This front checks every field, makes the leases and
//! shapes the replies. A store keeps the rows, owns the clock and does each
//! operation in one step. README.md, "What a queue store promises", is the
//! contract that jobs/tests.rs checks on every store.
mod pg;
mod redis;
mod sqlite;
#[cfg(test)]
mod tests;

use crate::identity::{bound, digest, token};

type Result<T> = std::result::Result<T, &'static str>;
type Reply = Result<Vec<String>>;

const MAX_PAYLOAD: usize = 65_536;
const MAX_KEY: usize = 256;
pub(crate) const MONTH: i64 = 2_592_000;
/// The longest a new job may wait. A retry or an interval stays within a month.
const YEAR: i64 = 366 * 86_400;
const MINUTE: i64 = 60_000;
/// Rows one `queue.clear` removes, so that no write takes long.
const CLEAR: i64 = 1_000;

struct New<'a> {
    name: &'a str,
    payload: &'a str,
    max: i64,
}

struct Taken {
    id: i64,
    payload: String,
    attempts: i64,
    deadline_ms: i64,
}

struct Waiting {
    payload: String,
    attempts: i64,
    max: i64,
    due_in_ms: i64,
}

/// One tick of a task. It counts only while the stored cursor is `cursor`.
struct Tick<'a> {
    name: &'a str,
    task: &'a str,
    cursor: i64,
    at: i64,
}

/// Refuses a claim unless this queue runs and has this generation. A worker
/// can look in a second queue, which a stop of its own one covers too.
type Fence<'a> = Option<(&'a str, i64)>;

/// Times that arrive are spans in seconds, except for cron ticks, and times
/// that leave are the store's own clock in milliseconds. `generation` refuses
/// with `stopped` in the same step as the write.
trait Store: Send {
    /// The process has to end to be rid of a connection that hangs.
    fn lost(&self) -> bool {
        false
    }
    fn now(&mut self) -> Result<i64>;
    /// `conflict` when the key holds another job.
    fn enqueue(&mut self, job: New<'_>, delay: i64, key: &str) -> Result<i64>;
    /// `empty` when no job is due.
    fn reserve(
        &mut self,
        name: &str,
        ttl: i64,
        lease: &str,
        fence: Fence<'_>,
    ) -> Result<Taken>;
    fn ack(&mut self, id: i64, lease: &str) -> Result<bool>;
    fn retry(&mut self, id: i64, lease: &str, delay: i64) -> Result<bool>;
    /// Ends a job where it is: it counts as failed, with its ID and key. Also after the lease, while
    /// nobody else has reserved the job.
    fn give_up(&mut self, id: i64, lease: &str) -> Result<bool>;

    fn failed(&mut self, name: &str) -> Result<i64>;
    fn failed_ids(&mut self, name: &str, after: i64, limit: i64) -> Result<Vec<i64>>;
    fn inspect_failed(&mut self, name: &str, id: i64) -> Result<Option<(String, i64)>>;
    fn prune_failed(&mut self, name: &str, age: i64) -> Result<i64>;
    fn retry_failed(&mut self, name: &str, id: i64) -> Result<bool>;
    fn forget_failed(&mut self, name: &str, id: i64) -> Result<bool>;

    /// Ready, delayed and running.
    fn waiting(&mut self, name: &str) -> Result<[i64; 3]>;
    fn waiting_ids(&mut self, name: &str, after: i64, limit: i64) -> Result<Vec<i64>>;
    fn inspect_waiting(&mut self, name: &str, id: i64) -> Result<Option<Waiting>>;
    fn fail_waiting(&mut self, name: &str, id: i64) -> Result<bool>;
    fn clear(&mut self, name: &str, limit: i64) -> Result<i64>;

    /// `skipped` before the interval is over or while the last job is there.
    fn schedule(
        &mut self,
        task: &str,
        job: New<'_>,
        interval: i64,
        generation: Option<i64>,
    ) -> Result<i64>;
    /// When the interval of a task is over. Nothing for one that never started.
    fn interval_end(&mut self, name: &str, task: &str) -> Result<Option<i64>>;
    fn generation(&mut self, name: &str) -> Result<i64>;
    fn switch(&mut self, name: &str, stopped: bool) -> Result<bool>;

    /// Now, the cursor, and how long a hold still lasts. The first call sets
    /// the cursor to now.
    fn cron_state(&mut self, name: &str, task: &str) -> Result<[i64; 3]>;
    /// `skipped` for another cursor or during a hold, `input` for a tick in
    /// the future. `None` when the last job has not finished: the tick is used.
    fn cron_fire(
        &mut self,
        tick: Tick<'_>,
        payload: &str,
        max: i64,
        overlap: bool,
        generation: Option<i64>,
    ) -> Result<Option<i64>>;
    fn cron_hold(
        &mut self,
        tick: Tick<'_>,
        seconds: i64,
        hold: &str,
        generation: Option<i64>,
    ) -> Result<()>;
    /// Valid for as long as nobody else took the tick.
    fn cron_done(&mut self, name: &str, task: &str, hold: &str, at: i64) -> Result<bool>;

    /// Moves every cursor back, so that a test need not wait for a minute.
    #[cfg(test)]
    fn rewind(&mut self, millis: i64);
}

pub struct Jobs(Box<dyn Store>, Held);

/// The job that the program of this provider runs now: its ID, attempt,
/// attempts and queue. Only that program is told, and nothing is stored.
type Held = Vec<String>;

/// Where the queue is kept. The scheme of `url` decides.
pub struct Place {
    pub url: String,
    pub ca: Option<String>,
    pub name: Option<String>,
    /// `privateNetwork` of the configuration, for a server without TLS.
    pub private: bool,
}

fn queue(name: &str) -> Result<&str> {
    if !slug(name, 128) {
        return Err("input");
    }
    Ok(name)
}

pub fn slug(name: &str, max: usize) -> bool {
    name.len() <= max
        && name.split('-').all(|word| {
            !word.is_empty()
                && word
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        })
}

// PostgreSQL text cannot hold NUL, so no store takes it.
fn text(value: &str, max: usize) -> Result<&str> {
    if value.len() > max || value.contains('\0') {
        return Err("input");
    }
    Ok(value)
}

fn job<'a>(name: &'a str, payload: &'a str, max: &str) -> Result<New<'a>> {
    Ok(New {
        name: queue(name)?,
        payload: text(payload, MAX_PAYLOAD)?,
        max: bound(max, 1, 100)?,
    })
}

fn tick<'a>(name: &'a str, task: &'a str, cursor: &str, at: &str) -> Result<Tick<'a>> {
    let cursor = bound(cursor, 0, i64::MAX)?;
    let at = bound(at, 1, i64::MAX)?;
    if at <= cursor || at % MINUTE != 0 {
        return Err("input");
    }
    Ok(Tick {
        name: queue(name)?,
        task: queue(task)?,
        cursor,
        at,
    })
}

// The last field of an operation that a stop can refuse.
fn generation(rest: &[String]) -> Result<Option<i64>> {
    match rest {
        [] => Ok(None),
        [generation] => bound(generation, 0, i64::MAX).map(Some),
        _ => Err("operation"),
    }
}

fn id(value: &str) -> Result<i64> {
    bound(value, 1, i64::MAX)
}

fn flag(changed: bool) -> Reply {
    one(u8::from(changed))
}

fn one(value: impl ToString) -> Reply {
    Ok(vec![value.to_string()])
}

fn all(values: impl IntoIterator<Item = i64>) -> Reply {
    Ok(values.into_iter().map(|v| v.to_string()).collect())
}

impl Jobs {
    fn of(store: Box<dyn Store>) -> Self {
        Self(store, vec![])
    }

    #[cfg(test)]
    pub fn open(path: &str) -> Result<Self> {
        Self::open_with(Place {
            url: path.to_owned(),
            ca: None,
            name: None,
            private: false,
        })
    }

    pub fn open_with(place: Place) -> Result<Self> {
        let name = place.name.as_deref();
        if place.url.starts_with("postgres://") || place.url.starts_with("postgresql://") {
            let store = pg::Postgres::open(&place.url, (place.ca.as_deref(), place.private), name)?;
            return Ok(Self::of(Box::new(store)));
        }
        if crate::redis::named(&place.url) {
            let place = crate::redis::Place {
                url: &place.url,
                ca: place.ca.as_deref(),
                private: place.private,
            };
            return Ok(Self::of(Box::new(redis::Redis::open(place, name)?)));
        }
        if place.ca.is_some() || name.is_some() || place.url.contains("://") {
            return Err("configuration");
        }
        Ok(Self::of(Box::new(sqlite::Sqlite::open(&place.url)?)))
    }

    pub fn lost(&self) -> bool {
        self.0.lost()
    }

    pub fn call(&mut self, fields: &[String]) -> Reply {
        let (op, rest) = fields.split_first().ok_or("operation")?;
        match (op.as_str(), rest) {
            ("queue.holding", []) => {
                self.1.clear();
                return Ok(vec![]);
            }
            ("queue.holding", [job, attempt, attempts, name]) => {
                id(job)?;
                bound(attempt, 1, i64::MAX)?;
                bound(attempts, 1, 100)?;
                queue(name)?;
                self.1 = rest.to_vec();
                return Ok(vec![]);
            }
            ("queue.held", []) => return Ok(self.1.clone()),
            _ => {}
        }
        let store = &mut self.0;
        match (op.strip_prefix("queue.").ok_or("operation")?, rest) {
            ("now", []) => one(store.now()?),
            ("wait", [millis]) => {
                // Never hold a lock or a transaction during an idle wait.
                let millis = bound(millis, 10, 1000)?;
                std::thread::sleep(std::time::Duration::from_millis(millis as u64));
                Ok(vec![])
            }
            ("enqueue", [name, data, delay, max, key]) => {
                let delay = bound(delay, 0, YEAR)?;
                one(store.enqueue(job(name, data, max)?, delay, text(key, MAX_KEY)?)?)
            }
            ("reserve", [name, ttl]) => self.reserve(name, ttl, None),
            ("poll", [name, ttl, rest]) => {
                self.reserve(name, ttl, Some((queue(name)?, bound(rest, 0, i64::MAX)?)))
            }
            // The generation of another queue, whose workers look in this one.
            ("poll", [name, ttl, rest, owner]) => {
                self.reserve(name, ttl, Some((queue(owner)?, bound(rest, 0, i64::MAX)?)))
            }
            ("ack", [job, lease]) => flag(store.ack(id(job)?, &digest(lease))?),
            ("giveUp", [job, lease]) => flag(store.give_up(id(job)?, &digest(lease))?),
            // A failed final attempt is terminal even if the caller asks for a delay.
            ("retry", [job, lease, delay]) => {
                flag(store.retry(id(job)?, &digest(lease), bound(delay, 0, MONTH)?)?)
            }

            ("failed", [name]) => one(store.failed(queue(name)?)?),
            ("failedIds", [name, after, limit]) => {
                let (after, limit) = (bound(after, 0, i64::MAX)?, bound(limit, 1, 100)?);
                all(store.failed_ids(queue(name)?, after, limit)?)
            }
            ("inspectFailed", [name, job]) => {
                let (payload, attempts) = store
                    .inspect_failed(queue(name)?, id(job)?)?
                    .ok_or("missing")?;
                Ok(vec![payload, attempts.to_string()])
            }
            // Age counts from the last lease deadline or retry time.
            ("pruneFailed", [name, age]) => {
                one(store.prune_failed(queue(name)?, bound(age, 0, 31_536_000)?)?)
            }
            ("retryFailed", [name, job]) => flag(store.retry_failed(queue(name)?, id(job)?)?),
            ("forgetFailed", [name, job]) => flag(store.forget_failed(queue(name)?, id(job)?)?),

            ("waiting", [name]) => all(store.waiting(queue(name)?)?),
            ("waitingIds", [name, after, limit]) => {
                let (after, limit) = (bound(after, 0, i64::MAX)?, bound(limit, 1, 100)?);
                all(store.waiting_ids(queue(name)?, after, limit)?)
            }
            ("inspectWaiting", [name, job]) => {
                let found = store
                    .inspect_waiting(queue(name)?, id(job)?)?
                    .ok_or("missing")?;
                let rest = [found.attempts, found.max, found.due_in_ms.max(0)];
                Ok(std::iter::once(found.payload)
                    .chain(rest.map(|v| v.to_string()))
                    .collect())
            }
            // `reserve` takes whatever job is first. This one changes no other job.
            ("failWaiting", [name, job]) => flag(store.fail_waiting(queue(name)?, id(job)?)?),
            ("clear", [name]) => one(store.clear(queue(name)?, CLEAR)?),

            ("schedule", [name, task, data, interval, max]) => one(store.schedule(
                queue(task)?,
                job(name, data, max)?,
                bound(interval, 1, MONTH)?,
                None,
            )?),
            ("tick", [name, task, data, interval, max, rest]) => one(store.schedule(
                queue(task)?,
                job(name, data, max)?,
                bound(interval, 1, MONTH)?,
                Some(bound(rest, 0, i64::MAX)?),
            )?),
            ("intervalEnd", [name, task]) => {
                let end = store.interval_end(queue(name)?, queue(task)?)?;
                one(end.ok_or("missing")?)
            }
            ("generation", [name]) => one(store.generation(queue(name)?)?),
            ("stop", [name]) => flag(store.switch(queue(name)?, true)?),
            ("resume", [name]) => flag(store.switch(queue(name)?, false)?),

            ("cronState", [name, task]) => all(store.cron_state(queue(name)?, queue(task)?)?),
            ("cronFire", [name, task, data, max, cursor, at, overlap, rest @ ..]) => {
                let (tick, job) = (tick(name, task, cursor, at)?, job(name, data, max)?);
                let overlap = bound(overlap, 0, 1)? == 1;
                let rest = generation(rest)?;
                one(store
                    .cron_fire(tick, job.payload, job.max, overlap, rest)?
                    .ok_or("overlap")?)
            }
            ("cronHold", [name, task, cursor, at, seconds, rest @ ..]) => {
                let tick = tick(name, task, cursor, at)?;
                let (seconds, rest) = (bound(seconds, 1, 86_400)?, generation(rest)?);
                let hold = token()?;
                store.cron_hold(tick, seconds, &digest(&hold), rest)?;
                Ok(vec![hold])
            }
            ("cronDone", [name, task, hold, at]) => {
                let tick = tick(name, task, "0", at)?;
                flag(store.cron_done(tick.name, tick.task, &digest(hold), tick.at)?)
            }
            _ => Err("operation"),
        }
    }

    fn reserve(&mut self, name: &str, ttl: &str, fence: Fence<'_>) -> Reply {
        let (name, ttl) = (queue(name)?, bound(ttl, 1, 86_400)?);
        let lease = token()?;
        let job = self.0.reserve(name, ttl, &digest(&lease), fence)?;
        Ok(vec![
            job.id.to_string(),
            job.payload,
            job.attempts.to_string(),
            lease,
            job.deadline_ms.to_string(),
        ])
    }
}
