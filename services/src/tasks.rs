//! Work that can take longer than one call. It runs on a thread of its own, and
//! the caller asks again until it is over. Nothing here outlives the process.
use crate::{
    Reply,
    identity::{bound, token},
};
use std::{
    collections::HashMap,
    sync::{
        Arc,
        atomic::{AtomicU8, Ordering::SeqCst},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};

/// Below the five seconds after which a host gives up on a call.
pub(crate) const LONGEST_WAIT: Duration = Duration::from_secs(4);
const MAX_RUNNING: usize = 8;
/// With those that ended and that nobody asked for.
const MAX_KEPT: usize = 256;
/// A result that nobody asked for is forgotten.
const KEEP: Duration = Duration::from_secs(300);

/// Decides between the caller who gives up and the work that is about to do
/// what cannot be undone. Whoever is first wins, and the other one knows.
#[derive(Default)]
pub(crate) struct Stop(AtomicU8);

const OPEN: u8 = 0;
const COMMITTED: u8 = 1;
const STOPPED: u8 = 2;

impl Stop {
    /// Asked by the work, before the step that cannot be undone.
    pub(crate) fn commit(&self) -> bool {
        self.0
            .compare_exchange(OPEN, COMMITTED, SeqCst, SeqCst)
            .is_ok()
    }

    /// Asked by the caller. False when it is too late.
    pub(crate) fn stop(&self) -> bool {
        let before = self.0.compare_exchange(OPEN, STOPPED, SeqCst, SeqCst);
        before.is_ok() || before == Err(STOPPED)
    }

    pub(crate) fn stopped(&self) -> bool {
        self.0.load(SeqCst) == STOPPED
    }
}

struct Task {
    done: mpsc::Receiver<Reply>,
    /// Over, and nobody asked yet.
    ended: Option<Reply>,
    stop: Arc<Stop>,
    until: Instant,
    /// The caller will not come back, so its answer is not kept.
    left: bool,
}

#[derive(Default)]
pub(crate) struct Tasks(HashMap<String, Task>);

impl Tasks {
    /// Starts `work` and waits for it. After `LONGEST_WAIT` the answer is
    /// `running` and a name for `task.wait`. After `limit` it is `timeout`,
    /// unless the work has passed the point of no return.
    pub(crate) fn start(
        &mut self,
        limit: Duration,
        work: impl FnOnce(&Stop) -> Reply + Send + 'static,
    ) -> Reply {
        self.start_waiting(limit, LONGEST_WAIT, work)
    }

    /// As `start`, and answers `running` after `first` when the caller has
    /// less time than `LONGEST_WAIT`.
    pub(crate) fn start_waiting(
        &mut self,
        limit: Duration,
        first: Duration,
        work: impl FnOnce(&Stop) -> Reply + Send + 'static,
    ) -> Reply {
        let now = Instant::now();
        self.0.retain(|_, task| now < task.until + KEEP);
        for task in self.0.values_mut().filter(|task| task.ended.is_none()) {
            task.ended = match task.done.try_recv() {
                Ok(reply) => Some(reply),
                Err(mpsc::TryRecvError::Empty) => None,
                Err(mpsc::TryRecvError::Disconnected) => Some(Err("unavailable")),
            };
        }
        self.0.retain(|_, task| !task.left || task.ended.is_none());
        let running = self.0.values().filter(|task| task.ended.is_none()).count();
        if running >= MAX_RUNNING || self.0.len() >= MAX_KEPT {
            return Err("busy");
        }
        let id = token()?;
        let stop = Arc::new(Stop::default());
        let (send, done) = mpsc::sync_channel(1);
        let seen = Arc::clone(&stop);
        thread::Builder::new()
            .spawn(move || {
                let _ = send.send(work(&seen));
            })
            .map_err(|_| "unavailable")?;
        let until = now + limit;
        let ended = None;
        self.0.insert(
            id.clone(),
            Task {
                done,
                ended,
                stop,
                until,
                left: false,
            },
        );
        self.wait(&id, first.min(LONGEST_WAIT))
    }

    fn wait(&mut self, id: &str, longest: Duration) -> Reply {
        let task = self.0.get_mut(id).ok_or("not_running")?;
        if let Some(reply) = task.ended.take() {
            self.0.remove(id);
            return reply;
        }
        let left = task.until.saturating_duration_since(Instant::now());
        // At the end of its time the work says so itself, a moment later.
        let grace = Duration::from_millis(250);
        let reply = match task.done.recv_timeout(longest.min(left + grace)) {
            Ok(reply) => reply,
            Err(mpsc::RecvTimeoutError::Disconnected) => Err("unavailable"),
            Err(mpsc::RecvTimeoutError::Timeout) => {
                if Instant::now() < task.until || !task.stop.stop() {
                    return Ok(vec!["running".into(), id.to_owned()]);
                }
                Err("timeout")
            }
        };
        self.0.remove(id);
        reply
    }

    pub(crate) fn call(&mut self, fields: &[String]) -> Reply {
        match fields {
            [op, id, millis] if op == "task.wait" => {
                let longest = LONGEST_WAIT.as_millis() as i64;
                let millis = bound(millis, 0, longest)? as u64;
                self.wait(id, Duration::from_millis(millis))
            }
            // It goes on, and counts while it runs. Nobody asks how it ended.
            [op, id] if op == "task.leave" => {
                let task = self.0.get_mut(id).ok_or("not_running")?;
                task.left = true;
                Ok(vec![])
            }
            [op, id] if op == "task.cancel" => {
                let task = self.0.get(id).ok_or("not_running")?;
                if !task.stop.stop() {
                    return Err("too_late");
                }
                self.0.remove(id);
                Ok(vec![])
            }
            _ => Err("operation"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ask(tasks: &mut Tasks, fields: &[&str]) -> Reply {
        tasks.call(&fields.iter().map(|f| f.to_string()).collect::<Vec<_>>())
    }

    #[test]
    fn a_long_task_is_asked_for_again() {
        let mut tasks = Tasks::default();
        let quick = tasks.start(Duration::from_secs(9), |_| Ok(vec!["done".into()]));
        assert_eq!(quick.unwrap(), ["done"]);
        assert!(tasks.0.is_empty());
        let (go, wait) = mpsc::channel::<()>();
        let started = tasks
            .start(Duration::from_secs(60), move |_| {
                let _ = wait.recv();
                Ok(vec!["late".into()])
            })
            .unwrap();
        assert_eq!(started[0], "running");
        let id = &started[1];
        assert_eq!(ask(&mut tasks, &["task.wait", id, "10"]).unwrap(), started);
        go.send(()).unwrap();
        let reply = ask(&mut tasks, &["task.wait", id, "4000"]);
        assert_eq!(reply.unwrap(), ["late"]);
        // It is handed over once, and nobody guesses the name of another one.
        for id in [id, "x"] {
            assert_eq!(
                ask(&mut tasks, &["task.wait", id, "10"]),
                Err("not_running")
            );
        }
        for bad in ["-1", "4001", "x"] {
            assert_eq!(ask(&mut tasks, &["task.wait", id, bad]), Err("input"));
        }
    }

    #[test]
    fn only_one_side_decides_at_the_end_of_the_time() {
        let mut tasks = Tasks::default();
        let hang = || thread::sleep(Duration::from_secs(2));
        // The work did not commit, so it never does.
        let (told, heard) = mpsc::channel();
        let reply = tasks.start(Duration::from_millis(50), move |stop| {
            hang();
            told.send(stop.commit()).unwrap();
            Ok(vec![])
        });
        assert_eq!(reply, Err("timeout"));
        assert!(!heard.recv().unwrap());
        // It did, so the caller hears how it ended.
        let mut reply = tasks.start(Duration::from_millis(50), move |stop| {
            assert!(stop.commit());
            hang();
            Ok(vec!["sent".into()])
        });
        while let Ok([state, id]) = reply.as_deref()
            && state == "running"
        {
            assert_eq!(ask(&mut tasks, &["task.cancel", id]), Err("too_late"));
            let id = id.clone();
            reply = ask(&mut tasks, &["task.wait", &id, "4000"]);
        }
        assert_eq!(reply.unwrap(), ["sent"]);
    }

    #[test]
    fn a_few_tasks_run_side_by_side() {
        let mut tasks = Tasks::default();
        let mut ids = vec![];
        for _ in 0..MAX_RUNNING {
            // Started without waiting four seconds for each.
            let (send, done) = mpsc::sync_channel(1);
            let id = token().unwrap();
            let stop = Arc::new(Stop::default());
            let until = Instant::now() + Duration::from_secs(60);
            let ended = None;
            let task = Task {
                done,
                ended,
                stop,
                until,
                left: false,
            };
            tasks.0.insert(id.clone(), task);
            ids.push((id, send));
        }
        let one = |tasks: &mut Tasks| tasks.start(Duration::from_secs(1), |_| Ok(vec![]));
        assert_eq!(one(&mut tasks), Err("busy"));
        let none: Vec<String> = vec![];
        assert_eq!(ask(&mut tasks, &["task.cancel", &ids[0].0]).unwrap(), none);
        assert!(one(&mut tasks).is_ok());
        // One that ended makes room, also while nobody asks for its result.
        let (id, send) = &ids[1];
        send.send(Ok(vec!["over".into()])).unwrap();
        let (_kept, done) = mpsc::sync_channel(1);
        let until = Instant::now() + Duration::from_secs(60);
        let (stop, ended) = (Arc::new(Stop::default()), None);
        let task = Task {
            done,
            ended,
            stop,
            until,
            left: false,
        };
        tasks.0.insert("another".into(), task);
        assert!(one(&mut tasks).is_ok());
        assert_eq!(ask(&mut tasks, &["task.wait", id, "0"]).unwrap(), ["over"]);
    }

    #[test]
    fn what_nobody_comes_back_for_is_not_kept() {
        let mut tasks = Tasks::default();
        for _ in 0..MAX_KEPT + 1 {
            let (go, wait) = mpsc::channel::<()>();
            let started = tasks
                .start_waiting(Duration::from_secs(60), Duration::ZERO, move |_| {
                    let _ = wait.recv();
                    Ok(vec![])
                })
                .unwrap();
            let none: Vec<String> = vec![];
            assert_eq!(ask(&mut tasks, &["task.leave", &started[1]]).unwrap(), none);
            go.send(()).unwrap();
            // It still counts while it runs.
            while tasks.0[&started[1]].done.try_recv().is_err() {
                thread::yield_now();
            }
            tasks.0.get_mut(&started[1]).unwrap().ended = Some(Ok(vec![]));
        }
        assert!(tasks.0.len() <= 1);
        assert_eq!(ask(&mut tasks, &["task.leave", "x"]), Err("not_running"));
    }
}
