//! The outbox and the thread that sends from it. The link, the sender and the
//! text come from the operator's configuration, never from a call: an imported
//! package must not be able to mail a code that leads to a server of its own.
use super::{Place, Purpose, address, db::Db, digest, is_token, private_directory};
use crate::{
    client,
    mail::{Mailer, Note, Outcome, Person},
    tasks::Stop,
};
use rusqlite::{Connection, OpenFlags};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    fs,
    io::{Read, Write},
    path::{Path, PathBuf},
    sync::{Arc, mpsc},
    thread,
    time::{Duration, Instant, UNIX_EPOCH},
};

const POLL: Duration = Duration::from_secs(5);
/// How long one try keeps a message to itself. A failed or interrupted try is
/// repeated after that, until the code ends.
const CLAIM_SECONDS: u64 = 30;
const SEND_TIMEOUT: Duration = Duration::from_secs(10);
const MAX_MESSAGE: u64 = 64 * 1024;
/// Nobody writes one message for so long.
const UNFINISHED: Duration = Duration::from_secs(60);
const ERROR_FILE: &str = "ks-mail-error.json";

/// `accountMail` in the configuration.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Settings {
    site: String,
    from: String,
    #[serde(default)]
    paths: Paths,
    #[serde(default)]
    texts: Texts,
    /// One of the mailers of `mail`. Without it the messages wait in the outbox
    /// for a program of the operator.
    pub mailer: Option<String>,
}

/// The page of the site that each link opens.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields, default)]
struct Paths {
    reset: String,
    sign_in: String,
    verify: String,
    address: String,
    recover: String,
    stop_recovery: String,
}

