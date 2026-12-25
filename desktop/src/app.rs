//! A packaged app: what a person opens with a double click. This program is the
//! one they open. It checks the script's program beside it, starts it with the
//! rights in `app.json` and shows its windows.
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    ffi::OsString,
    fs, io,
    path::{Component, Path, PathBuf},
};

/// The description beside the program. `pack.rs` writes it.
pub const FILE: &str = "app.json";
pub const LIMIT: u64 = 256 * 1024;

/// A folder of the person, by a name that is the same on every system.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Folder {
    /// The app's own. It is made at the first start.
    Data,
    Documents,
    Downloads,
    Desktop,
    Pictures,
    Home,
}

/// A program the app may start: one path, or one for each system.
#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(untagged)]
pub enum Tool {
    Everywhere(String),
    Each(BTreeMap<String, String>),
}

impl Tool {
    pub fn on(&self, system: &str) -> Option<&str> {
        match self {
            Self::Everywhere(path) => Some(path),
            Self::Each(paths) => paths.get(system).map(String::as_str),
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Rights {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub read: Option<Folder>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub write: Option<Folder>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub edit: Option<Folder>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub exec: Option<Tool>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub env: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub connect: Option<String>,
    /// The settings file of kscript-services, which comes with the app.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub service: Option<String>,
}

/// The digests of what comes with the app. None of it starts when it differs.
#[derive(Clone, Debug, Default, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Digests {
    pub program: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub service: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub settings: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct App {
    pub schema_version: u32,
    pub name: String,
    pub version: String,
    pub id: String,
    pub rights: Rights,
    pub files: Vec<String>,
    pub sha256: Digests,
}

/// The names of the systems in `kscript.json`.
pub const SYSTEM: &str = if cfg!(target_os = "macos") {
    "macos"
} else if cfg!(windows) {
    "windows"
} else {
    "linux"
};

impl Folder {
    fn words(self, id: &str, system: &str) -> String {
        match self {
            Self::Data => format!("its own folder ({})", data_name(id, system)),
            Self::Documents => "your Documents folder".into(),
            Self::Downloads => "your Downloads folder".into(),
            Self::Desktop => "your Desktop folder".into(),
            Self::Pictures => "your Pictures folder".into(),
            Self::Home => "your whole home folder".into(),
        }
    }
}

/// The folder of an app below the person's home.
pub fn data_name(id: &str, system: &str) -> String {
    match system {
        "macos" => format!("Library/Application Support/{id}"),
        "windows" => format!(r"AppData\Roaming\{id}"),
        _ => format!(".local/share/{id}"),
    }
}

impl App {
    /// What the app may do, one line for each right, as the person reads it.
    pub fn may(&self, system: &str) -> Vec<String> {
        let rights = &self.rights;
        let folder = |of: Option<Folder>| of.map(|of| of.words(&self.id, system));
        let mut all = vec![];
        match (folder(rights.read), folder(rights.edit)) {
            (Some(at), Some(_)) => all.push(format!("read and change files in {at}")),
            (Some(at), None) => all.push(format!("read files in {at}")),
            (None, Some(at)) => all.push(format!("change files in {at}")),
            (None, None) => {}
        }
        if let (Some(at), None) = (folder(rights.write), rights.edit) {
            all.push(format!("make new files in {at}"));
        }
        if let Some(tool) = rights.exec.as_ref().and_then(|tool| tool.on(system)) {
            all.push(format!("start the program {tool}"));
        }
        if !rights.env.is_empty() {
            all.push(format!(
                "read the settings {} of your computer",
                rights.env.join(", ")
            ));
        }
        if let Some(address) = &rights.connect {
            all.push(format!("connect to {address}"));
        }
        if rights.service.is_some() {
            all.push("use the databases and web services its maker set up".into());
        }
        all
    }
}

/// What stops an app from opening: a title and what to do.
#[derive(Clone, Debug, PartialEq)]
pub struct Stopped {
    pub title: String,
    pub text: String,
}

impl Stopped {
    pub fn new(title: impl Into<String>, text: impl Into<String>) -> Self {
        Self {
            title: title.into(),
            text: text.into(),
        }
    }
}

/// An app on this computer.
#[derive(Debug)]
pub struct Here {
    pub app: App,
    /// Where `app.json` and the files are.
    pub inside: PathBuf,
    /// Where the programs are. On macOS signed code has a folder of its own.
    pub programs: PathBuf,
}

/// The places the folders of `Folder` have for this person.
pub struct Places {
    pub data: PathBuf,
    pub cache: PathBuf,
    pub known: Box<dyn Fn(Folder) -> Option<PathBuf>>,
}

pub fn file(name: &str, system: &str) -> String {
    if system == "windows" {
        format!("{name}.exe")
    } else {
        name.into()
    }
}

pub fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn matches(path: &Path, expected: &str) -> bool {
    let regular = fs::symlink_metadata(path).is_ok_and(|meta| meta.is_file());
    regular && fs::read(path).is_ok_and(|bytes| digest(&bytes) == expected)
}

impl Here {
    /// The app whose program is at `exe`.
    pub fn find(exe: &Path) -> Result<Self, Stopped> {
        let folder = exe.parent().unwrap_or(Path::new("."));
        let bundle = folder.parent().map(|contents| contents.join("Resources"));
        let bundle = bundle.filter(|_| folder.ends_with("Contents/MacOS"));
        let (inside, programs) = match bundle {
            Some(resources) => (resources, folder.to_owned()),
            None => (folder.join("app"), folder.join("app")),
        };
        // The folder of a bundle has the name a person knows.
        let known = if inside.ends_with("Resources") {
            folder.ancestors().nth(2).unwrap_or(exe)
        } else {
            exe
        };
        let name = known.file_stem().unwrap_or_default().to_string_lossy();
        let path = inside.join(FILE);
        if !path.exists() {
            return Err(Stopped::new(
                format!("{name} is not complete"),
                format!(
                    "The folder named app that belongs to {name} is not beside it. Move {name} back into its folder, or move the whole folder."
                ),
            ));
        }
        let damaged = || Self::damaged(&name);
        let small = fs::metadata(&path).is_ok_and(|meta| meta.len() <= LIMIT);
        let text = small.then(|| fs::read(&path).ok()).flatten();
        let app: App = text
            .and_then(|text| serde_json::from_slice(&text).ok())
            .filter(|app: &App| app.schema_version == 1)
            .ok_or_else(damaged)?;
        Ok(Self {
            app,
            inside,
            programs,
        })
    }

    fn damaged(name: &str) -> Stopped {
        Stopped::new(
            format!("{name} is damaged"),
            format!(
                "A file of {name} is not the one its maker packed, so nothing was started. Get {name} again from where you had it."
            ),
        )
    }

    pub fn icon(&self) -> Option<Vec<u8>> {
        fs::read(self.inside.join("icon.png")).ok()
    }

    /// Checks the programs, and returns the path of the script's.
    pub fn checked(&self) -> Result<PathBuf, Stopped> {
        let digests = &self.app.sha256;
        let program = self.programs.join(file("program", SYSTEM));
        let own = |name: &str| self.programs.join(file(name, SYSTEM));
        let sound = matches(&program, &digests.program)
            && digests
                .service
                .as_ref()
                .is_none_or(|hash| matches(&own("service"), hash))
            && digests
                .settings
                .as_ref()
                .is_none_or(|hash| matches(&self.inside.join("service.json"), hash));
        if sound {
            Ok(program)
        } else {
            Err(Self::damaged(&self.app.name))
        }
    }

    /// Makes the app's folder with its files, and returns the rights as the
    /// flags of the script's program.
    pub fn prepare(&self, places: &Places) -> Result<Vec<OsString>, Stopped> {
        let name = &self.app.name;
        let failed = |what: &str, error: io::Error| {
            Stopped::new(
                format!("{name} could not start"),
                format!("{what}: {error}"),
            )
        };
        let data = &places.data;
        fs::create_dir_all(data).map_err(|e| failed(&data.display().to_string(), e))?;
        for given in &self.app.files {
            if !plain(given) {
                return Err(Self::damaged(name));
            }
            let from = self.inside.join("files").join(given);
            copy_new(&from, &data.join(given)).map_err(|e| failed(given, e))?;
        }
        let mut flags: Vec<OsString> = vec!["--service".into(), "desktop=-".into()];
        let rights = &self.app.rights;
        for (flag, folder) in [
            ("--read", rights.read),
            ("--write", rights.write),
            ("--edit", rights.edit),
        ] {
            let Some(folder) = folder else { continue };
            let path = match folder {
                Folder::Data => Some(data.clone()),
                other => (places.known)(other),
            };
            let found = path.filter(|path| path.is_dir() && !self.wider(folder, path, places));
            let path = found.ok_or_else(|| {
                let missing = folder.words(&self.app.id, SYSTEM);
                Stopped::new(
                    format!("{name} could not start"),
                    format!("It needs {missing}, which is not there."),
                )
            })?;
            // It could change its own rights, for the next time it opens, or put
            // a library of the system beside its program.
            if flag != "--read" && self.stands_in(&path) {
                let place = folder.words(&self.app.id, SYSTEM);
                return Err(Stopped::new(
                    format!("Move {name} somewhere else"),
                    format!(
                        "{name} may change the files in {place}, and it is in there itself. Move it out, for one into Applications, and open it again."
                    ),
                ));
            }
            flags.extend([flag.into(), path.into()]);
        }
        if let Some(tool) = &rights.exec {
            let path = tool
                .on(SYSTEM)
                .filter(|path| Path::new(path).is_file())
                .ok_or_else(|| {
                    let path = tool.on(SYSTEM).unwrap_or("a program for this system");
                    Stopped::new(
                        format!("{name} could not start"),
                        format!("It needs {path}, which is not on this computer."),
                    )
                })?;
            flags.extend(["--exec".into(), path.into()]);
        }
        for name in &rights.env {
            flags.extend(["--read-env".into(), name.into()]);
        }
        if let Some(address) = &rights.connect {
            flags.extend(["--connect".into(), address.into()]);
        }
        if rights.service.is_some() {
            let path = self
                .service(places)
                .map_err(|e| failed("Its services", e))?;
            flags.extend(["--service".into(), path.into()]);
        }
        Ok(flags)
    }

    fn stands_in(&self, folder: &Path) -> bool {
        real(&self.inside).starts_with(real(folder))
    }

    /// A Linux desktop leaves out a folder by moving it to the home folder. The
    /// person reads its name, and not that it would be everything they have.
    fn wider(&self, folder: Folder, path: &Path, places: &Places) -> bool {
        let home = (places.known)(Folder::Home);
        !matches!(folder, Folder::Data | Folder::Home)
            && home.is_some_and(|home| real(&home).starts_with(real(path)))
    }

    /// kscript-services reads its settings beside itself. The copy stands outside
    /// the data folder: what an app may change it may not start.
    fn service(&self, places: &Places) -> io::Result<PathBuf> {
        let settings = fs::read(self.inside.join("service.json"))?;
        let mut settings: serde_json::Value = serde_json::from_slice(&settings)?;
        filled(&mut settings, &places.data.to_string_lossy());
        let settings = serde_json::to_vec_pretty(&settings)?;
        let folder = places.cache.join("services");
        fs::create_dir_all(&folder)?;
        let name = file("kscript-services", SYSTEM);
        let path = folder.join(&name);
        let from = self.programs.join(file("service", SYSTEM));
        if self
            .app
            .sha256
            .service
            .as_deref()
            .is_some_and(|hash| !matches(&path, hash))
        {
            let part = folder.join(format!("{}.part", std::process::id()));
            fs::copy(from, &part)?;
            fs::rename(part, &path)?;
        }
        let part = folder.join(format!("{}.json", std::process::id()));
        private(&part, &settings)?;
        fs::rename(part, folder.join("kscript-services.json"))?;
        Ok(path)
    }
}

/// Where a path leads, through every link.
pub fn real(path: &Path) -> PathBuf {
    fs::canonicalize(path).unwrap_or_else(|_| path.to_owned())
}

/// Settings can hold a password, so only this person reads them.
fn private(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let mut options = fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    io::Write::write_all(&mut options.open(path)?, bytes)
}

/// Puts the app's folder where the settings say `{data}`.
fn filled(value: &mut serde_json::Value, data: &str) {
    match value {
        serde_json::Value::String(text) => *text = text.replace("{data}", data),
        serde_json::Value::Array(all) => all.iter_mut().for_each(|value| filled(value, data)),
        serde_json::Value::Object(all) => all.values_mut().for_each(|value| filled(value, data)),
        _ => {}
    }
}

/// Whether a path of `files` leads nowhere else on any system: `C:x` is a drive
/// on Windows.
pub fn plain(given: &str) -> bool {
    let part = |part: Component| matches!(part, Component::Normal(_));
    !given.is_empty() && !given.contains(['\\', ':']) && Path::new(given).components().all(part)
}

/// Copies what is not there yet. A file the person changed stays.
fn copy_new(from: &Path, to: &Path) -> io::Result<()> {
    if fs::symlink_metadata(from)?.is_dir() {
        fs::create_dir_all(to)?;
        for entry in fs::read_dir(from)? {
            let entry = entry?;
            copy_new(&entry.path(), &to.join(entry.file_name()))?;
        }
    } else if fs::symlink_metadata(to).is_err() {
        if let Some(folder) = to.parent() {
            fs::create_dir_all(folder)?;
        }
        fs::copy(from, to)?;
    }
    Ok(())
}

impl Places {
    /// Those of this person, from the environment of the system.
    pub fn of(id: &str) -> Option<Self> {
        let folder = |name: &str| {
            std::env::var_os(name)
                .map(PathBuf::from)
                .filter(|p| p.is_absolute())
        };
        let home = std::env::home_dir().filter(|home| home.is_absolute())?;
        let (data, cache) = if cfg!(target_os = "macos") {
            let library = home.join("Library");
            (library.join("Application Support"), library.join("Caches"))
        } else if cfg!(windows) {
            (folder("APPDATA")?, folder("LOCALAPPDATA")?)
        } else {
            let data = folder("XDG_DATA_HOME").unwrap_or_else(|| home.join(".local/share"));
            let cache = folder("XDG_CACHE_HOME").unwrap_or_else(|| home.join(".cache"));
            (data, cache)
        };
        Some(Self {
            data: data.join(id),
            cache: cache.join(id),
            known: Box::new(move |of| known(&home, of)),
        })
    }
}

fn known(home: &Path, of: Folder) -> Option<PathBuf> {
    let (plain, moved) = match of {
        Folder::Data => return None,
        Folder::Home => return Some(home.to_owned()),
        Folder::Documents => ("Documents", ["XDG_DOCUMENTS_DIR", "Personal"]),
        Folder::Downloads => (
            "Downloads",
            ["XDG_DOWNLOAD_DIR", "{374DE290-123F-4565-9164-39C4925E467B}"],
        ),
        Folder::Desktop => ("Desktop", ["XDG_DESKTOP_DIR", "Desktop"]),
        Folder::Pictures => ("Pictures", ["XDG_PICTURES_DIR", "My Pictures"]),
    };
    let moved = if cfg!(windows) {
        in_registry(home, moved[1])
    } else if cfg!(target_os = "macos") {
        None
    } else {
        fs::read_to_string(home.join(".config/user-dirs.dirs"))
            .ok()
            .and_then(|text| in_user_dirs(&text, home, moved[0]))
    };
    Some(moved.unwrap_or_else(|| home.join(plain)))
}

/// A line such as `XDG_DOCUMENTS_DIR="$HOME/Dokumente"`.
fn in_user_dirs(text: &str, home: &Path, name: &str) -> Option<PathBuf> {
    let line = text
        .lines()
        .find_map(|line| line.trim().strip_prefix(name)?.strip_prefix('='))?;
    let path = line.trim().strip_prefix('"')?.strip_suffix('"')?;
    match path.strip_prefix("$HOME") {
        Some(rest) => Some(home.join(rest.trim_start_matches('/'))),
        None => Some(PathBuf::from(path)).filter(|path| path.is_absolute()),
    }
}

/// Windows can have the folder elsewhere, for one in OneDrive.
fn in_registry(home: &Path, name: &str) -> Option<PathBuf> {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let system = std::env::var_os("SystemRoot").map(PathBuf::from)?;
        let key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders";
        let output = std::process::Command::new(system.join(r"System32\reg.exe"))
            .args(["query", key, "/v", name])
            .creation_flags(HIDDEN)
            .output()
            .ok()?;
        in_answer(&String::from_utf8_lossy(&output.stdout), home)
    }
    #[cfg(not(windows))]
    {
        let _ = (home, name);
        None
    }
}

/// The path in what `reg query` prints: a name, a type and a value.
#[cfg_attr(not(windows), allow(dead_code))]
fn in_answer(text: &str, home: &Path) -> Option<PathBuf> {
    let (_, value) = text.lines().find_map(|line| line.split_once("_SZ"))?;
    let value = value.trim();
    let rest = value.strip_prefix("%USERPROFILE%");
    let path = match rest {
        Some(rest) => home.join(rest.trim_start_matches('\\')),
        None => PathBuf::from(value),
    };
    (rest.is_some() || path.is_absolute()).then_some(path)
}

/// Starts a program without a console window.
#[cfg(windows)]
pub const HIDDEN: u32 = 0x0800_0000;

/// The entry of an app in the menu of a Linux desktop. `from` is where the app
/// is, and without it the entry looks beside itself.
pub fn launcher(app: &App, from: Option<&Path>) -> io::Result<String> {
    // Another line would be another setting of the entry.
    let odd = |folder: &Path| {
        folder
            .to_str()
            .is_none_or(|path| path.contains(char::is_control))
    };
    if from.is_some_and(odd) {
        return Err(io::Error::other(
            "The name of a folder it is in has a line break or is no text",
        ));
    }
    let name = &app.name;
    let quoted = |text: &str| {
        let mut out = String::from("\"");
        for c in text.chars() {
            match c {
                // One backslash for the argument, and each doubled for the file.
                '"' | '`' | '$' => out.extend(["\\\\", c.encode_utf8(&mut [0; 4])]),
                '\\' => out.push_str("\\\\\\\\"),
                '%' => out.push_str("%%"),
                c => out.push(c),
            }
        }
        out + "\""
    };
    let (exec, icon) = match from {
        Some(folder) => {
            let program = folder.join(name);
            let icon = folder.join(format!("{name}.png"));
            (
                quoted(&program.to_string_lossy()),
                icon.to_string_lossy().replace('\\', "\\\\"),
            )
        }
        None => {
            // Some programs give nothing for %k. Then it is the folder they are in.
            let find = "exec \"$(dirname \"$2\")/$1\"";
            (
                format!("sh -c {} sh {} %k", quoted(find), quoted(name)),
                app.id.clone(),
            )
        }
    };
    Ok(format!(
        "[Desktop Entry]\nType=Application\nName={name}\nExec={exec}\nIcon={icon}\nTerminal=false\nStartupWMClass={}\nX-AppVersion={}\n",
        app.id, app.version
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app(rights: Rights) -> App {
        App {
            schema_version: 1,
            name: "Notes".into(),
            version: "1.2.0".into(),
            id: "uk.co.example.notes".into(),
            rights,
            files: vec!["templates".into(), "start.txt".into()],
            sha256: Digests {
                program: digest(b"program"),
                ..Digests::default()
            },
        }
    }

    fn folder(name: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!("kscript-app-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&path);
        fs::create_dir_all(&path).unwrap();
        path.canonicalize().unwrap()
    }

    fn laid(at: &Path, app: &App) -> PathBuf {
        fs::create_dir_all(at.join("app/files/templates")).unwrap();
        fs::write(at.join("app/files/templates/one"), "one").unwrap();
        fs::write(at.join("app/files/start.txt"), "start").unwrap();
        fs::write(at.join("app").join(file("program", SYSTEM)), "program").unwrap();
        fs::write(at.join("app").join(FILE), serde_json::to_vec(app).unwrap()).unwrap();
        at.join(file("Notes", SYSTEM))
    }

    fn places(at: &Path) -> Places {
        let documents = at.join("Documents");
        Places {
            data: at.join("data"),
            cache: at.join("cache"),
            known: Box::new(move |of| (of == Folder::Documents).then(|| documents.clone())),
        }
    }

    fn words(flags: Vec<OsString>) -> Vec<String> {
        flags
            .into_iter()
            .map(|flag| flag.into_string().unwrap())
            .collect()
    }

    #[test]
    fn an_app_starts_with_the_rights_in_its_file_and_no_others() {
        let at = folder("rights");
        let rights = Rights {
            read: Some(Folder::Data),
            edit: Some(Folder::Data),
            env: vec!["LANG".into()],
            connect: Some("127.0.0.1:6379".into()),
            ..Rights::default()
        };
        let here = Here::find(&laid(&at, &app(rights))).unwrap();
        assert!(here.checked().is_ok());
        let data = at.join("data");
        let data = data.to_str().unwrap();
        assert_eq!(
            words(here.prepare(&places(&at)).unwrap()),
            [
                "--service",
                "desktop=-",
                "--read",
                data,
                "--edit",
                data,
                "--read-env",
                "LANG",
                "--connect",
                "127.0.0.1:6379"
            ]
        );
        let bare = Here::find(&laid(&at, &app(Rights::default()))).unwrap();
        assert_eq!(
            words(bare.prepare(&places(&at)).unwrap()),
            ["--service", "desktop=-"]
        );
        fs::remove_dir_all(at).unwrap();
    }

    #[test]
    fn a_file_a_person_changed_is_kept() {
        let at = folder("files");
        let here = Here::find(&laid(&at, &app(Rights::default()))).unwrap();
        here.prepare(&places(&at)).unwrap();
        fs::write(at.join("data/start.txt"), "mine").unwrap();
        fs::remove_file(at.join("data/templates/one")).unwrap();
        here.prepare(&places(&at)).unwrap();
        assert_eq!(fs::read(at.join("data/start.txt")).unwrap(), b"mine");
        assert_eq!(fs::read(at.join("data/templates/one")).unwrap(), b"one");
        fs::remove_dir_all(at).unwrap();
    }

    #[test]
    fn a_changed_program_or_a_missing_folder_starts_nothing() {
        let at = folder("damaged");
        let exe = laid(&at, &app(Rights::default()));
        fs::write(at.join("app").join(file("program", SYSTEM)), "another").unwrap();
        assert!(Here::find(&exe).unwrap().checked().is_err());
        fs::write(
            at.join("app").join(FILE),
            r#"{"schemaVersion":1,"rights":{"all":true}}"#,
        )
        .unwrap();
        assert!(Here::find(&exe).is_err());
        fs::remove_dir_all(at.join("app")).unwrap();
        assert!(Here::find(&exe).is_err());
        // An app that could change itself.
        let own = Rights {
            edit: Some(Folder::Documents),
            ..Rights::default()
        };
        let here = Here::find(&laid(&at.join("Documents/tools"), &app(own.clone()))).unwrap();
        assert!(here.prepare(&places(&at)).is_err());
        let here = Here::find(&laid(&at.join("tools"), &app(own))).unwrap();
        assert!(here.prepare(&places(&at)).is_ok());
        fs::remove_dir_all(at.join("Documents")).unwrap();
        // A right to something that is not here.
        let rights = Rights {
            read: Some(Folder::Documents),
            ..Rights::default()
        };
        let here = Here::find(&laid(&at, &app(rights))).unwrap();
        assert!(here.prepare(&places(&at)).is_err());
        fs::create_dir(at.join("Documents")).unwrap();
        assert!(here.prepare(&places(&at)).is_ok());
        fs::remove_dir_all(at).unwrap();
    }

    #[test]
    fn a_folder_that_is_all_a_person_has_is_not_named_documents() {
        let at = folder("wider");
        let home = at.join("home");
        fs::create_dir_all(home.join("Documents")).unwrap();
        let here = |rights| Here::find(&laid(&at, &app(rights))).unwrap();
        let moved = |to: &Path| {
            let (home, to) = (home.clone(), to.to_owned());
            Places {
                known: Box::new(move |of| {
                    Some(if of == Folder::Home { &home } else { &to }.clone())
                }),
                ..places(&at)
            }
        };
        for rights in [
            Rights {
                read: Some(Folder::Documents),
                ..Rights::default()
            },
            Rights {
                edit: Some(Folder::Downloads),
                ..Rights::default()
            },
        ] {
            let app = here(rights);
            for wide in [home.join(""), home.join("Documents/.."), at.clone()] {
                assert!(app.prepare(&moved(&wide)).is_err(), "{}", wide.display());
            }
            assert!(app.prepare(&moved(&home.join("Documents"))).is_ok());
        }
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(&home, home.join("all")).unwrap();
            let app = here(Rights {
                read: Some(Folder::Documents),
                ..Rights::default()
            });
            assert!(app.prepare(&moved(&home.join("all"))).is_err());
        }
        fs::remove_dir_all(at).unwrap();
    }

    #[test]
    fn an_app_makes_no_files_beside_itself() {
        let at = folder("beside");
        let write = Rights {
            write: Some(Folder::Documents),
            ..Rights::default()
        };
        let here = Here::find(&laid(&at.join("Documents/tools"), &app(write))).unwrap();
        assert!(here.prepare(&places(&at)).is_err());
        fs::remove_dir_all(at).unwrap();
    }

    #[test]
    fn files_go_only_into_the_folder_of_the_app() {
        for path in ["", "../x", "/x", "a/../../x", "C:x", "C:/x", "a\\x"] {
            assert!(!plain(path), "{path}");
        }
        assert!(plain("a/b c/ä.txt"));
        let at = folder("outside");
        fs::write(at.join("app-secret"), "x").unwrap();
        let mut told = app(Rights::default());
        told.files = vec!["../../app-secret".into()];
        let here = Here::find(&laid(&at, &told)).unwrap();
        assert!(here.prepare(&places(&at)).is_err());
        fs::remove_dir_all(at).unwrap();
    }

    #[test]
    fn the_service_and_its_settings_stand_outside_the_data() {
        let at = folder("service");
        let mut told = app(Rights {
            service: Some("db.json".into()),
            edit: Some(Folder::Data),
            ..Rights::default()
        });
        let settings = br#"{"path":"{data}/notes.db","more":[1,"{data}"]}"#;
        told.sha256.service = Some(digest(b"service"));
        told.sha256.settings = Some(digest(settings));
        let exe = laid(&at, &told);
        fs::write(at.join("app").join(file("service", SYSTEM)), "service").unwrap();
        fs::write(at.join("app/service.json"), settings).unwrap();
        let here = Here::find(&exe).unwrap();
        assert!(here.checked().is_ok());
        let flags = words(here.prepare(&places(&at)).unwrap());
        let path = PathBuf::from(flags.last().unwrap());
        assert!(path.starts_with(at.join("cache")) && !path.starts_with(at.join("data")));
        assert_eq!(fs::read(&path).unwrap(), b"service");
        let kept: serde_json::Value = serde_json::from_slice(
            &fs::read(path.with_file_name("kscript-services.json")).unwrap(),
        )
        .unwrap();
        assert_eq!(kept["more"][1], at.join("data").to_str().unwrap());
        fs::write(at.join("app/service.json"), "{}").unwrap();
        assert!(here.checked().is_err());
        fs::remove_dir_all(at).unwrap();
    }

    #[test]
    fn folders_that_a_person_moved_are_found() {
        let home = Path::new("/home/me");
        let dirs =
            "# made by xdg\nXDG_DESKTOP_DIR=\"$HOME/Tisch\"\nXDG_DOCUMENTS_DIR=\"/data/docs\"\n";
        assert_eq!(
            in_user_dirs(dirs, home, "XDG_DESKTOP_DIR"),
            Some("/home/me/Tisch".into())
        );
        assert_eq!(in_user_dirs(dirs, home, "XDG_PICTURES_DIR"), None);
        if cfg!(unix) {
            assert_eq!(
                in_user_dirs(dirs, home, "XDG_DOCUMENTS_DIR"),
                Some("/data/docs".into())
            );
        }
        let answer = "\r\nHKEY_CURRENT_USER\\Software\r\n    Personal    REG_EXPAND_SZ    %USERPROFILE%\\Documents\r\n";
        assert_eq!(in_answer(answer, home), Some(home.join("Documents")));
        assert_eq!(in_answer("ERROR", home), None);
    }

    // A launcher with a path is written on the computer it is for.
    #[cfg(unix)]
    #[test]
    fn a_launcher_quotes_the_path() {
        let entry = launcher(
            &app(Rights::default()),
            Some(Path::new("/opt/my $apps/100%")),
        )
        .unwrap();
        assert!(
            entry.contains("Exec=\"/opt/my \\\\$apps/100%%/Notes\"\n"),
            "{entry}"
        );
        let more = Path::new("/opt/a\nExec=other");
        assert!(launcher(&app(Rights::default()), Some(more)).is_err());
    }
}
