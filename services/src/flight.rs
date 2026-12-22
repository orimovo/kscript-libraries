//! A read the host may stop. The host has one read outstanding on this pipe,
//! so stopping it can reach no other request, worker or process.
//!
//! Every frame gets exactly one reply, in order, whatever it says. A script
//! can send these frames too, so none of them can put the pipe out of step.
use super::{READ, Reply};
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
const CANCELLED: &str = "cancelled";
/// No read runs longer, whatever the frame asks for.
const LONGEST: u64 = 5000;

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
    fn finish(&self, reply: Reply) -> Reply {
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
    Call(Vec<String>),
    Read(Vec<String>, Arc<Flight>),
}

impl Job {
    pub fn run(self, services: &mut super::Services) -> Reply {
        match self {
            Self::Answer(reply) => reply,
            Self::Call(fields) => services.call(&fields, None),
            Self::Read(fields, flight) => {
                let reply = services.call(&fields, Some(&flight));
                flight.finish(reply)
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

/// Turns frames into jobs, in order, on the thread that reads the pipe. That
/// is why a cancel is seen while its read still runs, and never before it.
#[derive(Default)]
pub struct Intake(Option<Arc<Flight>>);

impl Intake {
    pub fn accept(&mut self, mut fields: Vec<String>) -> Job {
        match fields.first().map(String::as_str) {
            Some("features") => Job::Answer(match fields.len() {
                1 => Ok(vec![WITHIN.into()]),
                _ => Err("input"),
            }),
            Some("cancel") => Job::Answer(self.cancel(&fields[1..])),
            Some(WITHIN) => match Self::within(&fields[1..]) {
                Ok(flight) => {
                    self.0 = Some(Arc::clone(&flight));
                    Job::Read(fields.split_off(3), flight)
                }
                Err(code) => Job::Answer(Err(code)),
            },
            _ => Job::Call(fields),
        }
    }

    fn within(fields: &[String]) -> Result<Arc<Flight>, &'static str> {
        let [id, left, rest @ ..] = fields else {
            return Err("input");
        };
        let (id, left) = (number(id)?, number(left)?);
        if left == 0 {
            return Err("input");
        }
        // Only a read may be stopped halfway.
        if rest.first().is_none_or(|mark| mark != READ) {
            return Err("read_only");
        }
        Ok(Flight::new(id, Duration::from_millis(left.min(LONGEST))))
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
