//! Optional, application-specific provider process. One private stdio channel
//! per worker. No listener, environment credentials or script-selected paths.
#![forbid(unsafe_code)]
mod ai;
mod client;
mod desktop;
mod flight;
mod identity;
mod jobs;
#[cfg(test)]
mod lab;
mod mail;
mod oidc;
mod private;
mod shared;
mod state;
mod storage;
mod tables;
mod tasks;
mod visits;
mod wire;

use serde::Deserialize;
use std::{
    fs,
    io::{self, Read, Write},
    path::Path,
    sync::{Arc, mpsc},
    thread,
};

type Reply = Result<Vec<String>, &'static str>;
/// A reply that can end with bytes.
type Answer = Result<wire::Frame, &'static str>;

/// A host sends this field before the operation of a read, so that nothing in
/// a `parallel` entry can write. Any script can send it too: it is a request
/// to refuse writes, never evidence that there are none.
const READ: &str = "read";

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct Config {
    database: Option<String>,
    #[serde(rename = "databaseCa")]
    database_ca: Option<String>,
    identity: Option<String>,
    #[serde(rename = "authThrottle", deserialize_with = "auth_throttle")]
    auth_throttle: Option<identity::AuthThrottle>,
    #[serde(rename = "recoveryOutbox")]
    recovery_outbox: Option<String>,
    #[serde(deserialize_with = "object")]
    accounts: Option<identity::Access>,
    #[serde(rename = "accountMail", deserialize_with = "object")]
    account_mail: Option<identity::MailSettings>,
    #[serde(deserialize_with = "object")]
    mail: Option<mail::Settings>,
    #[serde(deserialize_with = "object")]
    ai: Option<ai::Settings>,
    /// Without it `kscript-services-state.sqlite` beside the program.
    state: Option<String>,
    /// Without it `kscript-services-visits.sqlite` beside the program.
    visits: Option<String>,
    #[serde(deserialize_with = "object")]
    codes: Option<identity::Lifetimes>,
    #[serde(deserialize_with = "object")]
    tokens: Option<identity::TokenLimits>,
    jobs: Option<String>,
    #[serde(rename = "jobsCa")]
    jobs_ca: Option<String>,
    #[serde(rename = "jobsName")]
    jobs_name: Option<String>,
    #[serde(deserialize_with = "shared::config")]
    shared: Option<shared::Config>,
    crypto: bool,
    desktop: Option<desktop::Desktop>,
    oidc: Option<oidc::Settings>,
    origins: Vec<String>,
}

// An omitted policy uses the defaults. Reject null and positional arrays
// that Serde would otherwise accept for an optional two-field struct.
fn auth_throttle<'de, D: serde::Deserializer<'de>>(
    input: D,
) -> Result<Option<identity::AuthThrottle>, D::Error> {
    struct Policy;
    impl<'de> serde::de::Visitor<'de> for Policy {
        type Value = identity::AuthThrottle;
        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("an authThrottle object")
        }
        fn visit_map<M: serde::de::MapAccess<'de>>(self, map: M) -> Result<Self::Value, M::Error> {
            Self::Value::deserialize(serde::de::value::MapAccessDeserializer::new(map))
        }
    }
    input.deserialize_map(Policy).map(Some)
}

/// As `auth_throttle`, for settings that turn something on: only an object.
fn object<'de, D: serde::Deserializer<'de>, T: serde::de::DeserializeOwned>(
    input: D,
) -> Result<Option<T>, D::Error> {
    let fields = serde_json::Map::deserialize(input)?;
    serde_json::from_value(serde_json::Value::Object(fields))
        .map(Some)
        .map_err(serde::de::Error::custom)
}

struct Services {
    database: Option<storage::Storage>,
    identity: Option<identity::Identity>,
    jobs: Option<jobs::Jobs>,
    shared: Option<shared::Shared>,
    crypto: bool,
    desktop: Option<desktop::Desktop>,
    client: Option<client::Client>,
    later: client::Later,
    oidc: Option<oidc::Oidc>,
    mail: mail::Mail,
    ai: ai::Ai,
    tasks: tasks::Tasks,
    visits: visits::Visits,
}

fn config(path: &Path) -> Result<Config, &'static str> {
    let meta = path.symlink_metadata().map_err(|_| "configuration")?;
    if !meta.is_file() || meta.len() > 65536 {
        return Err("configuration");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if meta.mode() & 0o077 != 0 || meta.nlink() != 1 {
            return Err("permissions");
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return Err("configuration");
        }
    }
    let mut bytes = vec![];
    fs::File::open(path)
        .and_then(|f| f.take(65537).read_to_end(&mut bytes))
        .map_err(|_| "configuration")?;
    if bytes.len() > 65536 {
        return Err("configuration");
    }
    serde_json::from_slice(&bytes).map_err(|_| "configuration")
}

