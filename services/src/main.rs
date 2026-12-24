//! Optional, application-specific provider process. One private stdio channel
//! per worker. No listener, environment credentials or script-selected paths.
#![forbid(unsafe_code)]
mod client;
mod desktop;
mod flight;
mod identity;
mod jobs;
mod oidc;
mod shared;
mod storage;
mod wire;

use serde::Deserialize;
use std::{
    fs,
    io::{self, Read, Write},
    path::Path,
    sync::{Arc, mpsc},
    thread,
    time::Instant,
};

type Reply = Result<Vec<String>, &'static str>;

/// A host sends this field before the operation of a read, so that nothing in
/// a `parallel` entry can write. Any script can send it too: it is a request
/// to refuse writes, never evidence that there are none.
const READ: &str = "read";

/// A host sends this field before `sql.begin`, to say that it sends `done`
/// when the run is over. Without it a run that is stopped would leave its
/// transaction to the next one.
const HELD: &str = "held";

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
    jobs: Option<String>,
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

struct Services {
    database: Option<storage::Storage>,
    identity: Option<identity::Identity>,
    jobs: Option<jobs::Jobs>,
    shared: Option<shared::Shared>,
    crypto: bool,
    desktop: Option<desktop::Desktop>,
    client: Option<client::Client>,
    oidc: Option<oidc::Oidc>,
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
        if (c.recovery_outbox.is_some() || c.auth_throttle.is_some()) && c.identity.is_none() {
            return Err("configuration");
        }
        if c.database_ca.is_some() && c.database.is_none() {
            return Err("configuration");
        }
        // Never share a session or worker database with application SQL.
        let mut paths = std::collections::HashSet::new();
        let state = c.shared.as_ref().map(|s| &s.path);
        for file in [
            c.identity.as_ref(),
            c.jobs.as_ref(),
            c.database.as_ref(),
            state,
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
        let identity = c
            .identity
            .as_deref()
            .map(|path| {
                identity::Identity::open(path, c.auth_throttle.unwrap_or_default())?
                    .with_recovery_outbox(c.recovery_outbox.as_deref())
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
            jobs: c.jobs.as_deref().map(jobs::Jobs::open).transpose()?,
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

    /// `flight` is set for a read the host may stop.
    fn call(&mut self, args: &[String], flight: Option<&Arc<flight::Flight>>) -> Reply {
        let args = match args {
            [mark, rest @ ..] if mark == READ => read(rest)?,
            [mark, rest @ ..] if mark == HELD => match rest.first() {
                Some(op) if op == "sql.begin" => rest,
                _ => return Err("operation"),
            },
            [op, ..] if op == "sql.begin" => return Err("host_version"),
            [op] if op == "done" => {
                if let Some(db) = &mut self.database {
                    db.done();
                }
                return Ok(vec![]);
            }
            _ => args,
        };
        let (domain, _) = args
            .first()
            .and_then(|s| s.split_once('.'))
            .ok_or("operation")?;
        // No rollback takes these back. A digest and JSON change nothing.
        if !matches!(domain, "sql" | "crypto")
            && args[0] != "http.jsonString"
            && self.database.as_mut().is_some_and(|db| db.refuses(&args[0]))
        {
            return Err(storage::OPEN);
        }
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
            _ => Err("denied"),
        }
    }
}

/// The operations a marked frame may name. Storage runs every `sql.query`
/// where the database refuses writes, marked or not. The grants and checks of
/// an unmarked frame still follow.
fn read(fields: &[String]) -> Result<&[String], &'static str> {
    let listed = match fields {
        [op, ..] if op == "sql.query" => true,
        [op, method, rest @ ..] if op == "http.request" => {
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
                    Ok(Some(fields)) => {
                        if jobs.send(Ok(intake.accept(fields))).is_err() {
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
    loop {
        // An open transaction holds locks that others wait for.
        let database = services.database.as_mut();
        let job = match database.as_ref().and_then(|db| db.deadline()) {
            None => match next.recv() {
                Ok(job) => job,
                Err(_) => break,
            },
            Some(until) => {
                match next.recv_timeout(until.saturating_duration_since(Instant::now())) {
                    Ok(job) => job,
                    Err(mpsc::RecvTimeoutError::Timeout) => {
                        database.into_iter().for_each(storage::Storage::expire);
                        continue;
                    }
                    Err(mpsc::RecvTimeoutError::Disconnected) => break,
                }
            }
        };
        wire::write(&mut output, job?.run(services))?;
        if services.database.as_ref().is_some_and(|db| db.lost()) {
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
    let mut services = Services::open(config(&path)?)?;
    serve(io::stdin(), io::stdout().lock(), &mut services)
}

fn main() {
    if let Err(code) = run() {
        eprintln!("KScript service unavailable ({code})");
        std::process::exit(1);
    }
}

#[cfg(test)]
#[path = "../../tests/service_cancel.rs"]
mod cancel;
#[cfg(test)]
#[path = "../../tests/service_reads.rs"]
mod reads;