impl Default for Paths {
    fn default() -> Self {
        Self {
            reset: "/reset-password".into(),
            sign_in: "/sign-in".into(),
            verify: "/verify-address".into(),
            address: "/change-address".into(),
            recover: "/recover-account".into(),
            stop_recovery: "/stop-recovery".into(),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Text {
    subject: String,
    text: String,
}

#[derive(Deserialize, Default)]
#[serde(rename_all = "camelCase", deny_unknown_fields, default)]
struct Texts {
    reset: Option<Text>,
    sign_in: Option<Text>,
    verify: Option<Text>,
    address: Option<Text>,
    notice: Option<Text>,
    recover: Option<Text>,
    passkey_hint: Option<Text>,
    passkey_added: Option<Text>,
    passkey_removed: Option<Text>,
    passkey_recovered: Option<Text>,
    outside_added: Option<Text>,
}

impl Settings {
    fn check(&self) -> Result<(), &'static str> {
        let origin = |text: &str| {
            client::address(text).is_ok_and(|url| url.origin().ascii_serialization() == text)
        };
        let path = |text: &String| {
            text.len() <= 512
                && text.starts_with('/')
                && !text.starts_with("//")
                && text.bytes().all(|b| b.is_ascii_graphic())
                && !text.contains(['?', '#', '\\', '%'])
        };
        let text = |text: &Option<Text>, link: bool| {
            text.as_ref().is_none_or(|t| {
                (1..=256).contains(&t.subject.len())
                    && !t.subject.chars().any(char::is_control)
                    && (1..=8192).contains(&t.text.len())
                    && !t.text.contains('\0')
                    && t.text.contains("{link}") == link
            })
        };
        let (paths, texts) = (&self.paths, &self.texts);
        // A person who develops has no certificate and mails nobody.
        let site = self.site.starts_with("https://") && origin(&self.site)
            || self.mailer.is_none() && on_this_computer(&self.site);
        let sound = site
            && address(&self.from).is_ok()
            && [
                &paths.reset,
                &paths.sign_in,
                &paths.verify,
                &paths.address,
                &paths.recover,
                &paths.stop_recovery,
            ]
            .into_iter()
            .all(path)
            && [
                &texts.reset,
                &texts.sign_in,
                &texts.verify,
                &texts.address,
                &texts.recover,
                &texts.passkey_hint,
            ]
            .into_iter()
            .all(|t| text(t, true))
            // The owner of an account must be able to say no.
            && texts
                .recover
                .as_ref()
                .is_none_or(|t| t.text.contains("{stop}"))
            && [
                &texts.notice,
                &texts.passkey_added,
                &texts.passkey_removed,
                &texts.passkey_recovered,
                &texts.outside_added,
            ]
            .into_iter()
            .all(|t| text(t, false));
        if sound { Ok(()) } else { Err("configuration") }
    }
}

/// `http://localhost:8000`, `http://127.0.0.1:8000` or `http://[::1]:8000`.
pub(super) fn on_this_computer(site: &str) -> bool {
    let Some(host) = site.strip_prefix("http://") else {
        return false;
    };
    ["localhost", "127.0.0.1", "[::1]"].iter().any(|name| {
        host.strip_prefix(name).is_some_and(|rest| {
            rest.is_empty()
                || rest.strip_prefix(':').is_some_and(|port| {
                    port.parse::<u16>().is_ok_and(|number| {
                        number != 0 && number != 80 && number.to_string() == port
                    })
                })
        })
    })
}

pub(super) struct Mail {
    settings: Settings,
    sender: Option<mpsc::Sender<()>>,
    /// Only the message about a lost passkey says it.
    pub recovery_hours: i64,
}

impl Mail {
    /// Without a mailer nothing is sent, also where `settings` name one: the
    /// letters of this environment stay on this machine.
    pub fn open(
        settings: Settings,
        mailer: Option<Arc<Mailer>>,
        dir: &Path,
        store: &Place,
    ) -> Result<Self, &'static str> {
        settings.check()?;
        let sender = mailer
            .map(|mailer| {
                let sender = Sender {
                    dir: dir.to_owned(),
                    store: store.clone(),
                    mailer,
                };
                let (wake, woken) = mpsc::channel();
                thread::Builder::new()
                    .spawn(move || sender.run(&woken))
                    .map_err(|_| "unavailable")?;
                Ok::<_, &'static str>(wake)
            })
            .transpose()?;
        Ok(Self {
            settings,
            sender,
            recovery_hours: 0,
        })
    }

    pub fn site(&self) -> &str {
        &self.settings.site
    }

    /// Whether messages leave this computer.
    pub fn sends(&self) -> bool {
        self.sender.is_some()
    }

    fn words(&self, purpose: Purpose) -> (&str, &str) {
        let texts = &self.settings.texts;
        let (own, subject, text) = match purpose {
            Purpose::Reset => (
                &texts.reset,
                "Choose a new password for {site}",
                "Open this link to choose a new password for {site}:\n\n{link}\n\nIt works once, for {minutes} minutes. If you did not ask for it, ignore this message.",
            ),
            Purpose::SignIn => (
                &texts.sign_in,
                "Sign in to {site}",
                "Open this link in the browser where you asked for it to sign in to {site}:\n\n{link}\n\nIt works once, for {minutes} minutes. If you did not ask for it, ignore this message.",
            ),
            Purpose::Verify => (
                &texts.verify,
                "Confirm your address for {site}",
                "Open this link where you are signed in to {site}, to confirm that this address is yours:\n\n{link}\n\nIt works once, for {minutes} minutes. If you have no account there, ignore this message.",
            ),
            Purpose::Address => (
                &texts.address,
                "Confirm your new address for {site}",
                "Open this link where you are signed in to {site}, to use this address for your account:\n\n{link}\n\nIt works once, for {minutes} minutes. If you did not ask for it, ignore this message.",
            ),
            Purpose::Notice => (
                &texts.notice,
                "Your address at {site}",
                "Someone who is signed in to your account at {site} asked to use another address for it. The change happens when they confirm the new address. If this was not you, choose a new password now.",
            ),
            Purpose::Recover => (
                &texts.recover,
                "A lost passkey for {site}",
                "Someone asked for a way into your account at {site} without its passkey.\n\nIf this was not you, stop it now:\n\n{stop}\n\nSigning in with your passkey stops it too.\n\nIf it was you, keep this message. In {hours} hours, open this link in the browser where you asked, and add a new passkey:\n\n{link}\n\nIt then works once, for a day.",
            ),
            Purpose::PasskeyHint => (
                &texts.passkey_hint,
                "Your account at {site} opens with a passkey",
                "Your account at {site} has no password, and no link in a message opens it. Sign in with your passkey.\n\nIf you lost it, start here:\n\n{link}\n\nIf you did not ask for this message, ignore it.",
            ),
            Purpose::PasskeyAdded => (
                &texts.passkey_added,
                "A new passkey for {site}",
                "A passkey was added to your account at {site}. If this was not you, sign in, remove it on your account page and sign out everywhere.",
            ),
            Purpose::PasskeyRemoved => (
                &texts.passkey_removed,
                "A passkey was removed at {site}",
                "A passkey was removed from your account at {site}. If this was not you, sign in, look at the ones that are left and sign out everywhere.",
            ),
            Purpose::PasskeyRecovered => (
                &texts.passkey_recovered,
                "Your account at {site} has a new passkey",
                "The link for a lost passkey was used, and your account at {site} has a new one. Everybody who was signed in is signed out. If this was not you, someone reads your mail: tell the people who run {site}.",
            ),
            Purpose::OutsideAdded => (
                &texts.outside_added,
                "A new way to sign in to {site}",
                "An account of another service was connected to your account at {site}, and can now sign in to it. If this was not you, sign in, disconnect it on your account page and sign out everywhere.",
            ),
        };
        own.as_ref()
            .map_or((subject, text), |own| (&own.subject, &own.text))
    }
}

/// The file for the outbox. `carries` is the code, or the account's subject in
/// a notice. Times are in seconds. Without `mail` there is only the code.
pub(super) fn compose(
    mail: Option<&Mail>,
    purpose: Purpose,
    to: &str,
    carries: &str,
    now: i64,
    seconds: i64,
) -> String {
    composed(mail, purpose, to, (carries, None), now, seconds)
}

/// The message with two codes: one goes on, the other one says no.
pub(super) fn compose_recovery(
    mail: Option<&Mail>,
    to: &str,
    (code, stop): (&str, &str),
    now: i64,
    seconds: i64,
) -> String {
    composed(mail, Purpose::Recover, to, (code, Some(stop)), now, seconds)
}

fn composed(
    mail: Option<&Mail>,
    purpose: Purpose,
    to: &str,
    (carries, stop): (&str, Option<&str>),
    now: i64,
    seconds: i64,
) -> String {
    let kind = match purpose {
        Purpose::Reset => "password-reset-v1",
        Purpose::SignIn => "sign-in-v1",
        Purpose::Verify => "verify-address-v1",
        Purpose::Address => "change-address-v1",
        Purpose::Notice => "address-notice-v1",
        Purpose::Recover => "recover-account-v1",
        Purpose::PasskeyHint => "passkey-hint-v1",
        Purpose::PasskeyAdded => "passkey-added-v1",
        Purpose::PasskeyRemoved => "passkey-removed-v1",
        Purpose::PasskeyRecovered => "passkey-recovered-v1",
        Purpose::OutsideAdded => "outside-added-v1",
    };
    let mut message = json!({
        "kind": kind, "address": to, "expiresAt": (now + seconds) * 1000
    });
    if Purpose::NOTICES.contains(&purpose) {
        message["account"] = json!(carries);
    } else if purpose != Purpose::PasskeyHint {
        message["code"] = json!(carries);
    }
    if let Some(mail) = mail {
        let site = &mail.settings.site;
        let paths = &mail.settings.paths;
        let link = match purpose {
            Purpose::Reset => Some(&paths.reset),
            Purpose::SignIn => Some(&paths.sign_in),
            Purpose::Verify => Some(&paths.verify),
            Purpose::Address => Some(&paths.address),
            Purpose::Recover => Some(&paths.recover),
            _ => None,
        }
        .map(|path| format!("{site}{path}?code={carries}"))
        // This page asks for the address. The code would open nothing.
        .or_else(|| (purpose == Purpose::PasskeyHint).then(|| format!("{site}{}", paths.recover)));
        let stop = stop.map(|code| format!("{site}{}?code={code}", paths.stop_recovery));
        let host = site
            .trim_start_matches("https://")
            .trim_start_matches("http://");
        let fill = |text: &str| {
            text.replace("{site}", host)
                .replace("{minutes}", &(seconds / 60).to_string())
                .replace("{hours}", &mail.recovery_hours.to_string())
                .replace("{stop}", stop.as_deref().unwrap_or(""))
                .replace("{link}", link.as_deref().unwrap_or(""))
        };
        let (subject, text) = mail.words(purpose);
        message["from"] = json!(mail.settings.from);
        message["subject"] = json!(fill(subject));
        message["text"] = json!(fill(text));
        if let Some(link) = &link {
            message["link"] = json!(link);
        }
        if let Some(stop) = &stop {
            message["stop"] = json!(stop);
        }
    }
    message.to_string()
}

/// One name for the notice of an account, so that it can be found again.
pub(super) fn notice_key(subject: &str) -> String {
    digest(&format!("kscript.auth.notice.v1\0{subject}"))
}

pub(super) fn wake(mail: Option<&Mail>) {
    if let Some(wake) = mail.and_then(|mail| mail.sender.as_ref()) {
        let _ = wake.send(());
    }
}

fn file(dir: &Path, purpose: Purpose, key: &str, end: &str) -> PathBuf {
    dir.join(format!("ks-{}-{key}.{end}", purpose.name()))
}

fn create(path: &Path) -> std::io::Result<fs::File> {
    let mut options = fs::OpenOptions::new();
    options.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    options.open(path)
}

pub(super) fn publish(
    dir: &Path,
    purpose: Purpose,
    key: &str,
    message: &str,
) -> std::io::Result<()> {
    // The operator owns a dedicated directory outside all application file
    // grants. Publish the complete, synced file without overwriting a name.
    let pending = file(dir, purpose, key, "pending");
    let mut output = create(&pending)?;
    let result = output
        .write_all(message.as_bytes())
        .and_then(|()| output.sync_all());
    drop(output);
    let result = result.and_then(|()| fs::hard_link(&pending, file(dir, purpose, key, "json")));
    let _ = fs::remove_file(pending);
    result
}

/// Takes messages out of the outbox, also while a sender retries them.
pub(super) fn remove(dir: Option<&Path>, messages: &[(Purpose, String)]) {
    let Some(dir) = dir.filter(|dir| !messages.is_empty() && private_directory(dir).is_ok()) else {
        return;
    };
    for (purpose, key) in messages.iter().filter(|(_, key)| is_token(key)) {
        let _ = fs::remove_file(file(dir, *purpose, key, "json"));
    }
    for (path, purpose, key, claimed) in files(dir) {
        if claimed.is_some() && messages.iter().any(|(p, k)| *p == purpose && *k == key) {
            let _ = fs::remove_file(path);
        }
    }
}

/// Removes what a crash left behind: messages that ended and unfinished ones.
/// Another application may use the same directory, so the rest stays.
pub(super) fn tidy(dir: &Path) {
    for entry in fs::read_dir(dir).into_iter().flatten().flatten() {
        let path = entry.path();
        let unfinished = path
            .file_name()
            .and_then(|name| name.to_str()?.strip_suffix(".pending")?.strip_prefix("ks-"))
            .and_then(|name| name.rsplit_once('-'))
            .is_some_and(|(purpose, key)| Purpose::parse(purpose).is_some() && is_token(key));
        let old = || {
            let written = entry.metadata().and_then(|data| data.modified()).ok();
            written.is_some_and(|at| at.elapsed().is_ok_and(|age| age > UNFINISHED))
        };
        if unfinished && old() {
            let _ = fs::remove_file(path);
        }
    }
    for (path, ..) in files(dir) {
        let ended = read(&path)
            .and_then(|message| message["expiresAt"].as_u64())
            .is_some_and(|at| at <= seconds() * 1000);
        if ended {
            let _ = fs::remove_file(path);
        }
    }
}

/// Published and claimed messages: path, purpose, key and when it was claimed.
fn files(dir: &Path) -> Vec<(PathBuf, Purpose, String, Option<u64>)> {
    let Ok(entries) = fs::read_dir(dir) else {
        return vec![];
    };
    entries
        .filter_map(|entry| {
            let path = entry.ok()?.path();
            let (name, end) = path.file_name()?.to_str()?.split_once('.')?;
            let (purpose, key) = name.strip_prefix("ks-")?.rsplit_once('-')?;
            let claimed = match end.strip_suffix(".claim") {
                Some(at) => Some(at.parse().ok()?),
                None if end == "json" => None,
                None => return None,
            };
            let (purpose, key) = (Purpose::parse(purpose)?, key.to_owned());
            is_token(&key).then_some((path, purpose, key, claimed))
        })
        .collect()
}

fn seconds() -> u64 {
    crate::test_clock::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |time| time.as_secs())
}

