//! `kscript build --app`: puts a script's program and this one into something a
//! person opens with a double click. The host hands over the settings as they
//! stand in `kscript.json`, and all that is wrong with them is said here.
mod held;
mod icon;
#[cfg(windows)]
#[allow(unsafe_code)]
mod links;
mod pe;
pub mod sign;

use crate::app::{self, App, Digests, Folder, Rights, Tool};
use held::{Place, Stop};
use serde::Deserialize;
use std::{
    collections::BTreeSet,
    fs, io,
    path::{Path, PathBuf},
};

/// Everything in the `files` of an app together.
const FILES: u64 = 512 * 1024 * 1024;
const ICON: u64 = 8 * 1024 * 1024;

#[cfg(test)]
thread_local! {
    /// What a test does when a folder of "files" has been listed.
    static LISTED: std::cell::Cell<fn(&Path)> = const { std::cell::Cell::new(|_| {}) };
    /// What a test does while a file of "files" is open, before it is read.
    static OPEN: std::cell::Cell<fn(&Path)> = const { std::cell::Cell::new(|_| {}) };
}
const DEFAULT_ICON: &[u8] = include_bytes!("../assets/icon.png");

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Target {
    pub name: &'static str,
    /// As in `app::SYSTEM`.
    pub system: &'static str,
}

const fn target(name: &'static str, system: &'static str) -> Target {
    Target { name, system }
}

pub const TARGETS: [Target; 6] = [
    target("macos-arm64", "macos"),
    target("macos-x64", "macos"),
    target("windows-x64", "windows"),
    target("windows-arm64", "windows"),
    target("linux-x64", "linux"),
    target("linux-arm64", "linux"),
];

/// What the host asks for. The programs are those of the target.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Asked {
    /// The `app` of `kscript.json`, which can be left out.
    pub app: Option<serde_json::Value>,
    /// The folder of the project, and the script in it.
    pub root: PathBuf,
    pub main: PathBuf,
    pub out: PathBuf,
    pub target: String,
    pub program: PathBuf,
    pub window: PathBuf,
    pub service: Option<PathBuf>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Written {
    name: Option<String>,
    version: Option<String>,
    id: Option<String>,
    icon: Option<String>,
    files: Vec<String>,
    rights: Rights,
}

/// Where the app is, and what to tell the person who built it.
#[derive(Debug, PartialEq)]
pub struct Packed {
    pub path: PathBuf,
    pub said: Vec<String>,
    /// The file of `rights.service` that the app carries, by its name.
    pub carried: Option<String>,
}

type Result<T> = std::result::Result<T, String>;

const NAMES: &str = "\"app\" takes name, version, id, icon, files and rights";
const RIGHTS: &str = "\"rights\" takes read, write, edit, exec, env, connect and service, such as { \"read\": \"data\", \"edit\": \"data\" }";

/// Says which setting is wrong and shows a right one.
fn settings(given: Option<serde_json::Value>) -> Result<Written> {
    let Some(value) = given else {
        return Ok(Written::default());
    };
    let map = value
        .as_object()
        .ok_or_else(|| format!("{NAMES}, in braces, such as {{ \"name\": \"Notes\" }}"))?;
    for (name, value) in map {
        let one = |value: serde_json::Value| {
            let mut only = serde_json::Map::new();
            only.insert(name.clone(), value);
            serde_json::from_value::<Written>(only.into())
        };
        let right = match name.as_str() {
            "name" => "\"name\": \"Notes\"",
            "version" => "\"version\": \"1.0.0\"",
            "id" => "\"id\": \"uk.co.example.notes\"",
            "icon" => "\"icon\": \"notes.png\"",
            "files" => "\"files\": [\"templates\"]",
            "rights" => {
                if let Err(error) = one(value.clone()) {
                    return Err(format!(
                        "{RIGHTS}. This one is wrong: {error}. A folder is data, documents, downloads, desktop, pictures or home"
                    ));
                }
                continue;
            }
            _ => return Err(format!("There is no app setting \"{name}\". {NAMES}")),
        };
        if one(value.clone()).is_err() {
            return Err(format!("\"{name}\" in \"app\" is written {right}"));
        }
    }
    serde_json::from_value(value).map_err(|error| error.to_string())
}

/// The file's name as words: `life-lab.kscript` is Life Lab.
fn words(main: &Path) -> String {
    let stem = main.file_stem().unwrap_or_default().to_string_lossy();
    let parts = stem
        .split(['-', '_', '.', ' '])
        .filter(|part| !part.is_empty());
    let parts = parts.map(|part| {
        let mut letters = part.chars();
        let first = letters.next().map(|c| c.to_uppercase().to_string());
        first.unwrap_or_default() + letters.as_str()
    });
    parts.collect::<Vec<_>>().join(" ")
}

/// Marks that let text read another way than it is.
fn turns(c: char) -> bool {
    matches!(c, '\u{061C}' | '\u{200E}' | '\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}')
}

/// Whether Windows takes the name for a device.
fn device(name: &str) -> bool {
    let first = name.split('.').next().unwrap_or_default();
    let first = first.trim_end().to_ascii_lowercase();
    matches!(first.as_str(), "con" | "prn" | "aux" | "nul")
        || first.len() == 4
            && (first.starts_with("com") || first.starts_with("lpt"))
            && first.ends_with(|c: char| c.is_ascii_digit())
}