impl Services {
    fn open(c: Config) -> Result<Self, &'static str> {
        let accounts = c.recovery_outbox.is_some()
            || c.auth_throttle.is_some()
            || c.accounts.is_some()
            || c.account_mail.is_some()
            || c.codes.is_some()
            || c.tokens.is_some();
        if accounts && c.identity.is_none() {
            return Err("configuration");
        }
        if c.database_ca.is_some() && c.database.is_none() {
            return Err("configuration");
        }
        if (c.jobs_ca.is_some() || c.jobs_name.is_some()) && c.jobs.is_none() {
            return Err("configuration");
        }
        // Application SQL of the same user could read and change what the
        // provider keeps for itself.
        let shared = c.shared.as_ref();
        if let Some(database) = &c.database
            && [c.jobs.as_ref(), shared.and_then(|s| s.url.as_ref())]
                .into_iter()
                .flatten()
                .any(|own| storage::pg::same(own, database))
        {
            return Err("configuration");
        }
        // Never share a session or worker database with application SQL.
        let mut paths = std::collections::HashSet::new();
        for file in [
            c.state.as_ref(),
            c.visits.as_ref(),
            c.identity.as_ref(),
            c.jobs.as_ref(),
            c.database.as_ref(),
            shared.and_then(|s| s.path.as_ref()),
        ]
        .into_iter()
        .flatten()
        {
            if !paths.insert(file) {
                return Err("configuration");
            }
        }
        if c.oidc.is_some() && c.identity.is_none() {
            return Err("configuration");
        }
        let state = state::State::new(c.state.unwrap_or_default().into());
        let ai = ai::Ai::open(c.ai, state.clone())?;
        let later = client::Later::new(state.clone());
        let mail = mail::Mail::open(c.mail, state)?;
        let account_mail = match c.account_mail {
            None => None,
            Some(settings) => {
                let name = settings.mailer.as_deref();
                let mailer = name.map(|name| mail.sender(name)).transpose()?.flatten();
                Some((settings, mailer))
            }
        };
        let identity = c
            .identity
            .as_deref()
            .map(|path| {
                identity::Identity::open(path, c.auth_throttle.unwrap_or_default())?
                    .with_recovery_outbox(c.recovery_outbox.as_deref())?
                    .with_accounts(c.accounts, account_mail, c.codes)?
                    .with_tokens(c.tokens)
            })
            .transpose()?;
        let oidc = match (c.oidc, &identity) {
            (Some(settings), Some(identity)) => {
                Some(oidc::Oidc::open(settings, identity.connection())?)
            }
            _ => None,
        };
        Ok(Self {
            identity,
            oidc,
            mail,
            ai,
            later,
            visits: visits::Visits::new(c.visits.unwrap_or_default().into()),
            tasks: tasks::Tasks::default(),
            jobs: c
                .jobs
                .map(|url| {
                    jobs::Jobs::open_with(jobs::Place {
                        url,
                        ca: c.jobs_ca,
                        name: c.jobs_name,
                    })
                })
                .transpose()?,
            shared: c.shared.map(shared::Shared::open).transpose()?,
            database: c
                .database
                .as_deref()
                .map(|url| storage::Storage::open_with(url, c.database_ca.as_deref()))
                .transpose()?,
            crypto: c.crypto,
            desktop: c.desktop,
            client: if c.origins.is_empty() {
                None
            } else {
                Some(client::Client::open(&c.origins)?)
            },
        })
    }

    /// Any frame. Only requests to other servers take and return bytes.
    fn answer(
        &mut self,
        args: &[String],
        data: Option<Vec<u8>>,
        flight: Option<&Arc<flight::Flight>>,
    ) -> Answer {
        let named = match args {
            [mark, rest @ ..] if mark == READ => read(rest)?,
            _ => args,
        };
        match named.first().map(String::as_str) {
            Some("http.requestBytes") => {
                return self.client.as_mut().ok_or("denied")?.bytes(
                    named,
                    data.unwrap_or_default(),
                    flight,
                );
            }
            Some("http.start") => {
                let client = self.client.as_ref().ok_or("denied")?;
                return self.later.start(client, named, data.unwrap_or_default());
            }
            Some("http.wait") if data.is_none() => {
                self.client.as_ref().ok_or("denied")?;
                return self.later.wait(named, flight);
            }
            _ => {}
        }
        if data.is_some() {
            return Err("input");
        }
        self.call(args, flight).map(|values| (values, None))
    }

    /// `flight` is set for a read the host may stop.
    fn call(&mut self, args: &[String], flight: Option<&Arc<flight::Flight>>) -> Reply {
        let args = match args {
            [mark, rest @ ..] if mark == READ => read(rest)?,
            _ => args,
        };
        let (domain, _) = args
            .first()
            .and_then(|s| s.split_once('.'))
            .ok_or("operation")?;
        match domain {
            "desktop" => self.desktop.as_ref().ok_or("denied")?.call(args),
            "auth" => self.identity.as_mut().ok_or("denied")?.call(args),
            "oidc" => self.oidc.as_mut().ok_or("denied")?.call(
                args,
                self.identity.as_mut().ok_or("denied")?.connection_mut(),
            ),
            "crypto" if self.crypto => identity::crypto(args),
            "queue" => self.jobs.as_mut().ok_or("denied")?.call(args),
            "shared" => self.shared.as_mut().ok_or("denied")?.call(args),
            "sql" => self.database.as_mut().ok_or("denied")?.run(args, flight),
            "http" => self.client.as_mut().ok_or("denied")?.run(args, flight),
            "mail" => self.mail.call(args, &mut self.tasks, self.jobs.as_mut()),
            "ai" => self.ai.call(args),
            "task" => self.tasks.call(args),
            "visit" => self.visits.call(args),
            _ => Err("denied"),
        }
    }
}

