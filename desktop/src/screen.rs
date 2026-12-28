//! The windows on the screen. They belong to the first thread, as macOS wants it.
use crate::Program;
use eframe::egui::{
    self, IconData, Key, Pos2, Sense, Stroke, StrokeKind, Theme, Ui, Vec2, ViewportBuilder,
    ViewportCommand, ViewportId, vec2,
};
#[cfg(any(target_os = "macos", windows))]
use kscript_desktop::menu::{self, Does, Native};
use kscript_desktop::{
    desk::{Desk, PATIENCE, Pane},
    menu::Edit,
    note,
    style::{Look, System},
    tree::{Node, Scheme, Titlebar, Window},
    view::{Event, View, fonts},
};
use mundy::{Interest, Preferences, Subscription};
use std::{num::NonZeroUsize, sync::Arc, thread, time::Duration};

/// Shown for a program that has no icon of its own.
const ICON: &[u8] = include_bytes!("../assets/icon.png");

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
    /// What the Edit menu of the system asks of the field with the focus.
    edits: Vec<Edit>,
}

fn picture(bytes: &[u8]) -> Option<Arc<IconData>> {
    eframe::icon_data::from_png_bytes(bytes).ok().map(Arc::new)
}

fn event_of(edit: Edit) -> Option<ViewportCommand> {
    match edit {
        Edit::Cut => Some(ViewportCommand::RequestCut),
        Edit::Copy => Some(ViewportCommand::RequestCopy),
        Edit::Paste => Some(ViewportCommand::RequestPaste),
        Edit::Undo | Edit::Redo | Edit::All => None,
    }
}

impl Shown {
    fn new(pane: &mut Pane) -> Option<Self> {
        let window = pane.window.take()?;
        let icon = pane.icon.take();
        let mut view = View::default();
        view.answers = window.dialog;
        view.keys = true;
        view.bar = cfg!(not(target_os = "macos"));
        Some(Self {
            serial: pane.serial,
            id: ViewportId::from_hash_of(("kscript-window", pane.serial)),
            title: window.root.title().unwrap_or(&window.title).to_owned(),
            icon: icon.as_deref().and_then(picture),
            window,
            view,
            middle: None,
            fitted: None,
            edits: vec![],
        })
    }