/// The name is that of a file on each system, and stands in a launcher.
fn named(name: &str) -> Result<()> {
    let fault = |why: &str| {
        Err(format!(
            "The name \"{name}\" {why}. Write one such as \"name\": \"Notes\""
        ))
    };
    // A file name has up to 255 bytes, and here with an ending.
    if name.is_empty() || name.chars().count() > 64 || name.len() > 200 {
        return fault("needs 1 to 64 characters, and up to 200 bytes");
    }
    let odd = |c: char| {
        c.is_control()
            || matches!(
                c,
                '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|' | '`' | '$' | '%'
            )
            || turns(c)
            // No XML file can hold them, such as the one of macOS.
            || matches!(c, '\u{FFFE}' | '\u{FFFF}')
    };
    if name.chars().any(odd) || name.starts_with(['.', ' ', '-']) || name.ends_with(['.', ' ']) {
        return fault("cannot be the name of a file on every system");
    }
    // What stands beside the program has these names.
    let ours = |own: &&str| name.eq_ignore_ascii_case(own);
    if device(name) || ["app", "program", "service"].iter().any(ours) {
        return fault("is taken by the system or by KScript");
    }
    Ok(())
}

fn versioned(version: &str) -> Result<()> {
    let parts: Vec<_> = version.split('.').collect();
    let number = |part: &&str| part.parse::<u16>().is_ok_and(|n| n.to_string() == **part);
    if parts.len() == 3 && parts.iter().all(number) {
        return Ok(());
    }
    Err(format!(
        "The version \"{version}\" needs three numbers, such as \"version\": \"1.2.0\""
    ))
}

fn identified(id: &str) -> Result<()> {
    let part = |part: &str| {
        !part.is_empty()
            && part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
            && !part.starts_with('-')
            && !part.ends_with('-')
    };
    if id.len() <= 128 && id.contains('.') && id.split('.').all(part) && !device(id) {
        return Ok(());
    }
    Err(format!(
        "The id \"{id}\" needs letters, digits and dashes with dots between, such as \"id\": \"uk.co.example.notes\""
    ))
}

fn slug(name: &str) -> String {
    let mut out = String::new();
    for c in name.chars() {
        if c.is_ascii_alphanumeric() {
            out.push(c.to_ascii_lowercase());
        } else if !out.is_empty() && !out.ends_with('-') {
            out.push('-');
        }
    }
    out.trim_end_matches('-').into()
}

/// A path of the project, which leads nowhere else.
fn inside(root: &Path, given: &str, setting: &str) -> Result<PathBuf> {
    if !app::plain(given) {
        return Err(format!(
            "\"{setting}\" names a file of this project by its path from kscript.json, and \"{given}\" is none"
        ));
    }
    let mut at = root.to_owned();
    for part in Path::new(given).components() {
        at.push(part);
        let meta = fs::symlink_metadata(&at)
            .map_err(|_| format!("There is no {given}, which \"{setting}\" in \"app\" names"))?;
        if meta.is_symlink() {
            return Err(format!(
                "{given} is a link. Put the file itself into the project"
            ));
        }
    }
    Ok(at)
}

fn sound(rights: &Rights, target: Target) -> Result<()> {
    if let (Some(read), Some(edit)) = (rights.read, rights.edit)
        && read != edit
    {
        return Err("\"read\" and \"edit\" name one folder, as a file has the same path for both, such as { \"read\": \"data\", \"edit\": \"data\" }".into());
    }
    if let (Some(write), Some(edit)) = (rights.write, rights.edit)
        && write != edit
    {
        return Err("\"write\" and \"edit\" name one folder. \"edit\" can also make new files, so leave out \"write\"".into());
    }
    if let Some(tool) = &rights.exec {
        let example = "{ \"macos\": \"/usr/bin/say\", \"linux\": \"/usr/bin/espeak\" }";
        let known = match tool {
            Tool::Everywhere(_) => true,
            Tool::Each(all) => all
                .keys()
                .all(|system| matches!(system.as_str(), "macos" | "windows" | "linux")),
        };
        let path = tool.on(target.system);
        let whole = path.is_some_and(|path| {
            let drive = path.as_bytes();
            let windows = drive.len() > 3
                && drive[0].is_ascii_alphabetic()
                && drive[1] == b':'
                && matches!(drive[2], b'\\' | b'/');
            let absolute = if target.system == "windows" {
                windows
            } else {
                path.starts_with('/')
            };
            absolute
                && !path.split(['/', '\\']).any(|part| part == "..")
                && !path.chars().any(|c| c.is_control() || turns(c))
        });
        if !known || !whole {
            return Err(format!(
                "\"exec\" is the whole path of one program on {}, or one for each system: {example}",
                target.system
            ));
        }
        if rights.edit == Some(Folder::Home) {
            return Err("An app that may change your whole home folder cannot start programs: it could change them. Name a smaller folder for \"edit\"".into());
        }
    }
    let variable = |name: &String| {
        !name.is_empty()
            && name.len() <= 128
            && !name.starts_with(|c: char| c.is_ascii_digit())
            && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
    };
    if rights.env.len() > 32 || !rights.env.iter().all(variable) {
        return Err(
            "\"env\" is a list of names of environment variables, such as [\"LANG\"]".into(),
        );
    }
    if let Some(address) = &rights.connect
        && address.parse::<std::net::SocketAddr>().is_err()
    {
        return Err("\"connect\" is one address with its port, such as \"127.0.0.1:6379\"".into());
    }
    if rights.service.is_some() && rights.edit == Some(Folder::Home) {
        return Err("An app that may change your whole home folder cannot have services: it could change them. Name a smaller folder for \"edit\"".into());
    }
    Ok(())
}

/// Whether text in the settings can be the way into a database.
fn secret(value: &serde_json::Value) -> bool {
    match value {
        serde_json::Value::String(text) => {
            text.split_once("://")
                .is_some_and(|(_, rest)| rest.contains('@'))
                || text.to_ascii_lowercase().contains("password=")
        }
        serde_json::Value::Array(all) => all.iter().any(secret),
        serde_json::Value::Object(all) => all.iter().any(|(name, value)| {
            let name = name.to_ascii_lowercase();
            let kept = ["password", "secret", "token", "apikey", "api_key"]
                .iter()
                .any(|word| name.contains(word));
            kept && value.as_str().is_some_and(|text| !text.is_empty()) || secret(value)
        }),
        _ => false,
    }
}

