//! A read the host may stop. The host has one read outstanding on this pipe,
//! so stopping it can reach no other request, worker or process.
//!
//! Every frame gets exactly one reply, in order, whatever it says. A script
//! can send these frames too, so none of them can put the pipe out of step.
use super::{Answer, READ, Reply};
use std::{
    sync::{
        Arc, Mutex, MutexGuard, PoisonError,
        atomic::{AtomicBool, Ordering::SeqCst},
    },
    time::{Duration, Instant},
};

/// Before the mark of a read: an id chosen by the host, then the milliseconds
/// left to it. Also what `features` lists, so that a host can tell.
const WITHIN: &str = "within";
pub const CANCELLED: &str = "cancelled";
/// No read runs longer, whatever the frame asks for.
const LONGEST: u64 = 5000;
/// Before the address of an answer that the host takes in parts: an id and the
/// milliseconds left, as above. It asks for each part with `next` and the id.
/// A reply that ends with bytes has more behind it, one without is the last.
const STREAM: &str = "stream";
/// No answer in parts takes longer.
const LONGEST_STREAM: u64 = 15 * 60 * 1000;

type Action = Box<dyn FnOnce() + Send>;

enum State {
    Running(Option<Action>),
    Cancelled,
    Done,
}

pub struct Flight {
    id: u64,
    deadline: Instant,
    /// The same as the state, for code that polls.
    cancelled: AtomicBool,
    state: Mutex<State>,
}

impl Flight {
    pub fn id(&self) -> u64 {
        self.id
    }

    pub fn new(id: u64, left: Duration) -> Arc<Self> {
        Arc::new(Self {
            id,
            deadline: Instant::now() + left,
            cancelled: AtomicBool::new(false),
            state: Mutex::new(State::Running(None)),
        })
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn left(&self) -> Duration {
        self.deadline.saturating_duration_since(Instant::now())
    }

    /// Fails once there is no reason to go on.
    pub fn check(&self) -> Result<(), &'static str> {
        if self.cancelled.load(SeqCst) {
            Err(CANCELLED)
        } else if self.left().is_zero() {
            Err("timeout")
        } else {
            Ok(())
        }
    }

    /// Runs `work`, with `stop` called at most once if a cancel arrives
    /// meanwhile, from another thread. Also says whether it was called.
    pub fn during<T>(
        &self,
        stop: impl FnOnce() + Send + 'static,
        work: impl FnOnce() -> T,
    ) -> Result<(T, bool), &'static str> {
        match &mut *self.state() {
            State::Running(action) => *action = Some(Box::new(stop)),
            _ => return Err(CANCELLED),
        }
        let result = work();
        let stopped = match &mut *self.state() {
            State::Running(action) => {
                *action = None;
                false
            }
            _ => true,
        };
        Ok((result, stopped))
    }

    /// False when the read is over or was already cancelled.
    pub fn cancel(&self) -> bool {
        let mut state = self.state();
        let State::Running(action) = &mut *state else {
            return false;
        };
        let action = action.take();
        *state = State::Cancelled;
        self.cancelled.store(true, SeqCst);
        drop(state);
        if let Some(stop) = action {
            stop();
        }
        true
    }

    /// The reply of a finished read. A cancel accepted before this point
    /// always shows in it, and one after it is refused.
    pub fn finish(&self, reply: Answer) -> Answer {
        let mut state = self.state();
        if matches!(*state, State::Cancelled) {
            return Err(CANCELLED);
        }
        *state = State::Done;
        reply
    }
}

pub enum Job {
    Answer(Reply),
    Call(Vec<String>, Option<Vec<u8>>),
    Read(Vec<String>, Arc<Flight>),
    Open(Vec<String>, Arc<Flight>),
    Next(u64),
    /// A cancel, once whatever it stopped has answered.
    Stop(Reply),
}