fn read(path: &Path) -> Option<Value> {
    if !path.symlink_metadata().ok()?.is_file() {
        return None;
    }
    let mut text = String::new();
    fs::File::open(path)
        .ok()?
        .take(MAX_MESSAGE)
        .read_to_string(&mut text)
        .ok()?;
    serde_json::from_str(&text).ok()
}

/// Sends apart from the request, so that nobody can read from the time of an
/// answer whether a mail went out. Every worker has one. A rename decides who
/// sends a message.
struct Sender {
    dir: PathBuf,
    store: Place,
    mailer: Arc<Mailer>,
}

impl Sender {
    fn run(&self, woken: &mpsc::Receiver<()>) {
        // A server keeps one connection. A file is opened for each pass.
        let mut open = None;
        loop {
            self.pass(&mut open);
            match woken.recv_timeout(POLL) {
                Err(mpsc::RecvTimeoutError::Disconnected) => return,
                _ => while woken.try_recv().is_ok() {},
            }
        }
    }

    fn open(&self) -> Option<Db> {
        if self.store.on_server() {
            return Db::server(&self.store.server()).ok();
        }
        let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NOFOLLOW;
        Connection::open_with_flags(&self.store.url, flags)
            .ok()
            .inspect(crate::test_clock::apply)
            .map(Db::from)
    }