// One rule with `build.files` of kscript-lang (src/built_files.rs there): no
// settings file, no hidden file and no file with a second name goes to other
// people. tests/app_files.py compares the two.

/// `.env`, `.env.NAME`, `NAME.env`, `.envrc` and the copies that editors and
/// people make of them, such as `.envbak`. `.env.example` only shows the names,
/// and as a hidden file stays out. The text is that of the compiler.
fn private(name: &str) -> bool {
    let name = name.to_ascii_lowercase();
    let name = name
        .trim_start_matches('#')
        .trim_end_matches(['#', '~', '.', ' ']);
    let env = |part: &str| {
        let more = part.strip_prefix("env");
        let more = more.map(|more| more.strip_prefix("rc").unwrap_or(more));
        // No word, or one for a copy: `environment` and `envoy` are others.
        more.is_some_and(|more| {
            let word = more.split(|c: char| !c.is_alphabetic()).next();
            matches!(
                word.unwrap_or_default(),
                "" | "bak" | "backup" | "old" | "orig" | "copy" | "save" | "swp" | "tmp"
            )
        })
    };
    name != ".env.example" && name.split('.').skip(1).any(env)
}

/// How the Finder shows a folder: it stays out, and is not worth a word.
const FINDER: &str = ".DS_Store";

/// No name that could mean another file, as `build.files` takes it. The text is
/// that of the compiler.
fn local_path(path: &str) -> bool {
    path.len() <= 1024
        && path.split('/').all(|part| {
            !part.is_empty()
                && !part.ends_with(['.', ' '])
                && !part.contains([':', '\\'])
                && !part.chars().any(char::is_control)
        })
}

fn withheld(name: &str) -> String {
    format!(
        "{name} holds settings that are not for other people. Everybody who gets the app can read its files, so it does not go into one"
    )
}

fn unnamed(name: &str) -> String {
    format!(
        "{name} is not a name inside the project, such as data/rates.csv, so it cannot go into an app"
    )
}

/// A name of "files", with what `build.files` refuses before the disk is asked.
fn chosen(given: &str) -> Result<&str> {
    let name = given.strip_suffix('/').unwrap_or(given);
    if !local_path(name) {
        return Err(unnamed(given));
    }
    if name.split('/').any(private) {
        return Err(withheld(given));
    }
    if name.split('/').any(|part| part.starts_with('.')) {
        return Err(format!(
            "{given} is hidden, and hidden files do not go into an app"
        ));
    }
    Ok(name)
}

fn stopped(name: &str, stop: Stop) -> String {
    match stop {
        Stop::Link => format!(
            "{name} is a link, has a second name or cannot be looked at. A second name can be outside the project, so put a copy of the file there"
        ),
        Stop::Changed => format!("{name} changed during the build. Build again"),
        Stop::Read => fault(name),
    }
}

/// A name as it is said.
fn clean(name: &str) -> String {
    name.replace(|c: char| c.is_control() || turns(c), "?")
}

/// Says which files stayed out, by name.
fn left(names: &[String]) -> Option<String> {
    const NAMED: usize = 10;
    let first: Vec<_> = names.iter().take(NAMED).map(|name| clean(name)).collect();
    let more = match names.len().saturating_sub(NAMED) {
        0 => String::new(),
        more => format!(" and {more} more"),
    };
    (!names.is_empty()).then(|| {
        format!(
            "Left out of the app, as hidden files and folders ({}): {}{more}",
            names.len(),
            first.join(", ")
        )
    })
}

/// The files of an app, as they are copied.
struct Copied {
    /// The real folder of the project, and the same one held open.
    root: PathBuf,
    project: Place,
    /// Bytes that still fit.
    room: u64,
    /// Hidden files and folders of listed folders.
    left_out: Vec<String>,
    /// Each file that was copied, and how it was then.
    names: BTreeSet<String>,
    #[cfg(unix)]
    read: Vec<(String, held::State)>,
}

impl Copied {
    fn new(root: &Path) -> Result<Self> {
        let root = fs::canonicalize(root).map_err(|_| fault("."))?;
        let mut project = Place::new(root.clone());
        project.enter().map_err(|stop| stopped(".", stop))?;
        Ok(Self {
            root,
            project,
            room: FILES,
            left_out: vec![],
            names: BTreeSet::new(),
            #[cfg(unix)]
            read: vec![],
        })
    }

    /// A name of "files", with all that is in it when it is a folder.
    fn listed(&mut self, given: &str, name: &str, to: &Path) -> Result<()> {
        let at = self.reach("files", given, name)?;
        self.all(at, to, name)
    }

    /// Goes to what a setting names. Each part of it is on the disk exactly
    /// like that.
    fn reach(&self, setting: &str, given: &str, name: &str) -> Result<Place> {
        let missing = || {
            format!(
                "There is no {given}, spelt exactly like this, which \"{setting}\" in \"app\" names"
            )
        };
        let mut at = self.project.clone();
        let mut parts = name.split('/').peekable();
        while let Some(part) = parts.next() {
            // A disk can open a file under other names too: with other case,
            // or with a short one.
            let spelt = fs::read_dir(&*at).is_ok_and(|mut all| {
                all.any(|entry| entry.is_ok_and(|entry| entry.file_name() == part))
            });
            if !spelt {
                return Err(missing());
            }
            at = at.below(part);
            if parts.peek().is_some() {
                let found = held::look(&at).map_err(|stop| stopped(given, stop))?;
                if !found.is_dir() {
                    return Err(missing());
                }
                at.enter().map_err(|stop| stopped(given, stop))?;
            }
        }
        Ok(at)
    }

