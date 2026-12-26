//! The models that the operator set up. A program names an entry and never a
//! server or a key.
use super::{claude, completions, ollama};
use crate::{client, jobs::slug, private::Secret};
use serde::Deserialize;
use std::{
    collections::BTreeMap,
    io::Read,
    path::Path,
    process::{Command, Stdio},
    sync::{Mutex, mpsc},
    thread,
    time::{Duration, Instant},
};

const BAD: &str = "configuration";
const MAX_TOKENS: u32 = 128_000;
/// Without a limit of the operator.
pub(super) const TOKENS: u32 = 16_000;
const ANT_TIME: Duration = Duration::from_secs(5);
/// A token of `ant` lives longer. A new sign-in counts after this time.
const ANT_KEEP: Duration = Duration::from_secs(300);
const ANT_MOST: u64 = 16 * 1024;

fn sixty() -> u32 {
    60
}

/// `ai` in the configuration.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    /// `fake` or the name of one of the `models`.
    default: Option<String>,
    #[serde(default = "sixty")]
    max_per_minute: u32,
    #[serde(default)]
    models: BTreeMap<String, Model>,
}

#[derive(Deserialize, Clone, Copy, PartialEq)]
#[serde(rename_all = "lowercase")]
pub(super) enum Adapter {
    Claude,
    Completions,
    Ollama,
    Fake,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Model {
    adapter: Adapter,
    key: Option<String>,
    key_file: Option<String>,
    key_env: Option<String>,
    /// The variable of a token that `claude` takes in place of a key.
    token_env: Option<String>,
    ant: Option<String>,
    origin: Option<String>,
    origin_env: Option<String>,
    path: Option<String>,
    model: Option<String>,
    model_env: Option<String>,
    #[serde(default)]
    models: Vec<String>,
    max_tokens: Option<u32>,
    retries: Option<u32>,
    fallbacks: Option<bool>,
    context: Option<u32>,
}

/// What a request carries to be let in.
pub(super) enum Key {
    None,
    Secret(Secret),
    /// Sent as `Authorization: Bearer`, where a key of `claude` is not.
    Token(Secret),
    Ant(Ant),
}

pub(super) struct Entry {
    pub adapter: Adapter,
    pub origin: String,
    pub path: String,
    pub key: Key,
    pub model: String,
    /// Others that a program may ask for.
    models: Vec<String>,
    pub max_tokens: u32,
    /// The most that a program may ask for.
    pub retries: u32,
    pub fallbacks: Option<bool>,
    pub context: Option<u32>,
}

pub(super) struct Models {
    pub default: Option<String>,
    pub per_minute: u32,
    pub entries: BTreeMap<String, Entry>,
}

fn variable(name: &str) -> Result<String, &'static str> {
    std::env::var(name).map_err(|_| BAD)
}

/// One of the two, or none.
fn either(value: Option<String>, name: Option<String>) -> Result<Option<String>, &'static str> {
    match (value, name) {
        (Some(_), Some(_)) => Err(BAD),
        (value, None) => Ok(value),
        (None, Some(name)) => variable(&name).map(Some),
    }
}

fn model_id(text: &str) -> bool {
    (1..=200).contains(&text.len()) && client::header(text)
}

impl Models {
    pub(super) fn new(settings: Settings) -> Result<Self, &'static str> {
        let mut entries = BTreeMap::new();
        for (name, model) in settings.models {
            if !slug(&name, 32) || name == "fake" {
                return Err(BAD);
            }
            entries.insert(name, Entry::new(model)?);
        }
        let known = settings.default.as_ref();
        if !(1..=100_000).contains(&settings.max_per_minute)
            || !known.is_none_or(|name| name == "fake" || entries.contains_key(name))
        {
            return Err(BAD);
        }
        Ok(Self {
            default: settings.default,
            per_minute: settings.max_per_minute,
            entries,
        })
    }

    /// Whether every question is answered by `ai.fake`, whatever entry it names.
    pub(super) fn fake(&self) -> bool {
        self.default.as_deref().is_some_and(|name| {
            name == "fake"
                || self
                    .entries
                    .get(name)
                    .is_some_and(|e| e.adapter == Adapter::Fake)
        })
    }
}

