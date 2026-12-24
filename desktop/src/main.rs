// Keep a console from opening beside the window on Windows.
#![cfg_attr(windows, windows_subsystem = "windows")]
//! The process a script talks to. Windows belong to the first thread on
//! macOS, so others read the script's calls and answer them.
use eframe::egui::{
    self, IconData, Key, Pos2, Sense, Stroke, StrokeKind, Theme, Ui, Vec2, ViewportBuilder,
    ViewportCommand, ViewportId, vec2,
};
use kscript_desktop::{
    desk::{Calls, Desk, PATIENCE, Pane},
    style::{Look, System},
    tree::{Scheme, Titlebar, Window},
    view::{View, fonts},
    wire,
};
use mundy::{Interest, Preferences, Subscription};
use std::{io, num::NonZeroUsize, sync::Arc, sync::mpsc, thread};

/// A window on the screen. The first one is that of the program, and the others
/// stand on it, each on the one before.
struct Shown {
    serial: u64,
    id: ViewportId,
    window: Window,
    view: View,
    icon: Option<Arc<IconData>>,
    title: String,
    /// The middle of the window below, where this one opens.
    middle: Option<Pos2>,
    /// The size a question was given for what it says.
    fitted: Option<Vec2>,
}

impl Shown {
    fn new(pane: &mut Pane) -> Option<Self> {
        let window = pane.window.take()?;
        let icon = pane.icon.take();
        let picture = |bytes: Vec<u8>| eframe::icon_data::from_png_bytes(&bytes).ok();
        let mut view = View::default();
        view.answers = window.dialog;
        Some(Self {
            serial: pane.serial,
            id: ViewportId::from_hash_of(("kscript-window", pane.serial)),
            title: window.root.title().unwrap_or(&window.title).to_owned(),
            icon: icon.and_then(picture).map(Arc::new),
            window,
            view,
            middle: None,
            fitted: None,
        })
    }

    fn builder(&self) -> ViewportBuilder {
        let window = &self.window;
        let mut viewport = ViewportBuilder::default()
            .with_title(&self.title)
            .with_inner_size([window.width, window.height])
            .with_resizable(window.resizable)
            .with_minimize_button(window.minimizable)
            .with_maximize_button(window.maximizable)
            .with_taskbar(window.taskbar);
        viewport = match window.titlebar {
            Titlebar::System => viewport,
            // The system keeps the edge, the shadow and the round corners.
            Titlebar::Border if cfg!(target_os = "macos") => viewport
                .with_fullsize_content_view(true)
                .with_titlebar_shown(false)
                .with_titlebar_buttons_shown(false)
                .with_title_shown(false),
            _ => viewport.with_decorations(false),
        };
        if let Some(icon) = &self.icon {
            viewport = viewport.with_icon(icon.clone());
        }
        if let Some(middle) = self.middle {
            viewport = viewport.with_position(middle - vec2(window.width, window.height) / 2.0);
        }
        if window.min_width.or(window.min_height).is_some() {
            let side = |n: Option<f32>| n.unwrap_or(1.0);
            viewport =
                viewport.with_min_inner_size([side(window.min_width), side(window.min_height)]);
        }
        if window.max_width.or(window.max_height).is_some() {
            let side = |n: Option<f32>| n.unwrap_or(f32::INFINITY);
            viewport =
                viewport.with_max_inner_size([side(window.max_width), side(window.max_height)]);
        }
        viewport
    }