    /// `at` is reached from the held project folder, and so is all below it.
    fn all(&mut self, mut at: Place, to: &Path, name: &str) -> Result<()> {
        let meta = held::look(&at).map_err(|stop| stopped(name, stop))?;
        if !meta.is_dir() {
            if !meta.is_file() {
                return Err(fault(name));
            }
            return self.one(&at, to, name, &meta);
        }
        fs::create_dir_all(to).map_err(|_| fault(name))?;
        at.enter().map_err(|stop| stopped(name, stop))?;
        let entries = fs::read_dir(&*at).map_err(|_| fault(name))?;
        let entries: std::io::Result<Vec<_>> =
            entries.map(|entry| Ok(entry?.file_name())).collect();
        let mut entries = entries.map_err(|_| fault(name))?;
        // The same project says the same.
        entries.sort();
        #[cfg(test)]
        LISTED.get()(&self.named(name));
        for entry in entries {
            let own = entry.to_str().ok_or_else(|| unnamed(name))?;
            if own == FINDER {
                continue;
            }
            let below = format!("{name}/{own}");
            if private(own) {
                return Err(withheld(&below));
            }
            if own.starts_with('.') {
                self.left_out.push(below);
                continue;
            }
            if !local_path(own) || !local_path(&below) {
                return Err(unnamed(&below));
            }
            self.all(at.below(own), &to.join(own), &below)?;
        }
        Ok(())
    }

    /// Where a name is, below the real folder of the project.
    fn named(&self, name: &str) -> PathBuf {
        name.split('/')
            .fold(self.root.clone(), |path, part| path.join(part))
    }

    fn open(&self, at: &Place, name: &str, seen: &fs::Metadata) -> Result<fs::File> {
        held::open(at, &self.named(name), seen).map_err(|stop| stopped(name, stop))
    }

    /// Copies what is open, and nothing that took the name since it was seen.
    fn one(&mut self, at: &Place, to: &Path, name: &str, seen: &fs::Metadata) -> Result<()> {
        let file = self.open(at, name, seen)?;
        // Listed twice.
        if !self.names.insert(name.to_owned()) {
            return Ok(());
        }
        if let Some(folder) = to.parent() {
            fs::create_dir_all(folder).map_err(|_| fault(name))?;
        }
        let mut copy = fs::File::create_new(to).map_err(|_| fault(name))?;
        self.send(&file, &mut copy, name, seen)?;
        let kept = file.metadata().map_err(|_| fault(name))?.permissions();
        copy.set_permissions(kept).map_err(|_| fault(name))
    }

    /// Sends the bytes of an open file on, as far as there is room.
    fn send(
        &mut self,
        file: &fs::File,
        to: &mut dyn io::Write,
        name: &str,
        seen: &fs::Metadata,
    ) -> Result<()> {
        let full = || "The \"files\" of an app have up to 512 MB together".to_owned();
        if seen.len() > self.room {
            return Err(full());
        }
        // It can have grown since its length was asked.
        let most = self.room.saturating_add(1);
        let length = io::copy(&mut io::Read::take(file, most), to);
        let length = length.map_err(|_| fault(name))?;
        self.room = self.room.checked_sub(length).ok_or_else(full)?;
        // Nor did it change until its last byte was read.
        if !held::unchanged(file, seen) {
            return Err(stopped(name, Stop::Changed));
        }
        #[cfg(unix)]
        self.read.push((name.to_owned(), held::state(seen)));
        Ok(())
    }

    /// Looks at every file by its name once more, a moment after the last one
    /// was read.
    #[cfg(unix)]
    fn look_again(&self) -> Result<()> {
        std::thread::sleep(std::time::Duration::from_millis(5));
        for (name, then) in &self.read {
            if !held::still(&self.project, name, then) {
                return Err(stopped(name, Stop::Changed));
            }
        }
        Ok(())
    }
}

/// The one file that another setting names, checked as a listed one.
fn only(root: &Path, setting: &str, given: &str) -> Result<Vec<u8>> {
    let mut copied = Copied::new(root)?;
    let name = chosen(given)?;
    let at = copied.reach(setting, given, name)?;
    let meta = held::look(&at).map_err(|stop| stopped(name, stop))?;
    if name != given || !meta.is_file() {
        return Err(format!(
            "{given} is not a file, and \"{setting}\" in \"app\" names one"
        ));
    }
    let file = copied.open(&at, name, &meta)?;
    let mut bytes = vec![];
    copied.send(&file, &mut bytes, name, &meta)?;
    #[cfg(unix)]
    copied.look_again()?;
    Ok(bytes)
}

fn fault(name: &str) -> String {
    format!("{name} could not be copied. Files of an app are plain files and folders")
}

fn write(path: &Path, bytes: &[u8]) -> Result<()> {
    let written = path
        .parent()
        .map_or(Ok(()), fs::create_dir_all)
        .and_then(|()| fs::write(path, bytes));
    written.map_err(|error| format!("{} could not be written: {error}", path.display()))
}

fn program(path: &Path, bytes: &[u8]) -> Result<()> {
    write(path, bytes)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let runs = fs::Permissions::from_mode(0o755);
        fs::set_permissions(path, runs).map_err(|error| error.to_string())?;
    }
    Ok(())
}

fn load(path: &Path) -> Result<Vec<u8>> {
    fs::read(path).map_err(|error| format!("{} could not be read: {error}", path.display()))
}

/// Whether KScript made what is there, so that a new build can replace it.
fn ours(path: &Path, id: &str, target: Target) -> bool {
    let inside = if target.system == "macos" {
        "Contents/Resources"
    } else {
        "app"
    };
    let text = fs::read(path.join(inside).join(app::FILE)).ok();
    let known: Option<App> = text.and_then(|text| serde_json::from_slice(&text).ok());
    known.is_some_and(|app| app.id == id)
}