    fn pass(&self, open: &mut Option<Db>) {
        if !self.store.on_server() {
            *open = None;
        }
        for (path, purpose, key, claimed) in files(&self.dir) {
            // Read again for each message: sending the one before took time.
            let now = seconds();
            if claimed.is_some_and(|at| at <= now && at + CLAIM_SECONDS > now) {
                continue;
            }
            let Some(message) = read(&path) else { continue };
            if message["expiresAt"].as_u64().unwrap_or(0) <= now * 1000 {
                let _ = fs::remove_file(path);
                continue;
            }
            if open.is_none() {
                *open = self.open();
            }
            let Some(live) = open
                .as_ref()
                .and_then(|db| live(db, purpose, &key, &message))
            else {
                return;
            };
            if !live {
                // A new file can be ahead of its transaction. After a while
                // the code was used, replaced or never kept.
                let old = path
                    .metadata()
                    .and_then(|info| info.modified())
                    .is_ok_and(|at| at.elapsed().is_ok_and(|age| age.as_secs() > CLAIM_SECONDS));
                if old {
                    let _ = fs::remove_file(path);
                }
                continue;
            }
            let mine = file(&self.dir, purpose, &key, &format!("{now}.claim"));
            if fs::rename(&path, &mine).is_err() {
                continue;
            }
            let result = self.submit(&message);
            let error = self.dir.join(ERROR_FILE);
            let _ = fs::remove_file(&error);
            let (code, status) = match result {
                Ok(Outcome::Accepted) => {
                    let _ = fs::remove_file(mine);
                    continue;
                }
                Ok(Outcome::Refused(status)) => ("refused", Some(status)),
                Err(code) => (code, None),
            };
            if let Ok(mut file) = create(&error) {
                // The host reads no output of this process, so the operator
                // finds the last refusal here. It names nobody.
                let text = json!({"code": code, "status": status, "at": now * 1000});
                let _ = write!(file, "{text}");
            }
        }
    }

