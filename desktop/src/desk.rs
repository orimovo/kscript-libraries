//! What the window and the thread that answers the script share. The first
//! thread draws, so a call never waits for it longer than `WAIT`.
use crate::{
    tree::{Node, Window},
    view::{Event, Sent},
    wire,
};
use eframe::egui::{self, Color32};
use std::{
    collections::VecDeque,
    io::Write,
    sync::{Arc, Condvar, Mutex, MutexGuard, mpsc},
    time::Duration,
};

/// The host allows five seconds for each call.
const WAIT: Duration = Duration::from_millis(4000);
/// A script that stopped asking must not make the window grow without end.
const WAITING: usize = 256;

/// Events the script has not asked for yet.
#[derive(Default)]
pub struct Waiting(VecDeque<Sent>);

impl Waiting {
    /// Nothing more is taken until the script asks again.
    pub fn full(&self) -> bool {
        self.0.len() >= WAITING
    }

    /// Of a word typed into one field, or a slider dragged, only the newest
    /// value is kept. A slow script gets it instead of every step before it.
    pub fn push(&mut self, sent: Sent) {
        let newer = match (self.0.back().map(|last| &last.event), &sent.event) {
            (Some(Event::Change { path: old, .. }), Event::Change { path, .. })
            | (Some(Event::Slide { path: old, .. }), Event::Slide { path, .. }) => old == path,
            _ => false,
        };
        if newer {
            self.0.pop_back();
        }
        if !self.full() {
            self.0.push_back(sent);
        }
    }
}

#[derive(Default)]
pub struct Shared {
    pub context: Option<egui::Context>,
    /// A new drawing, and the last event it answers.
    pub root: Option<(Node, u64)>,
    pub accent: Option<Color32>,
    pub events: Waiting,
    /// The script wants the window closed.
    pub close: bool,
    /// The window could not open.
    pub failed: bool,
    /// There is no window any more, and whether the script has been told.
    gone: bool,
    told: bool,
    /// The program is about to end.
    quit: bool,
}

#[derive(Clone, Default)]
pub struct Desk(Arc<(Mutex<Shared>, Condvar)>);

impl Desk {
    pub fn lock(&self) -> MutexGuard<'_, Shared> {
        self.0.0.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    /// Changes something, and wakes the window or whoever waits for it.
    pub fn change(&self, change: impl FnOnce(&mut Shared)) {
        let mut shared = self.lock();
        change(&mut shared);
        self.0.1.notify_all();
        if let Some(context) = &shared.context {
            context.request_repaint();
        }
    }

    fn wait(&self, time: Duration, until: impl Fn(&Shared) -> bool) -> MutexGuard<'_, Shared> {
        let waited = self
            .0
            .1
            .wait_timeout_while(self.lock(), time, |shared| !until(shared));
        waited.unwrap_or_else(|broken| broken.into_inner()).0
    }

    /// The window is gone.
    pub fn closed(&self) {
        self.change(|shared| {
            shared.context = None;
            shared.gone = true;
        });
    }

    /// The program ends when this returns. A script that has not heard that its
    /// window is gone would lose its state.
    pub fn quit(&self) {
        self.lock().quit = true;
        self.closed();
        drop(self.wait(WAIT, |shared| shared.told));
    }
}

/// Answers the script.
pub struct Calls {
    desk: Desk,
    windows: mpsc::Sender<Window>,
    open: bool,
}

impl Calls {
    pub fn new(desk: Desk, windows: mpsc::Sender<Window>) -> Self {
        Self {
            desk,
            windows,
            open: false,
        }
    }

    /// Writes one reply.
    pub fn reply(&mut self, output: &mut impl Write, fields: &[String]) -> std::io::Result<()> {
        let open = self.open;
        let answer = self.answer(fields);
        wire::write(output, answer)?;
        if open && !self.open {
            self.desk.change(|shared| shared.told = true);
        }
        Ok(())
    }

    fn answer(&mut self, fields: &[String]) -> Result<Vec<String>, &'static str> {
        let fields: Vec<&str> = fields.iter().map(String::as_str).collect();
        match fields[..] {
            ["features"] => Ok(vec!["window".into()]),
            ["window.open", window] if !self.open => {
                let window = Window::parse(window)?;
                let mut shared = self.desk.lock();
                if shared.quit {
                    return Err("unavailable");
                }
                *shared = Shared::default();
                self.windows.send(window).map_err(|_| "unavailable")?;
                self.open = true;
                Ok(vec![])
            }
            ["window.draw", root, answered] if self.open => {
                let root = Node::parse(root)?;
                let answered = answered.parse().map_err(|_| "input")?;
                self.desk
                    .change(|shared| shared.root = Some((root, answered)));
                Ok(vec![])
            }
            ["window.next", wait] if self.open => {
                let wait = wait.parse().map(Duration::from_millis);
                let wait = wait.ok().filter(|time| *time <= WAIT).ok_or("input")?;
                let mut shared = self
                    .desk
                    .wait(wait, |now| now.gone || !now.events.0.is_empty());
                let full = shared.events.full();
                let event = match shared.events.0.pop_front() {
                    Some(event) => event,
                    None if shared.gone => {
                        self.open = false;
                        if shared.failed {
                            return Err("unavailable");
                        }
                        let event = Event::Closed;
                        Sent { n: 0, event }
                    }
                    None => return Ok(vec![]),
                };
                drop(shared);
                if full {
                    self.desk.change(|_| {});
                }
                Ok(vec![serde_json::to_string(&event).map_err(|_| "protocol")?])
            }
            // The script has no more use for the window or for what is waiting.
            ["window.close"] if self.open => {
                self.desk.change(|shared| shared.close = true);
                if !self.desk.wait(WAIT, |shared| shared.gone).gone {
                    return Err("timeout");
                }
                self.open = false;
                Ok(vec![])
            }
            _ => Err("input"),
        }
    }
}