pub fn pack(asked: Asked) -> Result<Packed> {
    let target = *TARGETS
        .iter()
        .find(|target| target.name == asked.target)
        .ok_or_else(|| {
            let names: Vec<_> = TARGETS.iter().map(|target| target.name).collect();
            format!(
                "--target takes {}, or several with commas between",
                names.join(", ")
            )
        })?;
    let written = settings(asked.app)?;
    let name = written.name.unwrap_or_else(|| {
        let own = words(&asked.main);
        match own.as_str() {
            "Main" | "Index" | "App" => words(
                &asked
                    .root
                    .join("x")
                    .with_file_name(asked.root.file_name().unwrap_or_default()),
            ),
            _ => own,
        }
    });
    named(&name)?;
    let version = written.version.unwrap_or_else(|| "1.0.0".into());
    versioned(&version)?;
    let id = match written.id {
        Some(id) => id,
        None if slug(&name).is_empty() => {
            return Err(format!(
                "{name} has no letters from a to z, so write an id, such as \"id\": \"uk.co.example.notes\""
            ));
        }
        None => format!("app.kscript.{}", slug(&name)),
    };
    identified(&id)?;
    let rights = written.rights;
    sound(&rights, target)?;
    let image = match &written.icon {
        Some(given) => {
            let path = inside(&asked.root, given, "icon")?;
            let small = fs::metadata(&path).is_ok_and(|meta| meta.len() <= ICON);
            small.then(|| fs::read(path).ok()).flatten().and_then(|bytes| icon::read(&bytes))
                .ok_or_else(|| format!("The icon {given} needs to be a square PNG picture of at least 256 by 256 pixels, and up to 8 MB"))?
        }
        None => icon::read(DEFAULT_ICON).ok_or("The KScript icon is missing")?,
    };
    let mut said = vec![];
    let mut carried = None;
    let settings = match &rights.service {
        Some(given) => {
            let bytes = only(&asked.root, "service", given)?;
            let value: serde_json::Value = serde_json::from_slice(&bytes).map_err(|_| {
                format!("{given} holds the settings of kscript-services, and is not JSON")
            })?;
            // One line, as these settings often hold a password.
            let holds = if secret(&value) {
                ", with a password or the address of a database with one in it"
            } else {
                ""
            };
            said.push(format!(
                "Careful: {} goes into the app{holds}. Everybody who gets the app can read it.",
                clean(given)
            ));
            carried = Some(given.clone());
            let service = asked.service.as_deref().ok_or(
                "The right \"service\" needs kscript-services. Give it with --service PATH",
            )?;
            Some((load(service)?, bytes))
        }
        None => None,
    };
    let folder = if target.system == "macos" {
        format!("{name}.app")
    } else {
        name.clone()
    };
    let path = asked.out.join(&folder);
    fs::create_dir_all(&asked.out)
        .map_err(|error| format!("{} could not be made: {error}", asked.out.display()))?;
    let there = fs::symlink_metadata(&path).is_ok();
    if there && !ours(&path, &id, target) {
        return Err(format!(
            "{} is there already, and is not this app. Move it away, or choose another folder with --out",
            path.display()
        ));
    }
    let work = asked
        .out
        .join(format!(".kscript-{}-{}", std::process::id(), target.name));
    let made = work.join(&folder);
    let app = App {
        schema_version: 1,
        name,
        version,
        id,
        rights,
        files: written.files,
        sha256: Digests::default(),
    };
    let mut parts = Parts {
        target,
        image: &image,
        program: load(&asked.program)?,
        window: load(&asked.window)?,
        services: settings,
        root: &asked.root,
        out: &asked.out,
        left_out: vec![],
    };
    let done = parts.lay(&made, app).and_then(|app| {
        let old = work.join("old");
        let moved = |error: io::Error| {
            format!(
                "{} could not be put in its place: {error}. Close the app if it is open",
                path.display()
            )
        };
        if there {
            fs::rename(&path, &old).map_err(moved)?;
        }
        fs::rename(&made, &path).map_err(|error| {
            let _ = fs::rename(&old, &path);
            moved(error)
        })?;
        Ok(app)
    });
    let _ = fs::remove_dir_all(&work);
    let app = done?;
    let mut lines = vec![format!(
        "{} {} ({}), for {}",
        app.name, app.version, app.id, target.name
    )];
    let may = app.may(target.system);
    if may.is_empty() {
        lines.push("May: show windows, and nothing else on the computer".into());
    }
    lines.extend(may.into_iter().map(|line| format!("May: {line}")));
    lines.extend(left(&parts.left_out));
    lines.extend(said);
    lines.push(match target.system {
        "macos" => "Not signed by a developer. On another Mac, the first opening is blocked until the person allows it in System Settings, Privacy & Security.",
        "windows" => "Not signed by a developer. On another computer, Windows warns at the first opening: More info, Run anyway.",
        _ => "Send it as a .tar.gz file: a .zip file can lose the mark that lets it start.",
    }.into());
    if target.system != app::SYSTEM {
        lines.push("Not tried on this computer, as it is for another system.".into());
    }
    Ok(Packed {
        path,
        said: lines,
        carried,
    })
}

struct Parts<'a> {
    target: Target,
    image: &'a icon::Icon,
    program: Vec<u8>,
    window: Vec<u8>,
    /// kscript-services and its settings.
    services: Option<(Vec<u8>, Vec<u8>)>,
    root: &'a Path,
    out: &'a Path,
    left_out: Vec<String>,
}