    /// Every window of a packaged app has a way to what the app is and may do.
    fn belongs(&mut self, program: &Program) {
        let first = self.id == ViewportId::ROOT;
        if first || cfg!(target_os = "macos") {
            self.view.about = program.name().map(str::to_owned);
        }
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

    fn options(&self) -> eframe::NativeOptions {
        eframe::NativeOptions {
            viewport: self.builder(),
            centered: true,
            ..Default::default()
        }
    }

    /// Draws the window. `below` is one that has another on it.
    fn draw(&mut self, ui: &mut Ui, desk: &Desk, below: bool) {
        for edit in std::mem::take(&mut self.edits) {
            let (key, shift) = match edit {
                Edit::Undo => (Key::Z, false),
                Edit::Redo => (Key::Z, true),
                Edit::All => (Key::A, false),
                other => {
                    let command = event_of(other);
                    command
                        .into_iter()
                        .for_each(|command| ui.ctx().send_viewport_cmd(command));
                    continue;
                }
            };
            let modifiers = egui::Modifiers {
                shift,
                mac_cmd: true,
                ..egui::Modifiers::COMMAND
            };
            ui.input_mut(|input| {
                input.events.push(egui::Event::Key {
                    key,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers,
                });
            });
        }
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
    program: Arc<Program>,
    about: Option<About>,
    #[cfg(any(target_os = "macos", windows))]
    native: Native,
    /// Follows the accent colour of the system while the window is open.
    _accent: Subscription,
}

/// The window that says what a packaged app is and may do.
struct About {
    view: View,
    root: Node,
    height: f32,
}

impl About {
    fn new(program: &Program) -> Option<Self> {
        let root = Node::parse(&note::about(program.app.as_ref()?)).ok()?;
        Some(Self {
            view: View::default(),
            root,
            height: 160.0,
        })
    }

    /// Whether it stays open.
    fn show(
        &mut self,
        context: &egui::Context,
        program: &Program,
        accent: Option<egui::Color32>,
    ) -> bool {
        let mut viewport = ViewportBuilder::default()
            .with_title(program.name().unwrap_or_default())
            .with_inner_size([360.0, self.height])
            .with_resizable(false)
            .with_minimize_button(false)
            .with_maximize_button(false);
        if let Some(icon) = &program.icon {
            viewport = viewport.with_icon(icon.clone());
        }
        let id = ViewportId::from_hash_of("kscript-about");
        context.show_viewport_immediate(id, viewport, |ui, _| {
            let dark = ui.ctx().system_theme() == Some(Theme::Dark);
            let look = Look::new(System::here(), dark, accent, &Default::default());
            self.view.renew(ui, &mut self.root, &mut None);
            let pressed = self.view.show(ui, &look, &self.root);
            let pressed = pressed
                .iter()
                .any(|sent| matches!(sent.event, Event::Click { .. }));
            if let Some(content) = self.view.content
                && (content.y.ceil() - self.height).abs() > 1.0
                && !ui.ctx().will_discard()
            {
                self.height = content.y.ceil().clamp(80.0, 600.0);
                let size = vec2(360.0, self.height);
                ui.ctx().send_viewport_cmd(ViewportCommand::InnerSize(size));
            }
            let ended = |input: &egui::InputState| {
                input.viewport().close_requested() || input.key_pressed(Key::Escape)
            };
            !pressed && !ui.input(ended)
        })
    }
}

impl App {
    /// Does what was chosen in the menu bar of the system, and keeps that bar
    /// as the script draws it.
    #[cfg(any(target_os = "macos", windows))]
    fn menus(&mut self, context: &egui::Context) {
        let Self {
            shown,
            desk,
            native,
            ..
        } = self;
        let Some(top) = shown.len().checked_sub(1) else {
            return;
        };
        // The bar of macOS belongs to the window in front. One without menus,
        // such as a question, leaves those of the window below, which wait.
        let own = cfg!(target_os = "macos") && !menu::menus(&shown[top].window.root).is_empty();
        let at = if own { top } else { 0 };
        for does in native.chosen() {
            if let Does::Edit(edit) = does {
                shown[top].edits.push(edit);
                context.request_repaint_of(shown[top].id);
            } else if at == top || does == Does::About {
                let window = &mut shown[at];
                window.view.choose(&does);
                for event in window.view.end() {
                    window.tell(desk, event);
                }
            }
        }
        let window = &shown[at];
        #[cfg(windows)]
        if window.window.titlebar != Titlebar::System {
            // It has no edge to hang a bar on, so the window draws its own.
            return;
        }
        let bar = native.show(window.view.menus(&window.window.root), at != top);
        // The bar takes its room from the window.
        if cfg!(windows) && bar {
            let size = vec2(window.window.width, window.window.height);
            context.send_viewport_cmd(ViewportCommand::InnerSize(size));
        }
    }

    /// Opens and closes what the script asked for since the last frame.
    fn follow(&mut self) {
        let mut shared = self.desk.lock();
        self.shown.retain(|shown| {
            let first = shown.id == ViewportId::ROOT;
            first || shared.pane(shown.serial).is_some_and(|pane| !pane.gone)
        });
        for pane in &mut shared.panes {
            if !pane.gone
                && let Some(mut shown) = Shown::new(pane)
            {
                shown.belongs(&self.program);
                self.shown.push(shown);
            }
        }
    }
}

impl eframe::App for App {
    /// Runs before each frame, and also while the window is hidden.
    fn logic(&mut self, context: &egui::Context, _: &mut eframe::Frame) {
        self.follow();
        #[cfg(any(target_os = "macos", windows))]
        self.menus(context);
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
        let Self {
            shown,
            desk,
            about,
            program,
            ..
        } = self;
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
                    let program = program.clone();
                    leave(desk.clone(), shown.serial, PATIENCE, move || {
                        program.kill();
                        std::process::exit(0);
                    });
                }
            });
        }
        // A press on a window below brings back the one that waits for an answer.
        if let (true, Some(top)) = (focused, last) {
            context.send_viewport_cmd_to(top, ViewportCommand::Focus);
        }
        let mut asked = false;
        for one in shown.iter_mut() {
            asked |= std::mem::take(&mut one.view.asked);
        }
        if asked {
            let id = ViewportId::from_hash_of("kscript-about");
            context.send_viewport_cmd_to(id, ViewportCommand::Focus);
            if about.is_none() {
                *about = About::new(program);
            }
        }
        let accent = desk.lock().accent;
        about.take_if(|about| !about.show(&context, program, accent));
    }

    /// macOS ends the process after this when a person quits from the menu.
    fn on_exit(&mut self, _: Option<&eframe::glow::Context>) {
        if !self.closing {
            for shown in &mut self.shown {
                shown.end(&self.desk);
            }
            self.desk.quit(PATIENCE);
            self.program.last();
        }
    }
}

