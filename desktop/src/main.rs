// Keep a console from opening beside the window on Windows.
#![cfg_attr(windows, windows_subsystem = "windows")]
//! The process a script talks to. Windows belong to the first thread on
//! macOS, so a second one answers the script.
use eframe::egui::{self, Theme, ViewportBuilder, ViewportCommand};
use kscript_desktop::{
    style::{Look, System},
    tree::{Node, Scheme, Window},
    view::{Event, View, fonts},
    wire,
};
use std::{
    io,
    sync::{Arc, Mutex, MutexGuard, mpsc},
    thread,
    time::Duration,
};

/// The host allows five seconds for each call.
const WAIT: u64 = 4000;
/// Events the script has not asked for yet. A script that stopped asking must
/// not make the window grow without end.
const WAITING: usize = 256;

#[derive(Default)]
struct Shared {
    context: Option<egui::Context>,
    root: Option<Node>,
    close: bool,
    failed: bool,
}

type Desk = Arc<Mutex<Shared>>;

fn lock(desk: &Desk) -> MutexGuard<'_, Shared> {
    desk.lock().unwrap_or_else(|broken| broken.into_inner())
}

struct App {
    window: Window,
    view: View,
    desk: Desk,
    events: mpsc::SyncSender<Event>,
}

impl eframe::App for App {
    fn ui(&mut self, ui: &mut egui::Ui, _: &mut eframe::Frame) {
        {
            let mut desk = lock(&self.desk);
            if let Some(root) = desk.root.take() {
                self.window.root = root;
            }
            if desk.close {
                ui.ctx().send_viewport_cmd(ViewportCommand::Close);
            }
        }
        let dark = match self.window.scheme {
            Scheme::Dark => true,
            Scheme::Light => false,
            Scheme::System => ui.ctx().system_theme() == Some(Theme::Dark),
        };
        let system = self.window.system.unwrap_or(System::here());
        let look = Look::new(system, dark, None, &self.window.styles);
        for event in self.view.show(ui, &look, &self.window.root) {
            let _ = self.events.try_send(event);
        }
    }
}

fn show(window: Window, desk: &Desk, events: &mpsc::SyncSender<Event>) -> eframe::Result {
    let options = eframe::NativeOptions {
        viewport: ViewportBuilder::default()
            .with_title(&window.title)
            .with_inner_size([window.width, window.height])
            .with_resizable(window.resizable),
        ..Default::default()
    };
    let title = window.title.clone();
    let (desk, events) = (desk.clone(), events.clone());
    eframe::run_native(
        &title,
        options,
        Box::new(move |creation| {
            creation.egui_ctx.set_fonts(fonts());
            lock(&desk).context = Some(creation.egui_ctx.clone());
            Ok(Box::new(App {
                window,
                view: View::default(),
                desk,
                events,
            }))
        }),
    )
}

struct Calls {
    desk: Desk,
    windows: mpsc::Sender<Window>,
    events: mpsc::Receiver<Event>,
    open: bool,
}

impl Calls {
    fn change(&self, change: impl FnOnce(&mut Shared)) {
        let mut desk = lock(&self.desk);
        change(&mut desk);
        if let Some(context) = &desk.context {
            context.request_repaint();
        }
    }

    fn answer(&mut self, fields: &[String]) -> Result<Vec<String>, &'static str> {
        let fields: Vec<&str> = fields.iter().map(String::as_str).collect();
        match fields[..] {
            ["features"] => Ok(vec!["window".into()]),
            ["window.open", window] if !self.open => {
                let window = Window::parse(window)?;
                *lock(&self.desk) = Shared::default();
                self.windows.send(window).map_err(|_| "unavailable")?;
                self.open = true;
                Ok(vec![])
            }
            ["window.draw", root] if self.open => {
                let root = Node::parse(root)?;
                self.change(|desk| desk.root = Some(root));
                Ok(vec![])
            }
            ["window.next", wait] if self.open => {
                let wait = wait.parse().ok().filter(|ms| *ms <= WAIT).ok_or("input")?;
                match self.events.recv_timeout(Duration::from_millis(wait)) {
                    Ok(event) => {
                        if event == Event::Closed {
                            self.open = false;
                            if lock(&self.desk).failed {
                                return Err("unavailable");
                            }
                        }
                        Ok(vec![serde_json::to_string(&event).map_err(|_| "protocol")?])
                    }
                    Err(_) => Ok(vec![]),
                }
            }
            ["window.close"] if self.open => {
                self.change(|desk| desk.close = true);
                Ok(vec![])
            }
            _ => Err("input"),
        }
    }
}

fn main() {
    let desk = Desk::default();
    let (windows, opened) = mpsc::channel();
    let (sent, events) = mpsc::sync_channel(WAITING);
    let mut calls = Calls {
        desk: desk.clone(),
        windows,
        events,
        open: false,
    };
    thread::spawn(move || {
        let (mut input, mut output) = (io::stdin().lock(), io::stdout().lock());
        while let Some(fields) = wire::read(&mut input) {
            if wire::write(&mut output, calls.answer(&fields)).is_err() {
                break;
            }
        }
        // The script ended, and its window goes with it.
        std::process::exit(0);
    });
    for window in opened {
        if show(window, &desk, &sent).is_err() {
            lock(&desk).failed = true;
        }
        lock(&desk).context = None;
        // Waits for room: a script must learn that its window is gone.
        let _ = sent.send(Event::Closed);
    }
}