impl Parts<'_> {
    fn lay(&mut self, to: &Path, mut app: App) -> Result<App> {
        let system = self.target.system;
        let mac = system == "macos";
        let (inside, programs) = if mac {
            (to.join("Contents/Resources"), to.join("Contents/MacOS"))
        } else {
            (to.join("app"), to.join("app"))
        };
        if !app.files.is_empty() {
            let mut copied = Copied::new(self.root)?;
            for given in &app.files {
                let name = chosen(given)?;
                // It would be copied into itself.
                if app::real(self.out).starts_with(app::real(&copied.named(name))) {
                    return Err(format!(
                        "\"files\" names {given}, and the app is built in there. Name what it needs, or choose another folder with --out"
                    ));
                }
                copied.listed(given, name, &inside.join("files").join(name))?;
            }
            #[cfg(unix)]
            copied.look_again()?;
            self.left_out = copied.left_out;
        }
        self.left_out.sort();
        self.left_out.dedup();
        write(&inside.join("icon.png"), &self.image.png(256)?)?;
        let own = |name: &str| programs.join(app::file(name, system));
        if mac {
            let program = std::mem::take(&mut self.program);
            self.program = sign::code(program, &format!("{}.program", app.id), None)?;
        }
        app.sha256.program = app::digest(&self.program);
        program(&own("program"), &self.program)?;
        if let Some((service, settings)) = &mut self.services {
            if mac {
                *service = sign::code(
                    std::mem::take(service),
                    &format!("{}.service", app.id),
                    None,
                )?;
            }
            app.sha256.service = Some(app::digest(service));
            app.sha256.settings = Some(app::digest(settings));
            program(&own("service"), service)?;
            write(&inside.join("service.json"), settings)?;
        }
        let text = serde_json::to_vec_pretty(&app).map_err(|error| error.to_string())?;
        if text.len() as u64 > app::LIMIT {
            return Err("\"files\" has too many names. Name the folder they are in".into());
        }
        write(&inside.join(app::FILE), &text)?;
        match system {
            "macos" => {
                write(&inside.join("AppIcon.icns"), &self.image.icns()?)?;
                write(&to.join("Contents/Info.plist"), plist(&app).as_bytes())?;
                sign::bundle(to, &app, std::mem::take(&mut self.window))?;
            }
            "windows" => {
                let window =
                    pe::named(&self.window, &app.name, &app.version, &self.image.sizes()?)?;
                program(&to.join(app::file(&app.name, system)), &window)?;
            }
            _ => {
                program(&to.join(&app.name), &self.window)?;
                write(&to.join(format!("{}.png", app.name)), &self.image.png(256)?)?;
                program(
                    &to.join(format!("{}.desktop", app.name)),
                    app::launcher(&app, None)
                        .map_err(|error| error.to_string())?
                        .as_bytes(),
                )?;
            }
        }
        Ok(app)
    }
}

