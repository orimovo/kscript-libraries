// Keep a console from opening beside the window on Windows.
#![cfg_attr(windows, windows_subsystem = "windows")]
//! The process a script talks to. `kscript` starts it for a script, and a person
//! starts it as a packaged app, which then starts the script. Windows belong to
//! the first thread on macOS, so others read the script's calls and answer them.
mod opened;
mod screen;

use eframe::egui::IconData;
use kscript_desktop::{
    app::App,
    desk::{Calls, Desk, PATIENCE},
    wire,
};
use std::{
    io::{Read, Write},
    process::{Child, ExitStatus},
    sync::{Arc, Mutex, mpsc},
    thread,
    time::{Duration, Instant},
};

/// Whose windows these are.
#[derive(Default)]
struct Program {
    /// Nothing for a script that `kscript` runs.
    app: Option<App>,
    icon: Option<Arc<IconData>>,
    script: Mutex<Option<Child>>,
}

impl Program {
    fn name(&self) -> Option<&str> {
        self.app.as_ref().map(|app| app.name.as_str())
    }

    /// Ends the script of an app at once.
    fn kill(&self) {
        let mut script = self
            .script
            .lock()
            .unwrap_or_else(|broken| broken.into_inner());
        if let Some(mut child) = script.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }

    /// Lets the script of an app finish, and ends one that does not.
    fn last(&self) -> Option<ExitStatus> {
        let mut script = self
            .script
            .lock()
            .unwrap_or_else(|broken| broken.into_inner());
        let mut child = script.take()?;
        let until = Instant::now() + PATIENCE;
        loop {
            if let Some(status) = child.try_wait().ok()? {
                return Some(status);
            }
            if Instant::now() > until {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
            thread::sleep(Duration::from_millis(10));
        }
    }
}

/// Answers a script over its two streams. `ended` runs once there is none.
fn serve(
    desk: &Desk,
    mut input: impl Read + Send + 'static,
    mut output: impl Write + Send + 'static,
    ended: impl Fn() + Send + Sync + 'static,
) -> mpsc::Receiver<u64> {
    let (windows, opened) = mpsc::channel();
    let (sent, asked) = mpsc::sync_channel(1);
    let mut calls = Calls::new(desk.clone(), windows);
    let ended = Arc::new(ended);
    let done = ended.clone();
    thread::spawn(move || {
        while let Some(call) = wire::read(&mut input) {
            if sent.send(call).is_err() {
                break;
            }
        }
        drop(sent);
        // The script ended, and its window goes with it at once, also while a
        // call waits for an event.
        done();
    });
    thread::spawn(move || {
        for call in asked {
            if calls.reply(&mut output, call).is_err() {
                break;
            }
        }
        ended();
    });
    opened
}

/// Shows one window after another, on the first thread. False when one could
/// not open.
fn run(desk: &Desk, opened: &mpsc::Receiver<u64>, program: &Arc<Program>) -> bool {
    let mut all = true;
    for serial in opened {
        let failed = screen::show(serial, desk, program).is_err();
        all &= !failed;
        desk.dark();
        if let Some(pane) = desk.lock().pane(serial) {
            pane.failed = failed;
        }
        if !desk.closed(serial, PATIENCE) {
            break;
        }
    }
    all
}

fn main() {
    // `kscript` says so when it is the one that starts this.
    if std::env::var_os("KSCRIPT_STDIN").is_none() {
        opened::start();
        return;
    }
    let desk = Desk::default();
    let (input, output) = (std::io::stdin(), std::io::stdout());
    let opened = serve(&desk, input, output, || std::process::exit(0));
    run(&desk, &opened, &Arc::default());
}