    fn submit(&self, message: &Value) -> Result<Outcome, &'static str> {
        let text = |name: &str| message[name].as_str().map(str::to_owned).ok_or("input");
        let person = |name: &str| {
            text(name).map(|email| Person {
                email,
                name: String::new(),
            })
        };
        let note = Note::plain(
            person("from")?,
            person("address")?,
            text("subject")?,
            text("text")?,
        );
        let until = Instant::now() + SEND_TIMEOUT;
        self.mailer.send(&note, until, &Stop::default())
    }
}

fn live(db: &Db, purpose: Purpose, key: &str, message: &Value) -> Option<bool> {
    let (sql, value) = match purpose {
        Purpose::Reset => (
            "SELECT EXISTS(SELECT 1 FROM password_resets WHERE digest=?1 AND expires_at>unixepoch())",
            key,
        ),
        Purpose::Recover => (
            "SELECT EXISTS(SELECT 1 FROM passkey_recoveries WHERE digest=?1 AND expires_at>unixepoch())",
            key,
        ),
        purpose if Purpose::NOTICES.contains(&purpose) => (
            "SELECT EXISTS(SELECT 1 FROM users WHERE subject=?1)",
            message["account"].as_str()?,
        ),
        _ => (
            "SELECT EXISTS(SELECT 1 FROM codes WHERE digest=?1 AND expires_at>unixepoch())",
            key,
        ),
    };
    db.query_row(sql, [value], |row| row.get(0)).ok()
}