    /// Draws the window. `below` is one that has another on it.
    fn draw(&mut self, ui: &mut Ui, desk: &Desk, below: bool) {
        let (accent, full) = {
            let mut shared = desk.lock();
            let accent = shared.accent;
            let Some(pane) = shared.pane(self.serial) else {
                return;
            };
            self.view.renew(ui, &mut self.window.root, &mut pane.update);
            (accent, pane.events.full())
        };
        let context = ui.ctx().clone();
        let title = self.window.root.title().unwrap_or(&self.window.title);
        if title != self.title {
            self.title = title.to_owned();
            context.send_viewport_cmd(ViewportCommand::Title(self.title.clone()));
        }
        let dark = match self.window.scheme {
            Scheme::Dark => true,
            Scheme::Light => false,
            Scheme::System => context.system_theme() == Some(Theme::Dark),
        };
        let system = self.window.system.unwrap_or(System::here());
        let look = Look::new(system, dark, accent, &self.window.styles);
        if full || below {
            ui.disable();
        }
        self.view.asleep = below;
        let all = ui.max_rect();
        if self.window.titlebar != Titlebar::System {
            // Without a title bar the empty parts of the window move it.
            let empty = ui.interact(all, egui::Id::unique("kscript-move"), Sense::drag());
            if empty.drag_started() {
                context.send_viewport_cmd(ViewportCommand::StartDrag);
            }
        }
        for event in self.view.show(ui, &look, &self.window.root) {
            self.tell(desk, event);
        }
        if self.window.titlebar == Titlebar::Border && cfg!(not(target_os = "macos")) {
            let paint = look.style("menu", None, None).paint(Default::default());
            let line = Stroke::new(1.0, look.colour(paint.border));
            ui.painter().rect_stroke(all, 0.0, line, StrokeKind::Inside);
        }
        if self.window.dialog {
            self.fit(&context, all.size());
        }
    }

    /// Makes a question as high as what it says.
    fn fit(&mut self, context: &egui::Context, now: Vec2) {
        let Some(content) = self.view.content else {
            return;
        };
        let size = vec2(now.x, content.y.ceil().clamp(40.0, 800.0));
        if !context.will_discard() && self.fitted.is_none_or(|last| (last - size).length() > 1.0) {
            self.fitted = Some(size);
            context.send_viewport_cmd(ViewportCommand::InnerSize(size));
        }
    }

    fn tell(&self, desk: &Desk, event: kscript_desktop::view::Sent) {
        desk.change(|shared| {
            if let Some(pane) = shared.pane(self.serial) {
                pane.events.push(event);
            }
        });
    }

    /// The person is done with the window.
    fn end(&mut self, desk: &Desk) {
        for event in self.view.end() {
            self.tell(desk, event);
        }
    }
}

struct App {
    shown: Vec<Shown>,
    desk: Desk,
    /// Somebody closed the window, so the program goes on.
    closing: bool,
    /// Follows the accent colour of the system while the window is open.
    _accent: Subscription,
}

impl App {
    /// Opens and closes what the script asked for since the last frame.
    fn follow(&mut self) {
        let mut shared = self.desk.lock();
        self.shown.retain(|shown| {
            let first = shown.id == ViewportId::ROOT;
            first || shared.pane(shown.serial).is_some_and(|pane| !pane.gone)
        });
        for pane in &mut shared.panes {
            if !pane.gone {
                self.shown.extend(Shown::new(pane));
            }
        }
    }
}

impl eframe::App for App {
    /// Runs before each frame, and also while the window is hidden.
    fn logic(&mut self, context: &egui::Context, _: &mut eframe::Frame) {
        self.follow();
        let [first, over @ ..] = &mut self.shown[..] else {
            return;
        };
        let asked = context.input(|input| input.viewport().close_requested());
        let close = self
            .desk
            .lock()
            .pane(first.serial)
            .is_none_or(|pane| pane.close);
        if let (true, false, Some(top)) = (asked, close, over.last()) {
            // The window on it wants an answer first.
            context.send_viewport_cmd(ViewportCommand::CancelClose);
            context.send_viewport_cmd_to(top.id, ViewportCommand::Focus);
            return;
        }
        if close {
            context.send_viewport_cmd(ViewportCommand::Close);
        }
        if asked && !self.closing {
            self.closing = true;
            first.end(&self.desk);
        }
    }