pub(crate) fn escaped(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

/// The program of an app for macOS. The system looks for one with an accent
/// under another spelling, and then calls the signature broken. A person sees
/// the name of the folder.
fn runs(name: &str) -> &str {
    if name.is_ascii() { name } else { "app" }
}

fn plist(app: &App) -> String {
    let mut out = String::from(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\">\n<dict>\n",
    );
    for (key, value) in [
        ("CFBundleName", app.name.as_str()),
        ("CFBundleDisplayName", &app.name),
        ("CFBundleExecutable", runs(&app.name)),
        ("CFBundleIdentifier", &app.id),
        ("CFBundleVersion", &app.version),
        ("CFBundleShortVersionString", &app.version),
        ("CFBundlePackageType", "APPL"),
        ("CFBundleIconFile", "AppIcon"),
        ("CFBundleInfoDictionaryVersion", "6.0"),
        ("LSMinimumSystemVersion", "11.0"),
    ] {
        out += &format!(
            "  <key>{key}</key>\n  <string>{}</string>\n",
            escaped(value)
        );
    }
    out + "  <key>NSHighResolutionCapable</key>\n  <true/>\n</dict>\n</plist>\n"
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    /// A project with a build for Linux, which takes any file as a program.
    struct Project(PathBuf);

    impl Drop for Project {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    impl Project {
        fn new(label: &str) -> Self {
            let root = std::env::temp_dir().join(format!("ks-pack-{label}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&root);
            fs::create_dir_all(root.join("more")).unwrap();
            fs::write(root.join("program"), "program").unwrap();
            fs::write(root.join("more/note.txt"), "note").unwrap();
            Self(root)
        }

        fn put(&self, name: &str) {
            let path = self.0.join(name);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, "made-up").unwrap();
        }

        /// Where a build for Linux puts a file of the project.
        fn packed(&self, name: &str) -> PathBuf {
            self.0.join("dist/Notes/app/files").join(name)
        }

        fn pack(&self, app: Value) -> Result<Packed> {
            let program = self.0.join("program");
            pack(Asked {
                app: Some(app),
                root: self.0.clone(),
                main: "notes.kscript".into(),
                out: self.0.join("dist"),
                target: "linux-x64".into(),
                window: program.clone(),
                service: Some(program.clone()),
                program,
            })
        }
    }

    /// The same table as in kscript-lang: tests/app_files.py compares the two.
    #[test]
    fn a_name_of_settings_is_known_in_every_form() {
        let table: Value =
            serde_json::from_str(include_str!("../tests/settings_names.json")).unwrap();
        for (key, settings) in [("settings", true), ("other", false)] {
            for name in table[key].as_array().unwrap() {
                let name = name.as_str().unwrap();
                assert_eq!(private(name), settings, "{name}");
            }
        }
    }

    #[test]
    fn the_services_file_is_checked_as_a_listed_file_and_said() {
        let project = Project::new("services");
        for name in [
            "service.json",
            "in/service.json",
            ".service.json",
            "prod.env",
            "prod.envbak",
            "twice.json",
            "away/key",
        ] {
            project.put(name);
            fs::write(project.0.join(name), "{}").unwrap();
        }
        fs::hard_link(project.0.join("twice.json"), project.0.join("second")).unwrap();
        #[cfg(unix)]
        std::os::unix::fs::symlink("service.json", project.0.join("linked.json")).unwrap();
        let given = |name: &str| project.pack(json!({"rights": {"service": name}}));
        // With a password in it or without, one line names the file.
        for text in ["{}", "{\"password\": \"made-up\"}"] {
            fs::write(project.0.join("service.json"), text).unwrap();
            let done = given("service.json").unwrap();
            assert_eq!(done.carried.as_deref(), Some("service.json"), "{text}");
            let lines = done
                .said
                .iter()
                .filter(|line| line.contains("service.json"));
            assert_eq!(lines.count(), 1, "{text}");
            let kept = fs::read(project.0.join("dist/Notes/app/service.json")).unwrap();
            assert_eq!(kept, text.as_bytes());
        }
        assert!(given("in/service.json").is_ok());
        assert_eq!(project.pack(json!({})).unwrap().carried, None);
        for name in [
            ".service.json",
            "prod.env",
            "prod.envbak",
            "twice.json",
            "Service.json",
            "none.json",
            "in",
            "linked.json",
            "../service.json",
        ] {
            assert!(given(name).is_err(), "{name}");
        }
    }

    #[test]
    fn a_second_name_made_while_the_services_file_is_read_stops_the_build() {
        let project = Project::new("serving");
        project.put("away/other");
        fs::write(project.0.join("service.json"), "{}").unwrap();
        AT.set(project.0.clone());
        OPEN.set(|file| {
            if file.ends_with("service.json") {
                fs::hard_link(at("service.json"), at("away/second")).unwrap();
            }
        });
        let done = project.pack(json!({"rights": {"service": "service.json"}}));
        OPEN.set(|_| {});
        assert!(done.is_err());
    }

    #[test]
    fn a_name_is_that_of_a_file_beside_the_others() {
        let long = "\u{96EA}".repeat(60);
        let wide = "\u{1F4DD}".repeat(60);
        for name in [
            "Service",
            "program",
            "APP",
            "nul",
            "Com1.x",
            "a/b",
            "a:b",
            "a\nb",
            ".a",
            "a ",
            "a\u{202E}b",
            "a\u{061C}b",
            "a\u{FFFF}",
            "",
            &wide,
        ] {
            assert!(named(name).is_err(), "{name:?}");
        }
        for name in ["Notes", "Büro & Söhne's", "Service Desk", &long] {
            assert!(named(name).is_ok(), "{name:?}");
        }
        assert!(identified("con.notes").is_err() && identified("app.con").is_ok());
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn macos_accepts_an_app_with_any_name() {
        let project = Project::new("named");
        let own = std::env::current_exe().unwrap();
        for name in ["B\u{FC}ro", "\u{96EA}", "Bu\u{308}ro", "Notes & more"] {
            let packed = pack(Asked {
                app: Some(json!({"name": name, "id": "app.kscript.test", "files": ["more"]})),
                root: project.0.clone(),
                main: "notes.kscript".into(),
                out: project.0.join("dist"),
                target: "macos-arm64".into(),
                program: own.clone(),
                window: own.clone(),
                service: None,
            });
            let path = packed.unwrap().path;
            let done = std::process::Command::new("/usr/bin/codesign")
                .args(["--verify", "--deep", "--strict"])
                .arg(&path)
                .output();
            assert!(done.unwrap().status.success(), "{name}");
            let here = app::Here::find(&path.join("Contents/MacOS").join(runs(name))).unwrap();
            assert_eq!(here.app.name, name);
            assert!(here.checked().is_ok());
        }
    }

    #[test]
    fn files_of_an_app_are_inside_the_project_and_not_the_app_itself() {
        let project = Project::new("files");
        assert!(project.pack(json!({"files": ["more"]})).is_ok());
        for path in [
            "dist",
            "..",
            "/etc",
            "more/../more",
            "C:evil/x",
            "more\\note.txt",
        ] {
            assert!(project.pack(json!({"files": [path]})).is_err(), "{path}");
        }
        // Settings of the project are not for whoever gets the app.
        for name in [".env", ".ENV", ".env.local", "more/.env.live"] {
            fs::write(project.0.join(name), "TOKEN=made-up").unwrap();
            assert!(project.pack(json!({"files": [name]})).is_err(), "{name}");
            let folder = project.pack(json!({"files": ["more"]}));
            assert_eq!(folder.is_err(), name.starts_with("more/"), "{name}");
            fs::remove_file(project.0.join(name)).unwrap();
        }
        fs::write(project.0.join("more/.env.example"), "TOKEN=").unwrap();
        assert!(project.pack(json!({"files": ["more"]})).is_ok());
        // Nor is a copy of them, or one file out of a folder with such a name.
        for name in [
            ".env~",
            ".env ",
            ".env-live",
            ".envrc",
            "live.env",
            ".#.env",
            "#.env#",
            ".env.d/live",
            "live.env~",
            "live.env.bak",
            "live.env2",
            "live.env copy",
            "live.envrc-old",
            ".envrc~",
            ".envrc.bak",
        ] {
            let path = project.0.join("more").join(name);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(&path, "TOKEN=made-up").unwrap();
            for given in ["more".into(), format!("more/{name}")] {
                let done = project.pack(json!({"files": [given]}));
                assert!(done.is_err(), "{given}");
            }
            fs::remove_file(path).unwrap();
        }
        fs::remove_dir(project.0.join("more/.env.d")).unwrap();
        fs::write(project.0.join("more/.environment"), "").unwrap();
        fs::write(project.0.join("more/env"), "").unwrap();
        assert!(project.pack(json!({"files": ["more"]})).is_ok());
        // Nothing half done is left.
        assert_eq!(fs::read_dir(project.0.join("dist")).unwrap().count(), 1);
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink("/etc", project.0.join("more/link")).unwrap();
            assert!(project.pack(json!({"files": ["more"]})).is_err());
            assert!(project.pack(json!({"files": ["more/link/hosts"]})).is_err());
        }
        // A description too large to be read again.
        let many = vec!["more/note.txt"; 20_000];
        assert!(project.pack(json!({"files": many})).is_err());
    }

    #[test]
    fn hidden_files_stay_out_of_an_app_and_are_named() {
        let project = Project::new("hidden");
        let hidden = [
            "more/.DS_Store",
            "more/.env.example",
            "more/.git/config",
            "more/.kscript/services/db.json",
            "more/.npmrc",
            "more/in/.netrc",
        ];
        for name in hidden.iter().chain(&["more/in/kept.txt", ".own/note"]) {
            project.put(name);
        }
        let said = project.pack(json!({"files": ["more"]})).unwrap().said;
        let said = said.join("\n");
        assert!(project.packed("more/in/kept.txt").is_file());
        for name in hidden {
            assert!(!project.packed(name).exists(), "{name}");
        }
        for name in [
            "more/.env.example",
            "more/.git",
            "more/.kscript",
            "more/.npmrc",
            "more/in/.netrc",
        ] {
            assert!(said.contains(name), "{name}");
        }
        // Names only, and not how the Finder shows a folder.
        assert!(!said.contains("made-up") && !said.contains(".DS_Store"));
        // A listed hidden name stops the build, as it does for `build.files`.
        for name in [
            ".own",
            ".own/note",
            "more/.DS_Store",
            "more/.env.example",
            "more/.git/config",
            "more/.npmrc",
        ] {
            assert!(project.pack(json!({"files": [name]})).is_err(), "{name}");
        }
    }

    #[test]
    fn at_most_ten_of_the_files_left_out_are_named() {
        let project = Project::new("many");
        // Listed twice, and each still counts once.
        for n in 30..42 {
            project.put(&format!("more/.h{n}"));
        }
        let said = project
            .pack(json!({"files": ["more", "more"]}))
            .unwrap()
            .said;
        let line = said.iter().find(|line| line.contains("more/.h30")).unwrap();
        for n in 30..42 {
            assert_eq!(line.contains(&format!("more/.h{n}")), n < 40, "{n}");
        }
        assert!(line.contains("12"));
    }

    #[test]
    fn a_file_with_a_second_name_does_not_go_into_an_app() {
        let project = Project::new("twice");
        project.put("away/key");
        fs::hard_link(project.0.join("away/key"), project.0.join("more/key.txt")).unwrap();
        for given in ["more", "more/key.txt"] {
            assert!(project.pack(json!({"files": [given]})).is_err(), "{given}");
        }
        // Nothing half done is left.
        assert_eq!(fs::read_dir(project.0.join("dist")).unwrap().count(), 0);
        // With one name it goes in as any file.
        fs::remove_file(project.0.join("away/key")).unwrap();
        assert!(project.pack(json!({"files": ["more"]})).is_ok());
        assert_eq!(
            fs::read(project.packed("more/key.txt")).unwrap(),
            b"made-up"
        );
    }

    thread_local! {
        /// The project of the test, for what a hook does.
        static AT: std::cell::RefCell<PathBuf> = const { std::cell::RefCell::new(PathBuf::new()) };
    }

    fn at(name: &str) -> PathBuf {
        AT.with_borrow(|base| base.join(name))
    }

    /// A link to a folder. On Windows a junction, which needs no right.
    fn link_folder(to: &Path, from: &Path) {
        #[cfg(unix)]
        std::os::unix::fs::symlink(to, from).unwrap();
        #[cfg(windows)]
        {
            let usual = |path: &Path| path.to_str().unwrap().replace('/', "\\");
            let done = std::process::Command::new("cmd")
                .args(["/C", "mklink", "/J", &usual(from), &usual(to)])
                .output()
                .unwrap();
            assert!(done.status.success(), "{done:?}");
        }
    }

    /// Packs "more" while the hook does its work.
    fn packed_while(
        project: &Project,
        hook: &'static std::thread::LocalKey<std::cell::Cell<fn(&Path)>>,
        work: fn(&Path),
    ) -> Result<Packed> {
        AT.set(project.0.clone());
        hook.set(work);
        let done = project.pack(json!({"files": ["more"]}));
        hook.set(|_| {});
        done
    }

    #[test]
    fn a_folder_that_becomes_a_link_gives_nothing_from_outside() {
        let project = Project::new("swapped");
        project.put("more/d/b");
        project.put("away/b");
        let done = packed_while(&project, &LISTED, |folder| {
            if folder.ends_with("more/d") {
                fs::rename(at("more/d"), at("own")).unwrap();
                link_folder(&at("away"), &at("more/d"));
            }
        });
        assert!(done.is_err());
        assert_eq!(fs::read_dir(project.0.join("dist")).unwrap().count(), 0);
    }

    #[test]
    fn a_second_name_made_while_a_file_is_read_stops_the_build() {
        let project = Project::new("renamed");
        project.put("away/other");
        let done = packed_while(&project, &OPEN, |file| {
            if file.ends_with("more/note.txt") {
                fs::hard_link(at("more/note.txt"), at("away/second")).unwrap();
            }
        });
        assert!(done.is_err());
    }

    /// Windows has no second look: it lets no open file be renamed.
    #[cfg(unix)]
    #[test]
    fn a_file_that_changes_after_it_was_read_stops_the_build() {
        let project = Project::new("changed");
        project.put("more/last");
        let done = packed_while(&project, &OPEN, |file| {
            // "last" comes before "note.txt".
            if file.ends_with("more/note.txt") {
                // So that the time of the change is another one.
                std::thread::sleep(std::time::Duration::from_millis(50));
                fs::write(at("more/last"), "other").unwrap();
            }
        });
        assert!(done.is_err());
    }

    #[test]
    fn a_name_that_could_mean_another_file_stops_the_build() {
        let project = Project::new("spelt");
        for name in ["More", "more/Note.txt", "more//note.txt"] {
            assert!(project.pack(json!({"files": [name]})).is_err(), "{name}");
        }
        assert!(project.pack(json!({"files": ["more/"]})).is_ok());
        // Windows cannot hold such a name in the usual way.
        #[cfg(unix)]
        {
            project.put("more/end.");
            assert!(project.pack(json!({"files": ["more"]})).is_err());
        }
    }
}