impl Job {
    pub fn run(self, services: &mut super::Services) -> Answer {
        match self {
            Self::Answer(reply) => reply.map(|values| (values, None)),
            Self::Call(fields, data) => services.answer(&fields, data, None),
            Self::Read(fields, flight) => {
                let reply = services.answer(&fields, None, Some(&flight));
                flight.finish(reply)
            }
            Self::Open(fields, flight) => {
                if let Some(Err(code)) = fields.first().map(|op| services.outside(op)) {
                    return flight.finish(Err(code));
                }
                if fields.first().is_some_and(|op| op == "bucket.download") {
                    let buckets = services.buckets.as_mut().ok_or("denied")?;
                    return buckets.open_parts(&fields, flight);
                }
                let client = services.client.as_mut().ok_or("denied")?;
                client.open_parts(&fields, flight)
            }
            Self::Next(id) => match &mut services.buckets {
                Some(buckets) if buckets.streaming(id) => buckets.next_part(id),
                _ => services.client.as_mut().ok_or("denied")?.next_part(id),
            },
            Self::Stop(reply) => {
                if let Some(buckets) = &mut services.buckets {
                    buckets.stop_parts();
                }
                if let Some(client) = &mut services.client {
                    client.stop_parts();
                }
                reply.map(|values| (values, None))
            }
        }
    }
}

fn number(text: &str) -> Result<u64, &'static str> {
    text.parse()
        .ok()
        .filter(|n: &u64| n.to_string() == text)
        .ok_or("input")
}

/// An id and the time left to it, before what is asked for.
fn timed(fields: &[String], longest: u64) -> Result<(Arc<Flight>, &[String]), &'static str> {
    let [id, left, rest @ ..] = fields else {
        return Err("input");
    };
    let (id, left) = (number(id)?, number(left)?);
    if left == 0 {
        return Err("input");
    }
    let left = Duration::from_millis(left.min(longest));
    Ok((Flight::new(id, left), rest))
}

/// Turns frames into jobs, in order, on the thread that reads the pipe. That
/// is why a cancel is seen while its read still runs, and never before it.
#[derive(Default)]
pub struct Intake(Option<Arc<Flight>>, Vec<String>);

impl Intake {
    /// `notices` are what a host says in the start log of its site: a setting
    /// that whoever runs it should see.
    pub fn saying(notices: Vec<String>) -> Self {
        Self(None, notices)
    }

    pub fn accept(&mut self, mut fields: Vec<String>, data: Option<Vec<u8>>) -> Job {
        if data.is_some() {
            return Job::Call(fields, data);
        }
        match fields.first().map(String::as_str) {
            Some("features") => Job::Answer(match fields.len() {
                1 => Ok([WITHIN, "bytes", STREAM]
                    .map(String::from)
                    .into_iter()
                    .chain(self.1.iter().map(|notice| format!("say:{notice}")))
                    .collect()),
                _ => Err("input"),
            }),
            Some("cancel") => Job::Stop(self.cancel(&fields[1..])),
            Some("next") => match &fields[1..] {
                [id] => number(id).map_or_else(|code| Job::Answer(Err(code)), Job::Next),
                _ => Job::Answer(Err("input")),
            },
            Some(STREAM) => match timed(&fields[1..], LONGEST_STREAM) {
                Ok((flight, _)) => {
                    self.0 = Some(Arc::clone(&flight));
                    Job::Open(fields.split_off(3), flight)
                }
                Err(code) => Job::Answer(Err(code)),
            },
            Some(WITHIN) => match Self::within(&fields[1..]) {
                Ok(flight) => {
                    self.0 = Some(Arc::clone(&flight));
                    Job::Read(fields.split_off(3), flight)
                }
                Err(code) => Job::Answer(Err(code)),
            },
            _ => Job::Call(fields, None),
        }
    }

    fn within(fields: &[String]) -> Result<Arc<Flight>, &'static str> {
        let (flight, rest) = timed(fields, LONGEST)?;
        // Only a read may be stopped halfway.
        if rest.first().is_none_or(|mark| mark != READ) {
            return Err("read_only");
        }
        Ok(flight)
    }

    fn cancel(&self, fields: &[String]) -> Reply {
        let [id] = fields else {
            return Err("input");
        };
        let id = number(id)?;
        match &self.0 {
            Some(flight) if flight.id == id && flight.cancel() => Ok(vec![]),
            _ => Err("not_running"),
        }
    }
}

/// The pipe closed or broke. Nobody is left to read the reply.
impl Drop for Intake {
    fn drop(&mut self) {
        if let Some(flight) = &self.0 {
            flight.cancel();
        }
    }
}