    fn ui(&mut self, ui: &mut Ui, _: &mut eframe::Frame) {
        let Self { shown, desk, .. } = self;
        let count = shown.len();
        let Some((first, over)) = shown.split_first_mut() else {
            return;
        };
        first.draw(ui, desk, count > 1);
        let place = |context: &egui::Context| {
            context.input(|input| input.viewport().outer_rect.map(|rect| rect.center()))
        };
        let mut middle = place(ui.ctx());
        let mut focused = ui.input(|input| input.viewport().focused == Some(true));
        let context = ui.ctx().clone();
        let last = over.last().map(|top| top.id);
        for (at, shown) in over.iter_mut().enumerate() {
            shown.middle = shown.middle.or(middle);
            let top = at + 2 == count;
            context.show_viewport_immediate(shown.id, shown.builder(), |ui, _| {
                shown.draw(ui, desk, !top);
                middle = place(ui.ctx()).or(middle);
                focused |= !top && ui.input(|input| input.viewport().focused == Some(true));
                let closed = ui.input(|input| {
                    input.viewport().close_requested()
                        || shown.window.dialog && input.key_pressed(Key::Escape)
                });
                if closed && !top {
                    ui.ctx().send_viewport_cmd(ViewportCommand::CancelClose);
                } else if closed {
                    shown.end(desk);
                    leave(desk.clone(), shown.serial);
                }
            });
        }
        // A press on a window below brings back the one that waits for an answer.
        if let (true, Some(top)) = (focused, last) {
            context.send_viewport_cmd_to(top, ViewportCommand::Focus);
        }
    }

    /// macOS ends the process after this when a person quits from the menu.
    fn on_exit(&mut self, _: Option<&eframe::glow::Context>) {
        if !self.closing {
            for shown in &mut self.shown {
                shown.end(&self.desk);
            }
            self.desk.quit(PATIENCE);
        }
    }
}

/// A window is closed. A script that is busy for too long after that ends.
fn leave(desk: Desk, serial: u64) {
    if let Some(pane) = desk.lock().pane(serial) {
        pane.gone = true;
    }
    thread::spawn(move || {
        if !desk.closed(serial, PATIENCE) {
            std::process::exit(0);
        }
    });
}

fn show(serial: u64, desk: &Desk) -> eframe::Result {
    let Some(mut first) = desk.lock().pane(serial).and_then(Shown::new) else {
        return Ok(());
    };
    first.id = ViewportId::ROOT;
    let options = eframe::NativeOptions {
        viewport: first.builder(),
        centered: true,
        ..Default::default()
    };
    let title = first.title.clone();
    let desk = desk.clone();
    eframe::run_native(
        &title,
        options,
        Box::new(move |creation| {
            let context = &creation.egui_ctx;
            context.set_fonts(fonts());
            // One to measure, one to put the elements in place, one to spare.
            context.options_mut(|options| {
                options.max_passes = NonZeroUsize::new(3).unwrap_or(NonZeroUsize::MIN);
            });
            desk.lock().context = Some(context.clone());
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
                shown: vec![first],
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
    let (sent, asked) = mpsc::sync_channel(1);
    let mut calls = Calls::new(desk.clone(), windows);
    thread::spawn(move || {
        let mut input = io::stdin().lock();
        while let Some(call) = wire::read(&mut input) {
            if sent.send(call).is_err() {
                break;
            }
        }
        // The script ended, and its window goes with it at once, also while a
        // call waits for an event.
        std::process::exit(0);
    });
    thread::spawn(move || {
        let mut output = io::stdout().lock();
        for call in asked {
            if calls.reply(&mut output, call).is_err() {
                break;
            }
        }
        std::process::exit(0);
    });
    for serial in opened {
        let failed = show(serial, &desk).is_err();
        desk.dark();
        if let Some(pane) = desk.lock().pane(serial) {
            pane.failed = failed;
        }
        if !desk.closed(serial, PATIENCE) {
            break;
        }
    }
}
