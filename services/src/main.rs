//! Optional, application-specific provider process. One private stdio channel
//! per worker. No listener, environment credentials or script-selected paths.
#![forbid(unsafe_code)]
mod client;
mod desktop;
mod identity;
mod jobs;
mod storage;
mod wire;

use serde::Deserialize;
use std::{
    fs,
    io::{self, Read},
    path::Path,
};

type Reply = Result<Vec<String>, &'static str>;

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct Config {
    database: Option<String>,
    identity: Option<String>,
    #[serde(rename = "recoveryOutbox")]
    recovery_outbox: Option<String>,
    jobs: Option<String>,
    crypto: bool,
    desktop: Option<desktop::Desktop>,
    origins: Vec<String>,
}

struct Services {
    database: Option<storage::Storage>,
    identity: Option<identity::Identity>,
    jobs: Option<jobs::Jobs>,
    crypto: bool,
    desktop: Option<desktop::Desktop>,
    client: Option<client::Client>,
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
        if c.recovery_outbox.is_some() && c.identity.is_none() {
            return Err("configuration");
        }
        // Never share a session or worker database with application SQL.
        let mut paths = std::collections::HashSet::new();
        for file in [&c.identity, &c.jobs, &c.database].into_iter().flatten() {
            if !paths.insert(file) {
                return Err("configuration");
            }
        }
        Ok(Self {
            identity: c
                .identity
                .as_deref()
                .map(|path| {
                    identity::Identity::open(path)?
                        .with_recovery_outbox(c.recovery_outbox.as_deref())
                })
                .transpose()?,
            jobs: c.jobs.as_deref().map(jobs::Jobs::open).transpose()?,
            database: c
                .database
                .as_deref()
                .map(storage::Storage::open)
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

    fn call(&mut self, args: &[String]) -> Reply {
        let (domain, _) = args
            .first()
            .and_then(|s| s.split_once('.'))
            .ok_or("operation")?;
        match domain {
            "desktop" => self.desktop.as_ref().ok_or("denied")?.call(args),
            "auth" => self.identity.as_mut().ok_or("denied")?.call(args),
            "crypto" if self.crypto => identity::crypto(args),
            "queue" => self.jobs.as_mut().ok_or("denied")?.call(args),
            "sql" => self.database.as_mut().ok_or("denied")?.call(args),
            "http" => self.client.as_mut().ok_or("denied")?.call(args),
            _ => Err("denied"),
        }
    }
}

fn run() -> Result<(), &'static str> {
    if std::env::args_os().len() != 1 {
        return Err("arguments");
    }
    let path = std::env::current_exe()
        .map_err(|_| "configuration")?
        .with_file_name("kscript-services.json");
    let mut services = Services::open(config(&path)?)?;
    let (mut input, mut output) = (io::stdin().lock(), io::stdout().lock());
    while let Some(fields) = wire::read(&mut input)? {
        wire::write(&mut output, services.call(&fields))?;
    }
    Ok(())
}

fn main() {
    if let Err(code) = run() {
        eprintln!("KScript service unavailable ({code})");
        std::process::exit(1);
    }
}