impl Entry {
    fn new(model: Model) -> Result<Self, &'static str> {
        let adapter = model.adapter;
        let (origin, path, id) = match adapter {
            Adapter::Claude => (Some(claude::ORIGIN), claude::PATH, Some(claude::MODEL)),
            Adapter::Completions => (None, completions::PATH, None),
            Adapter::Ollama => (Some(ollama::ORIGIN), ollama::PATH, None),
            Adapter::Fake => (Some(ollama::ORIGIN), "/", Some("fake")),
        };
        let ours = |text: Option<&str>| text.map(str::to_owned);
        let origin = either(model.origin, model.origin_env)?
            .or(ours(origin))
            .ok_or(BAD)?;
        let id = either(model.model, model.model_env)?
            .or(ours(id))
            .ok_or(BAD)?;
        // HTTPS, or plain HTTP to a numeric address of this machine.
        let sound =
            client::address(&origin).is_ok_and(|url| url.origin().ascii_serialization() == origin);
        let path = match model.path {
            Some(path) if adapter == Adapter::Completions && path.starts_with('/') => path,
            Some(_) => return Err(BAD),
            None => path.to_owned(),
        };
        let secret = Secret::new(model.key, model.key_file, model.key_env)?;
        let token = Secret::new(None, None, model.token_env)?;
        let key = match (secret, token, model.ant) {
            (Some(secret), None, None) if client::header(&secret.read()?) => Key::Secret(secret),
            (None, Some(token), None)
                if adapter == Adapter::Claude && client::header(&token.read()?) =>
            {
                Key::Token(token)
            }
            (None, None, Some(path)) if adapter == Adapter::Claude => Key::Ant(Ant::new(path)?),
            (None, None, None) if adapter != Adapter::Claude => Key::None,
            _ => return Err(BAD),
        };
        let max_tokens = model.max_tokens.unwrap_or(TOKENS);
        let retries = model.retries.unwrap_or(5);
        if !sound
            || client::address(&format!("{origin}{path}")).is_err()
            || !model_id(&id)
            || !model.models.iter().all(|id| model_id(id))
            || !(1..=MAX_TOKENS).contains(&max_tokens)
            || retries > 5
            || (model.fallbacks.is_some() && adapter != Adapter::Claude)
            || (model.context.is_some() && adapter != Adapter::Ollama)
            || model
                .context
                .is_some_and(|n| !(256..=16_000_000).contains(&n))
        {
            return Err(BAD);
        }
        Ok(Self {
            adapter,
            origin,
            path,
            key,
            model: id,
            models: model.models,
            max_tokens,
            retries,
            fallbacks: model.fallbacks,
            context: model.context,
        })
    }

    pub(super) fn allows(&self, model: &str) -> bool {
        self.model == model || self.models.iter().any(|other| other == model)
    }
}

/// The sign-in of the `ant` command, for the machine of a developer.
pub(super) struct Ant {
    path: String,
    token: Mutex<Option<(String, Instant)>>,
}