/// The operations a marked frame may name. Storage runs every `sql.query`
/// where the database refuses writes, marked or not. The grants and checks of
/// an unmarked frame still follow.
fn read(fields: &[String]) -> Result<&[String], &'static str> {
    let listed = match fields {
        [op, ..] if op == "sql.query" || op == "http.wait" => true,
        [op, method, rest @ ..]
            if ["http.request", "http.requestBytes", "http.start"].contains(&op.as_str()) =>
        {
            // After the address, two limits and the body. Some servers run
            // the method named in one of these headers instead.
            let mut names = rest.iter().skip(4).step_by(2);
            matches!(method.as_str(), "GET" | "HEAD")
                && !names.any(|name| {
                    [
                        "x-http-method-override",
                        "x-http-method",
                        "x-method-override",
                    ]
                    .iter()
                    .any(|other| name.eq_ignore_ascii_case(other))
                })
        }
        _ => false,
    };
    if listed { Ok(fields) } else { Err("read_only") }
}

/// One reply per frame, in order. A second thread reads the frames, so that a
/// cancel can arrive while its read runs. It hands over one at a time and
/// holds at most one more.
fn serve(
    mut input: impl Read + Send + 'static,
    mut output: impl Write,
    services: &mut Services,
) -> Result<(), &'static str> {
    let (jobs, next) = mpsc::sync_channel(0);
    thread::Builder::new()
        .spawn(move || {
            let mut intake = flight::Intake::default();
            let broken = loop {
                match wire::read(&mut input) {
                    Ok(Some((fields, data))) => {
                        if jobs.send(Ok(intake.accept(fields, data))).is_err() {
                            return;
                        }
                    }
                    Ok(None) => return,
                    Err(code) => break code,
                }
            };
            // Stop the read first: nobody takes the error while it runs.
            drop(intake);
            let _ = jobs.send(Err(broken));
        })
        .map_err(|_| "io")?;
    for job in next {
        wire::write(&mut output, job?.run(services))?;
        if services.database.as_ref().is_some_and(|db| db.lost())
            || services.jobs.as_ref().is_some_and(|jobs| jobs.lost())
            || services.shared.as_ref().is_some_and(|state| state.lost())
        {
            return Err("database_unavailable");
        }
    }
    Ok(())
}

fn run() -> Result<(), &'static str> {
    if std::env::args_os().len() != 1 {
        return Err("arguments");
    }
    let path = std::env::current_exe()
        .map_err(|_| "configuration")?
        .with_file_name("kscript-services.json");
    let mut settings = config(&path)?;
    let beside = |name| path.with_file_name(name).display().to_string();
    let state = &mut settings.state;
    state.get_or_insert_with(|| beside("kscript-services-state.sqlite"));
    let visits = &mut settings.visits;
    visits.get_or_insert_with(|| beside("kscript-services-visits.sqlite"));
    let mut services = Services::open(settings)?;
    serve(io::stdin(), io::stdout().lock(), &mut services)
}

fn main() {
    if let Err(code) = run() {
        eprintln!("KScript service unavailable ({code})");
        std::process::exit(1);
    }
}

#[cfg(test)]
#[path = "../../tests/service_bytes.rs"]
mod bytes;
#[cfg(test)]
#[path = "../../tests/service_cancel.rs"]
mod cancel;
#[cfg(test)]
#[path = "../../tests/service_reads.rs"]
mod reads;
