//! The menus of a window. They stand in the drawing and draw nothing there. On
//! macOS they are the menu bar of the screen, on Windows that of the window, and
//! elsewhere `View` draws a bar at the top.
use crate::{
    tree::{Kind, Node},
    view::Step,
};
use eframe::egui::{Key, Modifiers};
#[cfg(any(target_os = "macos", windows))]
pub use native::Native;

/// Keys that choose an item, such as `mod+shift+n`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Keys {
    /// The command key of macOS, and the control key elsewhere.
    command: bool,
    shift: bool,
    alt: bool,
    key: Key,
}

/// What these do in every text field, and ends the program on macOS.
const TAKEN: [&str; 9] = [
    "mod+a",
    "mod+c",
    "mod+h",
    "mod+q",
    "mod+v",
    "mod+x",
    "mod+y",
    "mod+z",
    "mod+shift+z",
];

/// As a script writes a key, and as egui names it.
const NAMED: [(&str, Key); 22] = [
    ("enter", Key::Enter),
    ("escape", Key::Escape),
    ("space", Key::Space),
    ("tab", Key::Tab),
    ("backspace", Key::Backspace),
    ("delete", Key::Delete),
    ("insert", Key::Insert),
    ("home", Key::Home),
    ("end", Key::End),
    ("pageup", Key::PageUp),
    ("pagedown", Key::PageDown),
    ("up", Key::ArrowUp),
    ("down", Key::ArrowDown),
    ("left", Key::ArrowLeft),
    ("right", Key::ArrowRight),
    ("comma", Key::Comma),
    ("period", Key::Period),
    ("minus", Key::Minus),
    ("plus", Key::Plus),
    ("slash", Key::Slash),
    ("[", Key::OpenBracket),
    ("]", Key::CloseBracket),
];

impl Keys {
    fn read(text: &str) -> Option<Self> {
        let mut parts: Vec<&str> = text.split('+').collect();
        let name = parts.pop()?;
        let letter =
            name.len() == 1 && name.bytes().all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9'));
        let function = name.strip_prefix('f').and_then(|n| n.parse::<u8>().ok());
        let key = if letter || function.is_some_and(|n| (1..=12).contains(&n)) {
            Key::from_name(&name.to_uppercase())?
        } else {
            NAMED.iter().find(|(known, _)| *known == name)?.1
        };
        let mut keys = Self {
            command: false,
            shift: false,
            alt: false,
            key,
        };
        for part in parts {
            let held = match part {
                "mod" => &mut keys.command,
                "shift" => &mut keys.shift,
                "alt" => &mut keys.alt,
                _ => return None,
            };
            if std::mem::replace(held, true) {
                return None;
            }
        }
        // Without them it would be a letter that a person types.
        (keys.command || keys.alt || function.is_some()).then_some(keys)
    }

    /// The keys, or the code that says why not.
    pub(crate) fn parse(text: &str) -> Result<Self, String> {
        let keys = Self::read(text).ok_or_else(|| coded("keys", text))?;
        let taken = TAKEN.iter().any(|taken| Self::read(taken) == Some(keys));
        if taken {
            return Err(coded("edits", text));
        }
        Ok(keys)
    }

    pub(crate) fn modifiers(self) -> Modifiers {
        Modifiers {
            alt: self.alt,
            shift: self.shift,
            ..if self.command {
                Modifiers::COMMAND
            } else {
                Modifiers::NONE
            }
        }
    }

    pub(crate) fn key(self) -> Key {
        self.key
    }

    /// As it stands beside the item in a menu that the window draws.
    pub(crate) fn label(self) -> String {
        let mut text = String::new();
        for (held, name) in [
            (self.command, "Ctrl+"),
            (self.alt, "Alt+"),
            (self.shift, "Shift+"),
        ] {
            if held {
                text += name;
            }
        }
        text + self.key.symbol_or_name()
    }
}

/// A code has letters, digits, `_` and `-` only, and the script puts back the +.
pub(crate) fn coded(code: &str, keys: &str) -> String {
    let plain = |c: char| c.is_ascii_alphanumeric() || c == '+';
    let keys: String = keys.chars().filter(|c| plain(*c)).take(40).collect();
    format!("{code}-{}", keys.replace('+', "_"))
}

/// What the Edit menu of macOS does in the window that has the focus.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Edit {
    Undo,
    Redo,
    Cut,
    Copy,
    Paste,
    All,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Does {
    Menu(Vec<Entry>),
    Line,
    /// Tells the script. The steps lead to the item in the drawing.
    Click(Vec<Step>),
    /// Shows what a packaged app is and may do.
    About,
    Edit(Edit),
}