/// A window is closed. A script that is busy for too long after that ends.
fn leave(desk: Desk, serial: u64, patience: Duration, end: impl FnOnce() + Send + 'static) {
    if let Some(pane) = desk.lock().pane(serial) {
        pane.gone = true;
    }
    thread::spawn(move || {
        if !desk.closed(serial, patience) {
            end();
        }
    });
}

pub fn show(serial: u64, desk: &Desk, program: &Arc<Program>) -> eframe::Result {
    let Some(mut first) = desk.lock().pane(serial).and_then(Shown::new) else {
        return Ok(());
    };
    first.id = ViewportId::ROOT;
    first.belongs(program);
    first.icon = first
        .icon
        .or_else(|| program.icon.clone())
        .or_else(|| picture(ICON));
    // The first window of Windows has a real menu bar on its edge.
    first.view.bar &= !(cfg!(windows) && first.window.titlebar == Titlebar::System);
    let mut options = first.options();
    if let Some(app) = &program.app {
        // How a Linux desktop finds the launcher and its icon.
        options.viewport = options.viewport.with_app_id(&app.id);
    }
    #[cfg(target_os = "macos")]
    {
        use winit::platform::macos::{ActivationPolicy, EventLoopBuilderExtMacOS};
        // macOS has no taskbar entry for one window: without one, the program
        // stays out of the Dock and the task switcher.
        let listed = first.window.taskbar;
        options.event_loop_builder = Some(Box::new(move |builder| {
            builder.with_default_menu(false);
            if !listed {
                builder.with_activation_policy(ActivationPolicy::Accessory);
            }
        }));
    }
    let title = first.title.clone();
    let desk = desk.clone();
    let program = program.clone();
    eframe::run_native(
        &title.clone(),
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
            #[cfg(any(target_os = "macos", windows))]
            let native = {
                let wake = context.clone();
                let name = program.name().unwrap_or(&title).to_owned();
                Native::new(name, handle(creation), move || wake.request_repaint())
            };
            Ok(Box::new(App {
                shown: vec![first],
                desk,
                closing: false,
                program,
                about: None,
                #[cfg(any(target_os = "macos", windows))]
                native,
                _accent: accent,
            }))
        }),
    )
}

/// The window the menu bar hangs on. macOS has one bar for the program.
#[cfg(target_os = "macos")]
fn handle(_: &eframe::CreationContext) -> isize {
    0
}