impl Ant {
    fn new(path: String) -> Result<Self, &'static str> {
        let ant = Self {
            path,
            token: Mutex::new(None),
        };
        if ant.sound() { Ok(ant) } else { Err(BAD) }
    }

    /// A regular file at an absolute path that nobody else can replace, so
    /// that no other program gets the chance to answer.
    fn sound(&self) -> bool {
        let path = Path::new(&self.path);
        let Ok(meta) = path.symlink_metadata() else {
            return false;
        };
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            if meta.mode() & 0o022 != 0 || meta.mode() & 0o111 == 0 {
                return false;
            }
        }
        #[cfg(windows)]
        {
            use std::os::windows::fs::MetadataExt;
            if meta.file_attributes() & 0x400 != 0 {
                return false;
            }
        }
        path.is_absolute() && meta.is_file()
    }

    pub(super) fn token(&self) -> Result<String, &'static str> {
        // Held while it is asked for, so that one of many threads asks.
        let mut kept = self.token.lock().map_err(|_| "auth")?;
        if let Some((token, at)) = kept.as_ref()
            && at.elapsed() < ANT_KEEP
        {
            return Ok(token.clone());
        }
        let token = self.ask()?;
        *kept = Some((token.clone(), Instant::now()));
        Ok(token)
    }

    /// After the server refused `old`. A thread that already has a newer one
    /// keeps it.
    pub(super) fn forget(&self, old: &str) {
        if let Ok(mut kept) = self.token.lock()
            && kept.as_ref().is_some_and(|(token, _)| token == old)
        {
            *kept = None;
        }
    }

    fn ask(&self) -> Result<String, &'static str> {
        if !self.sound() {
            return Err(BAD);
        }
        let mut command = Command::new(&self.path);
        command
            .args(["auth", "print-credentials", "--access-token"])
            .env_clear()
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        // It keeps the sign-in in the folder of the user. Nothing else is
        // passed on.
        if let Some(home) = std::env::home_dir() {
            command.env(if cfg!(windows) { "USERPROFILE" } else { "HOME" }, home);
        }
        #[cfg(windows)]
        for name in ["SystemRoot", "APPDATA", "LOCALAPPDATA"] {
            if let Some(value) = std::env::var_os(name) {
                command.env(name, value);
            }
        }
        let mut child = command.spawn().map_err(|_| "auth")?;
        let output = child.stdout.take().ok_or("auth")?;
        let (send, read) = mpsc::sync_channel(1);
        thread::spawn(move || {
            let mut data = vec![];
            let whole = output.take(ANT_MOST + 1).read_to_end(&mut data).is_ok();
            let _ = send.send(whole.then_some(data));
        });
        let until = Instant::now() + ANT_TIME;
        let data = read.recv_timeout(ANT_TIME).ok().flatten();
        let mut ended = None;
        while data.is_some() && ended.is_none() && Instant::now() < until {
            ended = child.try_wait().map_err(|_| "auth")?;
            if ended.is_none() {
                thread::sleep(Duration::from_millis(10));
            }
        }
        if ended.is_none() {
            let _ = child.kill();
            let _ = child.wait();
        }
        let data = data.filter(|data| data.len() as u64 <= ANT_MOST);
        let text = data
            .and_then(|data| String::from_utf8(data).ok())
            .ok_or("auth")?;
        let token = text.trim_end_matches(['\r', '\n']);
        if !ended.is_some_and(|status| status.success())
            || token.is_empty()
            || !client::header(token)
        {
            return Err("auth");
        }
        Ok(token.to_owned())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    fn open(settings: Value) -> Result<Models, &'static str> {
        Models::new(serde_json::from_value(settings).map_err(|_| BAD)?)
    }

    fn one(entry: Value) -> Result<Entry, &'static str> {
        let mut models = open(json!({"default": "main", "models": {"main": entry}}))?;
        Ok(models.entries.remove("main").unwrap())
    }

    #[test]
    fn an_entry_has_one_key_and_a_safe_address() {
        let claude = one(json!({"adapter": "claude", "key": "k"})).unwrap();
        assert_eq!(claude.origin, claude::ORIGIN);
        assert!(claude.allows(claude::MODEL) && !claude.allows("other"));
        assert_eq!(claude.max_tokens, TOKENS);
        let more = json!({"adapter": "claude", "key": "k", "model": "a", "models": ["b"]});
        let more = one(more).unwrap();
        assert!(more.allows("a") && more.allows("b") && !more.allows(claude::MODEL));
        let local = json!({"adapter": "ollama", "model": "m", "context": 8192});
        assert_eq!(one(local).unwrap().origin, ollama::ORIGIN);
        let token = one(json!({"adapter": "claude", "tokenEnv": "CARGO_PKG_NAME"})).unwrap();
        assert!(matches!(token.key, Key::Token(_)));
        let path = json!({"adapter": "completions", "origin": "https://ai.books.example", "path": "/api/v1/chat/completions", "model": "m"});
        assert!(one(path).is_ok());
        for bad in [
            json!({"adapter": "claude"}),
            json!({"adapter": "claude", "key": "k", "keyFile": "/k"}),
            json!({"adapter": "claude", "key": "k", "ant": "/bin/sh"}),
            json!({"adapter": "claude", "key": "a b"}),
            json!({"adapter": "claude", "keyEnv": "KSCRIPT_NO_SUCH_VARIABLE"}),
            json!({"adapter": "claude", "tokenEnv": "KSCRIPT_NO_SUCH_VARIABLE"}),
            json!({"adapter": "claude", "key": "k", "tokenEnv": "CARGO_PKG_NAME"}),
            json!({"adapter": "ollama", "model": "m", "tokenEnv": "CARGO_PKG_NAME"}),
            json!({"adapter": "claude", "key": "k", "modelEnv": "KSCRIPT_NO_SUCH_VARIABLE"}),
            json!({"adapter": "claude", "key": "k", "origin": "http://ai.books.example"}),
            json!({"adapter": "claude", "key": "k", "origin": "http://localhost:8080"}),
            json!({"adapter": "claude", "key": "k", "origin": "https://ai.books.example/v1"}),
            json!({"adapter": "claude", "key": "k", "path": "/other"}),
            json!({"adapter": "claude", "key": "k", "maxTokens": 128001}),
            json!({"adapter": "claude", "key": "k", "retries": 6}),
            json!({"adapter": "claude", "key": "k", "model": ""}),
            json!({"adapter": "claude", "key": "k", "context": 8192}),
            json!({"adapter": "claude", "key": "k", "timeout": 1}),
            json!({"adapter": "completions", "model": "m"}),
            json!({"adapter": "completions", "origin": "https://ai.books.example"}),
            json!({"adapter": "completions", "origin": "https://ai.books.example", "model": "m", "path": "/a#b"}),
            json!({"adapter": "ollama"}),
            json!({"adapter": "ollama", "model": "m", "fallbacks": true}),
            json!({"adapter": "other", "key": "k"}),
        ] {
            assert!(one(bad.clone()).is_err(), "{bad}");
        }
        let fake = |settings: Value| open(settings).map(|models| models.fake());
        assert_eq!(fake(json!({})), Ok(false));
        assert_eq!(fake(json!({"default": "fake"})), Ok(true));
        assert_eq!(
            fake(json!({"default": "t", "models": {"t": {"adapter": "fake"}}})),
            Ok(true)
        );
        assert!(fake(json!({"default": "none"})).is_err());
        assert!(fake(json!({"maxPerMinute": 0})).is_err());
        assert!(fake(json!({"models": {"fake": {"adapter": "fake"}}})).is_err());
    }

    #[cfg(unix)]
    #[test]
    fn only_a_file_of_its_own_is_asked_for_a_token() {
        use std::{
            fs,
            os::unix::fs::{PermissionsExt, symlink},
        };
        let dir = crate::lab::folder("ant");
        let path = dir.join("ant");
        // It checks what it was given, and counts.
        let write = |then: &str| {
            let text = format!(
                "#!/bin/sh\n[ \"$*\" = 'auth print-credentials --access-token' ] || exit 1\n[ -n \"$HOME\" ] || exit 1\necho x >> '{}'\n{then}\n",
                dir.join("count").display()
            );
            // A new file: one that is being written cannot be started.
            let _ = fs::remove_file(&path);
            fs::write(&path, text).unwrap();
            fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).unwrap();
        };
        let count = || fs::read_to_string(dir.join("count")).map_or(0, |text| text.lines().count());
        let ant = |path: &Path| Ant::new(path.to_str().unwrap().to_owned());
        assert!(ant(&path).is_err());
        write("echo one");
        let known = ant(&path).unwrap();
        assert_eq!(known.token().unwrap(), "one");
        write("echo two");
        assert_eq!(known.token().unwrap(), "one");
        assert_eq!(count(), 1);
        known.forget("another");
        assert_eq!(known.token().unwrap(), "one");
        known.forget("one");
        assert_eq!(known.token().unwrap(), "two");
        for bad in [
            "echo one; echo two",
            "echo 'a b'",
            "exit 0",
            "echo one; exit 1",
            "head -c 20000 /dev/zero | tr '\\0' a",
        ] {
            write(bad);
            assert_eq!(ant(&path).unwrap().token(), Err("auth"), "{bad}");
        }
        write("sleep 60");
        let start = Instant::now();
        assert_eq!(ant(&path).unwrap().token(), Err("auth"));
        assert!(start.elapsed() < Duration::from_secs(20));
        let link = dir.join("link");
        symlink(&path, &link).unwrap();
        assert!(ant(&link).is_err());
        assert!(ant(Path::new("ant")).is_err());
        assert!(ant(&dir).is_err());
        // Another user could put a different program there.
        fs::set_permissions(&path, fs::Permissions::from_mode(0o722)).unwrap();
        assert!(ant(&path).is_err());
        fs::remove_dir_all(dir).unwrap();
    }
}