#[derive(Clone, Debug, PartialEq)]
pub struct Entry {
    pub text: String,
    pub keys: Option<Keys>,
    pub disabled: bool,
    /// Its items stand in the menu macOS names after the program.
    pub app: bool,
    pub does: Does,
}

impl Entry {
    pub fn new(text: impl Into<String>, does: Does) -> Self {
        Self {
            text: text.into(),
            keys: None,
            disabled: false,
            app: false,
            does,
        }
    }

    pub(crate) fn inner(&self) -> &[Entry] {
        match &self.does {
            Does::Menu(inner) => inner,
            _ => &[],
        }
    }

    /// Whether a person sees the same. The steps to an item can still differ.
    pub fn looks_like(&self, other: &Self) -> bool {
        let same = match (&self.does, &other.does) {
            (Does::Menu(ours), Does::Menu(theirs)) => alike(ours, theirs),
            (Does::Click(_), Does::Click(_)) => true,
            (ours, theirs) => ours == theirs,
        };
        same && self.text == other.text
            && (self.keys, self.disabled, self.app) == (other.keys, other.disabled, other.app)
    }
}

pub fn alike(ours: &[Entry], theirs: &[Entry]) -> bool {
    let pairs = ours.iter().zip(theirs);
    ours.len() == theirs.len() && pairs.into_iter().all(|(a, b)| a.looks_like(b))
}

/// The menus of a drawing, from left to right.
pub fn menus(root: &Node) -> Vec<Entry> {
    let mut found = vec![];
    collect(root, vec![Step::to(root, 0, 1)], &mut found);
    found
}

fn collect(node: &Node, path: Vec<Step>, found: &mut Vec<Entry>) {
    if matches!(node.kind, Kind::Menu | Kind::Item | Kind::Line) {
        found.push(entry(node, path));
        return;
    }
    for (path, child) in steps(node, &path) {
        collect(child, path, found);
    }
}

fn steps<'a>(node: &'a Node, path: &[Step]) -> impl Iterator<Item = (Vec<Step>, &'a Node)> {
    let of = node.count.max(node.children.len());
    let children = node.children.iter().enumerate();
    children.map(move |(at, child)| {
        let step = Step::to(child, at + node.from, of);
        ([path, &[step]].concat(), child)
    })
}

fn entry(node: &Node, path: Vec<Step>) -> Entry {
    let does = match node.kind {
        Kind::Menu => {
            let inner = steps(node, &path);
            Does::Menu(inner.map(|(path, child)| entry(child, path)).collect())
        }
        Kind::Line => Does::Line,
        _ => Does::Click(path),
    };
    Entry {
        // Checked when the drawing came.
        keys: node.keys.as_deref().and_then(|keys| Keys::parse(keys).ok()),
        disabled: node.disabled,
        app: node.app,
        ..Entry::new(node.text.clone(), does)
    }
}

/// Puts items into the menu of that name, or into a new one at the end.
pub fn into_menu(menus: &mut Vec<Entry>, name: &str, more: Vec<Entry>) {
    let known = menus.iter_mut().find(|menu| menu.text == name && !menu.app);
    if let Some(Does::Menu(inner)) = known.map(|menu| &mut menu.does) {
        if !inner.is_empty() {
            inner.push(Entry::new("", Does::Line));
        }
        inner.extend(more);
    } else {
        menus.push(Entry::new(name, Does::Menu(more)));
    }
}

/// The entry of these keys, unless something on the way to it is switched off.
pub(crate) fn pressed(menus: &[Entry], hit: &impl Fn(Keys) -> bool) -> Option<Entry> {
    let open = menus.iter().filter(|entry| !entry.disabled);
    open.into_iter().find_map(|entry| match &entry.does {
        Does::Menu(inner) => pressed(inner, hit),
        _ => entry.keys.is_some_and(hit).then(|| entry.clone()),
    })
}

#[cfg(any(target_os = "macos", windows))]
mod native {
    use super::*;
    #[cfg(windows)]
    use muda::MenuTheme;
    use muda::{
        IsMenuItem, Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu,
        accelerator::KeyAccelerator,
    };
    use std::sync::{Arc, Mutex};

    /// The menu bar of the system. It lives on the first thread.
    pub struct Native {
        /// Attached to the window on Windows, and to the program on macOS.
        bar: Option<Menu>,
        shown: Vec<Entry>,
        off: bool,
        #[cfg_attr(target_os = "macos", allow(dead_code))]
        window: isize,
        #[cfg_attr(windows, allow(dead_code))]
        name: String,
        chosen: Arc<Mutex<Vec<String>>>,
    }

    type Made = Box<dyn IsMenuItem>;