#[cfg(windows)]
fn handle(creation: &eframe::CreationContext) -> isize {
    use raw_window_handle::{HasWindowHandle, RawWindowHandle};
    match creation.window_handle().map(|handle| handle.as_raw()) {
        Ok(RawWindowHandle::Win32(window)) => window.hwnd.get(),
        _ => 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use kscript_desktop::{desk::Calls, wire::Asked};

    fn shown(window: &str) -> Shown {
        let desk = Desk::default();
        let (windows, opened) = std::sync::mpsc::channel();
        let fields = ["window.open", window].map(str::to_owned).to_vec();
        let asked = Asked { fields, data: None };
        let mut calls = Calls::new(desk.clone(), windows);
        calls.reply(&mut vec![], asked).unwrap();
        let serial = opened.recv().unwrap();
        let shown = desk.lock().pane(serial).and_then(Shown::new);
        shown.unwrap()
    }

    #[test]
    fn a_window_is_what_the_script_asked_for() {
        let plain = shown("{}").builder();
        assert_eq!(plain.taskbar, Some(true));
        assert_eq!(plain.decorations, None);
        assert_eq!(plain.min_inner_size, None);
        let asked = shown(
            r#"{"title":"Notes","width":400,"height":90,"minWidth":300,"maxHeight":500,
            "resizable":false,"minimizable":false,"maximizable":false,"taskbar":false}"#,
        );
        let asked = asked.builder();
        assert_eq!(asked.title.as_deref(), Some("Notes"));
        assert_eq!(asked.inner_size, Some(vec2(400.0, 90.0)));
        assert_eq!(asked.min_inner_size, Some(vec2(300.0, 1.0)));
        assert_eq!(asked.max_inner_size, Some(vec2(f32::INFINITY, 500.0)));
        let off = Some(false);
        assert_eq!(asked.resizable, off);
        assert_eq!(asked.minimize_button, off);
        assert_eq!(asked.maximize_button, off);
        assert_eq!(asked.taskbar, off);
    }

    #[test]
    fn a_border_stays_without_a_title_bar_where_the_system_can() {
        let none = shown(r#"{"titlebar":"none"}"#).builder();
        assert_eq!(none.decorations, Some(false));
        let border = shown(r#"{"titlebar":"border"}"#).builder();
        if cfg!(target_os = "macos") {
            assert_eq!(border.decorations, None);
            assert_eq!(border.title_shown, Some(false));
            assert_eq!(border.titlebar_buttons_shown, Some(false));
        } else {
            assert_eq!(border.decorations, Some(false));
        }
    }

    /// The script of an app is a process of its own, which goes on without the
    /// window program when nobody ends it.
    #[cfg(unix)]
    #[test]
    fn a_script_that_never_ends_goes_with_its_closed_window() {
        let desk = Desk::default();
        let mut script = std::process::Command::new("/bin/sleep");
        let program = Arc::new(Program::default());
        *program.script.lock().unwrap() = Some(script.arg("60").spawn().unwrap());
        let (windows, _opened) = std::sync::mpsc::channel();
        let fields = ["window.open", "{}"].map(str::to_owned).to_vec();
        let mut calls = Calls::new(desk.clone(), windows);
        calls
            .reply(&mut vec![], Asked { fields, data: None })
            .unwrap();
        let serial = desk.lock().panes[0].serial;
        let (ended, end) = std::sync::mpsc::channel();
        let shared = program.clone();
        leave(desk, serial, Duration::from_millis(20), move || {
            shared.kill();
            ended.send(()).unwrap();
        });
        end.recv_timeout(Duration::from_secs(20)).unwrap();
        assert!(program.script.lock().unwrap().is_none());
    }

    #[test]
    fn the_first_window_opens_in_the_middle_and_the_next_over_it() {
        let mut one = shown(r#"{"width":200,"height":100}"#);
        assert!(one.options().centered);
        assert_eq!(one.builder().position, None);
        one.middle = Some(Pos2::new(500.0, 400.0));
        assert_eq!(one.builder().position, Some(Pos2::new(400.0, 350.0)));
    }
}
