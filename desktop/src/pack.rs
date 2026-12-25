//! `kscript build --app`: puts a script's program and this one into something a
//! person opens with a double click. The host hands over the settings as they
//! stand in `kscript.json`, and all that is wrong with them is said here.
mod icon;
mod pe;
pub mod sign;

use crate::app::{self, App, Digests, Folder, Rights, Tool};
use serde::Deserialize;
use std::{
    fs, io,
    path::{Path, PathBuf},
};

/// Everything in the `files` of an app together.
const FILES: u64 = 512 * 1024 * 1024;
const ICON: u64 = 8 * 1024 * 1024;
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

/// What a project keeps for itself: `.env`, `.env.NAME`, `NAME.env`, `.envrc`
/// and the copies that editors and people make of them, such as `live.env.bak`.
/// The rule is that of `build.files` in kscript-lang.
fn private(path: &Path) -> bool {
    let name = path.file_name().unwrap_or_default().to_string_lossy();
    let name = name.to_ascii_lowercase();
    let name = name.trim_matches('#');
    let env = |part: &str| {
        let more = part.strip_prefix("env");
        let more = more.map(|more| more.strip_prefix("rc").unwrap_or(more));
        more.is_some_and(|more| !more.starts_with(char::is_alphabetic))
    };
    name != ".env.example" && name.split('.').skip(1).any(env)
}

/// The same for a path that "files" names, with the folders on its way. A
/// system can open a file under another name too, so the real one counts.
fn kept(root: &Path, from: &Path) -> bool {
    let (root, from) = (app::real(root), app::real(from));
    let own = from.strip_prefix(&root).unwrap_or(&from);
    own.ancestors().any(private)
}

fn withheld(path: &Path) -> String {
    format!(
        "{} holds settings that are not for other people. Everybody who gets the app can read its files, so leave it out of \"files\"",
        path.display()
    )
}

fn copy_all(from: &Path, to: &Path, left: &mut u64) -> Result<()> {
    let fault = |path: &Path| {
        format!(
            "{} could not be copied. Files of an app are plain files and folders",
            path.display()
        )
    };
    if private(from) {
        return Err(withheld(from));
    }
    let meta = fs::symlink_metadata(from).map_err(|_| fault(from))?;
    if meta.is_dir() {
        fs::create_dir_all(to).map_err(|_| fault(to))?;
        let entries = fs::read_dir(from).map_err(|_| fault(from))?;
        for entry in entries {
            let entry = entry.map_err(|_| fault(from))?;
            // How the Finder shows a folder.
            if entry.file_name() == ".DS_Store" {
                continue;
            }
            copy_all(&entry.path(), &to.join(entry.file_name()), left)?;
        }
        return Ok(());
    }
    if !meta.is_file() {
        return Err(fault(from));
    }
    *left = left
        .checked_sub(meta.len())
        .ok_or("The \"files\" of an app have up to 512 MB together")?;
    if let Some(folder) = to.parent() {
        fs::create_dir_all(folder).map_err(|_| fault(to))?;
    }
    fs::copy(from, to).map(drop).map_err(|_| fault(from))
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
    let settings = match &rights.service {
        Some(given) => {
            let bytes = load(&inside(&asked.root, given, "service")?)?;
            let value: serde_json::Value = serde_json::from_slice(&bytes).map_err(|_| {
                format!("{given} holds the settings of kscript-services, and is not JSON")
            })?;
            if secret(&value) {
                said.push(format!("Careful: {given} holds a password or the address of a database with one. Everybody who gets the app can read it."));
            }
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
    let parts = Parts {
        target,
        image: &image,
        program: load(&asked.program)?,
        window: load(&asked.window)?,
        services: settings,
        root: &asked.root,
        out: &asked.out,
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
    lines.extend(said);
    lines.push(match target.system {
        "macos" => "Not signed by a developer. On another Mac, the first opening is blocked until the person allows it in System Settings, Privacy & Security.",
        "windows" => "Not signed by a developer. On another computer, Windows warns at the first opening: More info, Run anyway.",
        _ => "Send it as a .tar.gz file: a .zip file can lose the mark that lets it start.",
    }.into());
    if target.system != app::SYSTEM {
        lines.push("Not tried on this computer, as it is for another system.".into());
    }
    Ok(Packed { path, said: lines })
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
}

impl Parts<'_> {
    fn lay(mut self, to: &Path, mut app: App) -> Result<App> {
        let system = self.target.system;
        let mac = system == "macos";
        let (inside, programs) = if mac {
            (to.join("Contents/Resources"), to.join("Contents/MacOS"))
        } else {
            (to.join("app"), to.join("app"))
        };
        let mut left = FILES;
        for given in &app.files {
            let from = self::inside(self.root, given, "files")?;
            // It would be copied into itself.
            if app::real(self.out).starts_with(app::real(&from)) {
                return Err(format!(
                    "\"files\" names {given}, and the app is built in there. Name what it needs, or choose another folder with --out"
                ));
            }
            if kept(self.root, &from) {
                return Err(withheld(&from));
            }
            copy_all(&from, &inside.join("files").join(given), &mut left)?;
        }
        write(&inside.join("icon.png"), &self.image.png(256)?)?;
        let own = |name: &str| programs.join(app::file(name, system));
        if mac {
            self.program = sign::code(self.program, &format!("{}.program", app.id), None)?;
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
                sign::bundle(to, &app, self.window)?;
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
}
