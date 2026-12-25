//! What the windows and the thread that answers the script share. Windows stand
//! on each other: the script talks to the top one, and those below wait.
use crate::{
    tree::{Node, Window},
    view::{Event, Sent, Update},
    wire::{self, Asked},
};
use eframe::egui::{self, Color32};
use std::{
    collections::VecDeque,
    io::Write,
    sync::{Arc, Condvar, Mutex, MutexGuard, mpsc},
    time::Duration,
};

/// How long the first thread may take for what the script waits for.
const WAIT: Duration = Duration::from_secs(4);
/// A script that is busy for longer after its window is closed has lost its way.
pub const PATIENCE: Duration = Duration::from_secs(30);
/// A script that stopped asking must not make the window grow without end.
const WAITING: usize = 256;
const WINDOWS: usize = 8;
const ICON: usize = 256 * 1024;

/// Events the script has not asked for yet.
#[derive(Default)]
pub struct Waiting(VecDeque<Sent>);

impl Waiting {
    /// Nothing more is taken until the script asks again.
    pub fn full(&self) -> bool {
        self.0.len() >= WAITING
    }

    /// Of a word typed into one field, a slider dragged or a list scrolled, only
    /// the newest value is kept. A slow script gets it instead of every step
    /// before it.
    pub fn push(&mut self, sent: Sent) {
        use Event::{Change, Number, Seen, Slide};
        let newer = match (self.0.back().map(|last| &last.event), &sent.event) {
            (Some(Change { path: old, .. }), Change { path, .. })
            | (Some(Slide { path: old, .. }), Slide { path, .. })
            | (Some(Number { path: old, .. }), Number { path, .. })
            | (Some(Seen { path: old, .. }), Seen { path, .. }) => old == path,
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

/// One window, as the script knows it.
#[derive(Default)]
pub struct Pane {
    /// Which one it is. No other window of the program has the same number.
    pub serial: u64,
    /// What it looks like, until the first thread takes it to open it.
    pub window: Option<Window>,
    pub icon: Option<Vec<u8>>,
    /// What the script answered to the events so far.
    pub update: Option<Update>,
    pub events: Waiting,
    /// The script called ui.close, and its handler has not ended yet.
    leaving: bool,
    /// The script has no more use for it.
    pub close: bool,
    /// There is no such window any more.
    pub gone: bool,
    /// It could not open.
    pub failed: bool,
}

#[derive(Default)]
pub struct Shared {
    pub context: Option<egui::Context>,
    pub accent: Option<Color32>,
    pub panes: Vec<Pane>,
    serial: u64,
    /// The program is about to end.
    quit: bool,
}

impl Shared {
    pub fn pane(&mut self, serial: u64) -> Option<&mut Pane> {
        self.panes.iter_mut().find(|pane| pane.serial == serial)
    }

    fn top(&mut self) -> Result<&mut Pane, String> {
        self.panes.last_mut().ok_or_else(|| "closed".into())
    }
}

#[derive(Clone, Default)]
pub struct Desk(Arc<(Mutex<Shared>, Condvar)>);

impl Desk {
    pub fn lock(&self) -> MutexGuard<'_, Shared> {
        self.0.0.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    /// Changes something, and wakes the windows or whoever waits for it.
    pub fn change<T>(&self, change: impl FnOnce(&mut Shared) -> T) -> T {
        let mut shared = self.lock();
        let result = change(&mut shared);
        self.0.1.notify_all();
        if let Some(context) = &shared.context {
            context.request_repaint_of(egui::ViewportId::ROOT);
        }
        result
    }

    fn wait(&self, time: Duration, until: impl Fn(&mut Shared) -> bool) -> MutexGuard<'_, Shared> {
        let waited = self
            .0
            .1
            .wait_timeout_while(self.lock(), time, |shared| !until(shared));
        waited.unwrap_or_else(|broken| broken.into_inner()).0
    }

    /// One window is gone. False when the script does not take note of it, which
    /// it cannot while it is busy with a handler that never ends.
    pub fn closed(&self, serial: u64, patience: Duration) -> bool {
        self.change(|shared| {
            if let Some(pane) = shared.pane(serial) {
                pane.gone = true;
            }
        });
        let open = |shared: &mut Shared| shared.pane(serial).is_none();
        open(&mut self.wait(patience, open))
    }

    /// The last window is gone, and the drawing with it.
    pub fn dark(&self) {
        self.lock().context = None;
    }

    /// The script is gone, and every window of it goes too.
    pub fn end(&self) {
        self.change(|shared| {
            shared.quit = true;
            shared.panes.clear();
        });
    }

    /// The program ends when this returns. A script that has not heard that its
    /// windows are gone would lose its state.
    pub fn quit(&self, patience: Duration) {
        self.change(|shared| {
            shared.quit = true;
            shared.context = None;
            for pane in &mut shared.panes {
                pane.gone = true;
            }
        });
        drop(self.wait(patience, |shared| shared.panes.is_empty()));
    }
}

/// Answers the script.
pub struct Calls {
    desk: Desk,
    windows: mpsc::Sender<u64>,
    /// How many views are being drawn. None of them can open a window.
    drawing: usize,
}

type Answer = Result<Vec<String>, String>;

impl Calls {
    /// `windows` gets the number of each window that opens on an empty desk.
    pub fn new(desk: Desk, windows: mpsc::Sender<u64>) -> Self {
        Self {
            desk,
            windows,
            drawing: 0,
        }
    }

    /// Writes one reply.
    pub fn reply(&mut self, output: &mut impl Write, asked: Asked) -> std::io::Result<()> {
        // The script is told before the window that ended is forgotten: what
        // waits for that can end the program.
        let mut told = None;
        let answer = self.answer(asked, &mut told);
        wire::write(output, answer)?;
        if let Some(serial) = told {
            self.desk
                .change(|shared| shared.panes.retain(|pane| pane.serial != serial));
        }
        Ok(())
    }

    fn answer(&mut self, asked: Asked, told: &mut Option<u64>) -> Answer {
        let fields: Vec<&str> = asked.fields.iter().map(String::as_str).collect();
        let nothing = Ok(vec![]);
        match fields[..] {
            ["features"] => Ok(vec!["window".into(), "app".into()]),
            // What is wrong with the app is for the person, so it is no code.
            ["app.pack", asked] => {
                let asked = serde_json::from_str(asked).map_err(|_| "input")?;
                Ok(match crate::pack::pack(asked) {
                    Ok(app) => {
                        let path = app.path.to_string_lossy().into_owned();
                        [vec!["done".into(), path], app.said].concat()
                    }
                    Err(text) => vec!["refused".into(), text],
                })
            }
            ["window.view"] => {
                self.drawing += 1;
                let leaving = self.desk.lock().top().is_ok_and(|pane| pane.leaving);
                Ok(if leaving {
                    vec!["closing".into()]
                } else {
                    vec![]
                })
            }
            ["window.end"] => {
                self.drawing = self.drawing.saturating_sub(1);
                nothing
            }
            ["window.open", window] => self.open(window, asked.data).map(|()| vec![]),
            ["window.draw", root, answered] => {
                let update = Update {
                    root: Some(Node::parse(root)?),
                    error: None,
                    answered: answered.parse().map_err(|_| "input")?,
                };
                self.update(update)
            }
            // A handler or its drawing failed. The window stays as it was.
            ["window.error", text, answered] => {
                self.desk.lock().top()?.leaving = false;
                self.update(Update {
                    root: None,
                    error: Some(text.into()),
                    answered: answered.parse().map_err(|_| "input")?,
                })
            }
            ["window.next"] => self.next(told),
            ["window.leave"] if self.drawing > 0 => Err("view".into()),
            ["window.leave"] => {
                self.desk.lock().top()?.leaving = true;
                nothing
            }
            // The script has no more use for the window or for what is waiting.
            ["window.close"] => {
                self.drawing = 0;
                let serial = self.desk.lock().top()?.serial;
                self.desk.change(|shared| {
                    if shared.panes.len() > 1 {
                        shared.panes.pop();
                    }
                });
                if self.desk.lock().pane(serial).is_none() {
                    return nothing;
                }
                // The next one can only open once this one is off the screen.
                let gone = |shared: &mut Shared| shared.pane(serial).is_none_or(|pane| pane.gone);
                self.desk.change(|shared| {
                    if let Some(pane) = shared.pane(serial) {
                        pane.close = true;
                    }
                });
                if !gone(&mut self.desk.wait(WAIT, gone)) {
                    return Err("timeout".into());
                }
                *told = Some(serial);
                nothing
            }
            _ => Err("input".into()),
        }
    }

    fn update(&mut self, mut update: Update) -> Answer {
        self.drawing = 0;
        self.desk.change(|shared| {
            let pane = shared.top()?;
            // A failure does not take back a drawing nobody has seen yet.
            if let (None, Some(last)) = (&update.root, pane.update.take()) {
                update.root = last.root;
            }
            pane.update = Some(update);
            Ok(vec![])
        })
    }

    fn open(&mut self, window: &str, icon: Option<Vec<u8>>) -> Result<(), String> {
        if self.drawing > 0 {
            return Err("view".into());
        }
        let window = Window::parse(window)?;
        let picture = |bytes: &Vec<u8>| {
            bytes.len() <= ICON && eframe::icon_data::from_png_bytes(bytes).is_ok()
        };
        if !icon.as_ref().is_none_or(picture) {
            return Err("icon".into());
        }
        let first = self.desk.change(|shared| {
            if shared.quit {
                return Err("unavailable");
            }
            if shared.panes.last().is_some_and(|pane| pane.gone) {
                return Err("gone");
            }
            if shared.panes.len() == WINDOWS {
                return Err("windows");
            }
            shared.serial += 1;
            let serial = shared.serial;
            shared.panes.push(Pane {
                serial,
                window: Some(window),
                icon,
                ..Pane::default()
            });
            Ok((shared.panes.len() == 1).then_some(serial))
        })?;
        if let Some(serial) = first {
            self.windows.send(serial).map_err(|_| "unavailable")?;
        }
        Ok(())
    }

    /// Waits for the next event, however long a person takes.
    fn next(&mut self, told: &mut Option<u64>) -> Answer {
        self.desk.lock().top()?;
        let ready = |shared: &mut Shared| {
            let top = shared.panes.last();
            top.is_none_or(|pane| pane.gone || !pane.events.0.is_empty())
        };
        let mut shared = loop {
            let mut shared = self.desk.wait(PATIENCE, ready);
            if ready(&mut shared) {
                break shared;
            }
        };
        let pane = shared.top()?;
        let full = pane.events.full();
        let event = match pane.events.0.pop_front() {
            Some(event) => event,
            None => {
                *told = Some(pane.serial);
                if pane.failed {
                    return Err("unavailable".into());
                }
                let event = Event::Closed;
                Sent { n: 0, event }
            }
        };
        drop(shared);
        if full {
            self.desk.change(|_| {});
        }
        Ok(vec![serde_json::to_string(&event).map_err(|_| "protocol")?])
    }
}