    impl Native {
        /// `wake` is called when a person chose something.
        pub fn new(name: String, window: isize, wake: impl Fn() + Send + Sync + 'static) -> Self {
            let chosen = Arc::new(Mutex::new(vec![]));
            let queue = chosen.clone();
            MenuEvent::set_event_handler(Some(Arc::new(move |event: MenuEvent| {
                if let Ok(mut queue) = queue.lock() {
                    queue.push(event.id.0);
                }
                wake();
            })));
            let mut native = Self {
                bar: None,
                shown: vec![],
                off: false,
                window,
                name,
                chosen,
            };
            native.build();
            native
        }

        /// What was chosen since the last time, in the menus as they were.
        pub fn chosen(&mut self) -> Vec<Does> {
            let ids = self.chosen.lock().map(|mut ids| std::mem::take(&mut *ids));
            let find = |id: String| {
                let mut entries = &self.shown[..];
                let mut found = None;
                for at in id.split('.') {
                    let entry = entries.get(at.parse::<usize>().ok()?)?;
                    entries = entry.inner();
                    found = Some(entry.does.clone());
                }
                found
            };
            ids.unwrap_or_default()
                .into_iter()
                .filter_map(find)
                .collect()
        }

        /// Shows other menus. With `off` a window stands on this one, and its
        /// items wait like its buttons do. True when a bar came or went.
        pub fn show(&mut self, mut menus: Vec<Entry>, off: bool) -> bool {
            if cfg!(target_os = "macos") {
                edits(&mut menus);
            }
            let same = off == self.off && alike(&menus, &self.shown);
            let empty = menus.is_empty();
            let changed = empty != self.shown.is_empty();
            self.shown = menus;
            if !same {
                self.off = off;
                self.build();
            }
            changed
        }

        fn build(&mut self) {
            let bar = Menu::new();
            // Adding a new item to a new menu cannot fail.
            let mut own: Vec<Made> = vec![];
            for (at, entry) in self.shown.iter().enumerate() {
                if cfg!(target_os = "macos") && entry.app {
                    if !own.is_empty() {
                        own.push(Box::new(PredefinedMenuItem::separator()));
                    }
                    own.extend(self.items(entry.inner(), &at.to_string()));
                }
            }
            #[cfg(target_os = "macos")]
            let _ = bar.append(&*self.program(own));
            #[cfg(windows)]
            drop(own);
            for (at, entry) in self.shown.iter().enumerate() {
                if !(cfg!(target_os = "macos") && entry.app) {
                    let made = self.item(entry, at.to_string());
                    let _ = bar.append(&*made);
                }
            }
            self.attach(bar);
        }

        fn items(&self, entries: &[Entry], above: &str) -> Vec<Made> {
            let item = |(at, entry)| self.item(entry, format!("{above}.{at}"));
            entries.iter().enumerate().map(item).collect()
        }

        fn item(&self, entry: &Entry, id: String) -> Made {
            let on = !entry.disabled && (!self.off || matches!(entry.does, Does::Edit(_)));
            // One & marks the letter that opens a menu, on Windows.
            let text = entry.text.replace('&', "&&");
            match &entry.does {
                Does::Menu(inner) => {
                    let menu = Submenu::with_id(id.clone(), text, !entry.disabled);
                    for made in self.items(inner, &id) {
                        let _ = menu.append(&*made);
                    }
                    Box::new(menu)
                }
                Does::Line => Box::new(PredefinedMenuItem::separator()),
                does => {
                    let edit = match does {
                        Does::Edit(edit) => Some(edit.keys()),
                        _ => None,
                    };
                    let keys = entry.keys.map(accelerator);
                    let keys = keys.or(edit.map(str::to_owned));
                    let keys = keys.and_then(|keys| keys.parse::<KeyAccelerator>().ok());
                    let item = MenuItem::with_id(id, text, on, None);
                    let _ = item.set_key_accelerator(keys);
                    Box::new(item)
                }
            }
        }

        /// The menu macOS names after the program.
        #[cfg(target_os = "macos")]
        fn program(&self, own: Vec<Made>) -> Made {
            let menu = Submenu::new(&self.name, true);
            let line = || Box::new(PredefinedMenuItem::separator()) as Made;
            let named = |word: &str| format!("{word} {}", self.name);
            let mut all = own;
            if !all.is_empty() {
                all.push(line());
            }
            all.extend([
                Box::new(PredefinedMenuItem::services(None)) as Made,
                line(),
                Box::new(PredefinedMenuItem::hide(Some(&named("Hide")))),
                Box::new(PredefinedMenuItem::hide_others(None)),
                Box::new(PredefinedMenuItem::show_all(None)),
                line(),
                Box::new(PredefinedMenuItem::quit(Some(&named("Quit")))),
            ]);
            for item in &all {
                let _ = menu.append(&**item);
            }
            Box::new(menu)
        }

