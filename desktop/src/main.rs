// Keep a console from opening beside the window on Windows.
#![cfg_attr(windows, windows_subsystem = "windows")]
//! The process a script talks to. Windows belong to the first thread on
//! macOS, so others read the script's calls and answer them.
use eframe::egui::{self, Theme, ViewportBuilder, ViewportCommand};
use kscript_desktop::{
    desk::{Calls, Desk},
    style::{Look, System},
    tree::{Scheme, Titlebar, Window},
    view::{View, fonts},
    wire,
};
use mundy::{Interest, Preferences, Subscription};
use std::{io, sync::mpsc, thread};

struct App {
    window: Window,
    view: View,
    desk: Desk,
    /// Somebody closed the window, so the program goes on.
    closing: bool,
    /// Follows the accent colour of the system while the window is open.
    _accent: Subscription,
}

impl eframe::App for App {
    /// Runs before each frame, and also while the window is hidden.
    fn logic(&mut self, context: &egui::Context, _: &mut eframe::Frame) {
        if self.desk.lock().close {
            context.send_viewport_cmd(ViewportCommand::Close);
        }
        self.closing |= context.input(|input| input.viewport().close_requested());
    }

    fn ui(&mut self, ui: &mut egui::Ui, _: &mut eframe::Frame) {
        let (accent, full) = {
            let mut shared = self.desk.lock();
            self.view.renew(ui, &mut self.window.root, &mut shared.root);
            (shared.accent, shared.events.full())
        };
        let dark = match self.window.scheme {
            Scheme::Dark => true,
            Scheme::Light => false,
            Scheme::System => ui.ctx().system_theme() == Some(Theme::Dark),
        };
        let system = self.window.system.unwrap_or(System::here());
        let look = Look::new(system, dark, accent, &self.window.styles);
        if full {
            ui.disable();
        }
        for event in self.view.show(ui, &look, &self.window.root) {
            self.desk.change(|shared| shared.events.push(event));
        }
    }

    /// macOS ends the process after this when a person quits from the menu.
    fn on_exit(&mut self, _: Option<&eframe::glow::Context>) {
        if !self.closing {
            self.desk.quit();
        }
    }
}

fn show(window: Window, desk: &Desk) -> eframe::Result {
    let mut viewport = ViewportBuilder::default()
        .with_title(&window.title)
        .with_inner_size([window.width, window.height])
        .with_resizable(window.resizable)
        .with_minimize_button(window.minimizable)
        .with_maximize_button(window.maximizable)
        .with_decorations(window.titlebar == Titlebar::System);
    if window.min_width.or(window.min_height).is_some() {
        let side = |n: Option<f32>| n.unwrap_or(1.0);
        viewport = viewport.with_min_inner_size([side(window.min_width), side(window.min_height)]);
    }
    if window.max_width.or(window.max_height).is_some() {
        let side = |n: Option<f32>| n.unwrap_or(f32::INFINITY);
        viewport = viewport.with_max_inner_size([side(window.max_width), side(window.max_height)]);
    }
    let options = eframe::NativeOptions {
        viewport,
        ..Default::default()
    };
    let title = window.title.clone();
    let desk = desk.clone();
    eframe::run_native(
        &title,
        options,
        Box::new(move |creation| {
            creation.egui_ctx.set_fonts(fonts());
            desk.lock().context = Some(creation.egui_ctx.clone());
            let changed = desk.clone();
            let accent = Preferences::subscribe(Interest::AccentColor, move |now: Preferences| {
                changed.change(|shared| {
                    shared.accent = now.accent_color.0.map(|colour| {
                        let [red, green, blue, _] = colour.to_u8_array();
                        egui::Color32::from_rgb(red, green, blue)
                    });
                });
            });
            Ok(Box::new(App {
                window,
                view: View::default(),
                desk,
                closing: false,
                _accent: accent,
            }))
        }),
    )
}

fn main() {
    let desk = Desk::default();
    let (windows, opened) = mpsc::channel();
    let (sent, asked) = mpsc::sync_channel::<Vec<String>>(1);
    let mut calls = Calls::new(desk.clone(), windows);
    thread::spawn(move || {
        let mut input = io::stdin().lock();
        while let Some(fields) = wire::read(&mut input) {
            if sent.send(fields).is_err() {
                break;
            }
        }
        // The script ended, and its window goes with it at once, also while a
        // call waits for an event.
        std::process::exit(0);
    });
    thread::spawn(move || {
        let mut output = io::stdout().lock();
        for fields in asked {
            if calls.reply(&mut output, &fields).is_err() {
                break;
            }
        }
        std::process::exit(0);
    });
    for window in opened {
        let failed = show(window, &desk).is_err();
        desk.lock().failed = failed;
        desk.closed();
    }
}