        #[cfg(target_os = "macos")]
        fn attach(&mut self, bar: Menu) {
            let known = bar.items().into_iter().find_map(|menu| {
                let menu = menu.as_submenu()?.clone();
                (menu.text() == "Window").then_some(menu)
            });
            let window = known.unwrap_or_else(|| {
                let menu = Submenu::new("Window", true);
                let _ = bar.append(&menu);
                menu
            });
            if !window.items().is_empty() {
                let _ = window.append(&PredefinedMenuItem::separator());
            }
            let _ = window.append_items(&[
                &PredefinedMenuItem::minimize(None),
                &PredefinedMenuItem::maximize(Some("Zoom")),
                &PredefinedMenuItem::fullscreen(None),
                &PredefinedMenuItem::separator(),
                &PredefinedMenuItem::close_window(None),
            ]);
            bar.init_for_nsapp();
            window.set_as_windows_menu_for_nsapp();
            self.bar = Some(bar);
        }

        /// A window without menus has no bar.
        #[cfg(windows)]
        #[allow(unsafe_code)]
        fn attach(&mut self, bar: Menu) {
            // SAFETY: the window is the root one of this event loop. It is there
            // until the loop ends, and `Native` goes before that with the App.
            unsafe {
                if let Some(old) = self.bar.take() {
                    let _ = old.remove_for_hwnd(self.window);
                }
                if !self.shown.is_empty() {
                    // Dark where the person has chosen dark apps.
                    let _ = bar.init_for_hwnd_with_theme(self.window, MenuTheme::Auto);
                    self.bar = Some(bar);
                }
            }
        }
    }

    fn accelerator(keys: Keys) -> String {
        let name = keys.key.name();
        let held = [
            (keys.command, "cmdorctrl+"),
            (keys.alt, "alt+"),
            (keys.shift, "shift+"),
        ];
        let mut text: String = held
            .iter()
            .filter(|(on, _)| *on)
            .map(|(_, name)| *name)
            .collect();
        text += &match keys.key {
            Key::Comma => ",".into(),
            Key::Period => ".".into(),
            Key::Minus => "-".into(),
            Key::Plus => "Plus".into(),
            Key::Slash => "/".into(),
            Key::OpenBracket => "[".into(),
            Key::CloseBracket => "]".into(),
            Key::ArrowUp => "ArrowUp".into(),
            Key::ArrowDown => "ArrowDown".into(),
            Key::ArrowLeft => "ArrowLeft".into(),
            Key::ArrowRight => "ArrowRight".into(),
            _ => name.to_lowercase(),
        };
        text
    }

    impl Edit {
        fn keys(self) -> &'static str {
            match self {
                Self::Undo => "cmd+z",
                Self::Redo => "cmd+shift+z",
                Self::Cut => "cmd+x",
                Self::Copy => "cmd+c",
                Self::Paste => "cmd+v",
                Self::All => "cmd+a",
            }
        }
    }

    /// The menu bar takes these keys before the window can see them, so the menu
    /// hands them on.
    fn edits(menus: &mut Vec<Entry>) {
        let line = || Entry::new("", Does::Line);
        let edit = |text: &str, edit| Entry::new(text, Does::Edit(edit));
        let all = vec![
            edit("Undo", Edit::Undo),
            edit("Redo", Edit::Redo),
            line(),
            edit("Cut", Edit::Cut),
            edit("Copy", Edit::Copy),
            edit("Paste", Edit::Paste),
            line(),
            edit("Select All", Edit::All),
        ];
        let there = menus.iter().any(|menu| menu.text == "Edit" && !menu.app);
        into_menu(menus, "Edit", all);
        if !there && let Some(menu) = menus.pop() {
            // After File, as in every other program.
            let file = menus.iter().position(|menu| menu.text == "File");
            menus.insert(file.map_or(0, |at| at + 1), menu);
        }
    }
}

#[test]
fn keys_are_read_or_refused_by_name() {
    let read = |text: &str| Keys::parse(text).map(|keys| keys.label());
    assert_eq!(read("mod+shift+n").unwrap(), "Ctrl+Shift+N");
    assert_eq!(read("shift+mod+n"), read("mod+shift+n"));
    assert!(read("f5").is_ok() && read("alt+left").is_ok() && read("mod+1").is_ok());
    for wrong in [
        "n",
        "shift+n",
        "mod",
        "mod+",
        "",
        "mod+mod+n",
        "super+n",
        "mod+ab",
        "f13",
        "delete",
    ] {
        assert!(read(wrong).unwrap_err().starts_with("keys-"), "{wrong}");
    }
    for taken in TAKEN {
        assert!(read(taken).unwrap_err().starts_with("edits-"), "{taken}");
    }
    let code = read("mod+ö-{x}").unwrap_err();
    assert!(
        code.bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
    );
}
