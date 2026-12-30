//! Optional, application-specific provider process. One private stdio channel
//! per worker. No listener, environment credentials or script-selected paths.
#![forbid(unsafe_code)]
#[cfg(any(windows, test))]
mod acl;
mod address;
mod ai;
mod bucket;
mod client;
mod desktop;
mod flight;
mod identity;
mod idp;
mod jobs;
#[cfg(test)]
mod lab;
mod mail;
mod named;
mod oidc;
mod private;
mod redis;
mod shared;
mod state;
mod storage;
mod tables;
mod tasks;
mod test_clock;
mod visits;
mod wire;

use serde::Deserialize;
use std::{
    collections::BTreeMap,
    fs,
    io::{self, Read, Write},
    path::Path,
    sync::{Arc, mpsc},
    thread,
    time::Instant,
};

type Reply = Result<Vec<String>, &'static str>;
/// A reply that can end with bytes.
type Answer = Result<wire::Frame, &'static str>;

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
    /// Each address of a server below may be a variable instead. See `address`.
    #[serde(deserialize_with = "address::optional")]
    database: Option<String>,
    /// The file with the password that `database` leaves out.
    #[serde(rename = "databasePasswordFile")]
    database_password_file: Option<String>,
    #[serde(rename = "databaseCa")]
    database_ca: Option<String>,
    /// Off by default. What the driver said about a failed request, rows and
    /// values too, goes to `database_log`. Never to the program.
    #[serde(rename = "logDatabaseErrors")]
    log_database_errors: bool,
    /// Beside the program, not a setting.
    #[serde(skip)]
    database_log: String,
    #[serde(deserialize_with = "address::optional")]
    identity: Option<String>,
    /// For an `identity` on a PostgreSQL server: the file with the password
    /// that its address leaves out, the authority of its certificate, and a
    /// name that keeps the stores of several sites apart.
    #[serde(rename = "identityPasswordFile")]
    identity_password_file: Option<String>,
    #[serde(rename = "identityCa")]
    identity_ca: Option<String>,
    #[serde(rename = "identityName")]
    identity_name: Option<String>,
    /// A Redis or Valkey server for the sessions of `identity`.
    #[serde(rename = "identitySessions", deserialize_with = "address::optional")]
    identity_sessions: Option<String>,
    #[serde(rename = "identitySessionsCa")]
    identity_sessions_ca: Option<String>,
    #[serde(rename = "identitySessionsPasswordFile")]
    identity_sessions_password_file: Option<String>,
    /// The shortest new password, 8 to 15. Only this file sets it.
    #[serde(rename = "passwordMinimum")]
    password_minimum: Option<usize>,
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
    /// Buckets of S3-compatible servers, by name.
    #[serde(deserialize_with = "object")]
    buckets: Option<std::collections::BTreeMap<String, bucket::Settings>>,
    /// Without it `kscript-services-state.sqlite` beside the program.
    state: Option<String>,
    /// Without it `kscript-services-visits.sqlite` beside the program.
    visits: Option<String>,
    #[serde(deserialize_with = "object")]
    codes: Option<identity::Lifetimes>,
    /// How long a sign-in lasts when the program does not say.
    #[serde(deserialize_with = "object")]
    sessions: Option<identity::Sessions>,
    #[serde(deserialize_with = "object")]
    tokens: Option<identity::TokenLimits>,
    #[serde(deserialize_with = "object")]
    passkeys: Option<identity::PasskeySettings>,
    #[serde(deserialize_with = "address::optional")]
    jobs: Option<String>,
    #[serde(rename = "jobsPasswordFile")]
    jobs_password_file: Option<String>,
    #[serde(rename = "jobsCa")]
    jobs_ca: Option<String>,
    #[serde(rename = "jobsName")]
    jobs_name: Option<String>,
    #[serde(deserialize_with = "shared::config")]
    shared: Option<shared::Config>,
    #[serde(deserialize_with = "redis::settings")]
    redis: Option<redis::Settings>,
    #[serde(rename = "redisPasswordFile")]
    redis_password_file: Option<String>,
    /// The variables that the host passes to this program. It reads the list
    /// from this file itself: see `redis::Settings::address`.
    #[serde(rename = "passVariables")]
    pass_variables: Vec<String>,
    /// Further connections, by the name a program says. See `named`.
    #[serde(deserialize_with = "object")]
    databases: Option<BTreeMap<String, address::Address>>,
    #[serde(rename = "redisNamed", deserialize_with = "object")]
    redis_named: Option<BTreeMap<String, address::Address>>,
    #[serde(rename = "jobsNamed", deserialize_with = "object")]
    jobs_named: Option<BTreeMap<String, address::Address>>,
    #[serde(rename = "privateNetwork")]
    private_network: bool,
    crypto: bool,
    desktop: Option<desktop::Desktop>,
    oidc: Option<oidc::Settings>,
    /// Off unless given: signs people of the identity store in to other apps.
    #[serde(rename = "oidcProvider")]
    oidc_provider: Option<idp::Settings>,
    origins: Vec<String>,
    /// Off by default. Only this file turns it on, never a program or a
    /// package.
    #[serde(rename = "anyPublicOrigin")]
    any_public_origin: bool,
    /// A company proxy for the requests of `http`.
    proxy: Option<String>,
    /// Where `name:password` of the proxy is.
    #[serde(rename = "proxyAuthFile")]
    proxy_auth_file: Option<String>,
    #[serde(rename = "proxyAuthEnv")]
    proxy_auth_env: Option<String>,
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
    /// What the site of a host says when it starts.
    notices: Vec<String>,
    database: Option<storage::Storage>,
    databases: BTreeMap<String, storage::Storage>,
    redis_named: BTreeMap<String, redis::Keys>,
    jobs_named: BTreeMap<String, jobs::Jobs>,
    identity: Option<identity::Identity>,
    jobs: Option<jobs::Jobs>,
    shared: Option<shared::Shared>,
    redis: Option<redis::Keys>,
    crypto: bool,
    desktop: Option<desktop::Desktop>,
    client: Option<client::Client>,
    buckets: Option<bucket::Buckets>,
    later: client::Later,
    oidc: Option<oidc::Oidc>,
    idp: Option<idp::Provider>,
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
    let settings: Config = serde_json::from_slice(&bytes).map_err(|_| "configuration")?;
    // Refused here, so that a minimum that is refused is never announced.
    if let Some(minimum) = settings.password_minimum
        && (settings.identity.is_none() || !identity::allows_minimum(minimum))
    {
        return Err("configuration");
    }
    if settings.sessions.is_some() && settings.identity.is_none() {
        return Err("configuration");
    }
    Ok(settings)
}

/// The two mistakes of a first setup, which the program is told. A provider
/// that only ends leaves it with no reason at all.
fn unready(path: &Path) -> Option<&'static str> {
    match path.symlink_metadata() {
        Err(e) if e.kind() == io::ErrorKind::NotFound => Some("settings_missing"),
        Err(_) => None,
        Ok(meta) => {
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                if meta.is_file() && meta.mode() & 0o077 != 0 {
                    return Some("settings_open");
                }
            }
            #[cfg(not(unix))]
            let _ = meta;
            None
        }
    }
}

/// Nothing is read or opened. Every request is told what is wrong with the
/// settings, and nothing else. Once that is put right this ends without an
/// answer, so the host starts a provider that reads them.
fn refuse(mut input: impl Read, mut output: impl Write, path: &Path) -> Result<(), &'static str> {
    let mut intake = flight::Intake::saying(Vec::new());
    while let Some((fields, data)) = wire::read(&mut input)? {
        // Looked at each time: the file may have been made or closed since.
        let Some(why) = unready(path) else {
            break;
        };
        let reply = match intake.accept(fields, data) {
            flight::Job::Answer(reply) | flight::Job::Stop(reply) => reply,
            _ => Err(why),
        };
        wire::write(&mut output, reply.map(|values| (values, None)))?;
    }
    Ok(())
}

impl Services {
    fn open(mut c: Config) -> Result<Self, &'static str> {
        let read = |name: &str| std::env::var(name).ok();
        if let Some(redis) = &mut c.redis {
            redis.address(&c.pass_variables, read)?;
        }
        // The settings name a variable, and only then is it read.
        for (url, kinds) in [
            (c.database.as_mut(), address::DATABASE),
            (c.identity.as_mut(), address::POSTGRES),
            (c.identity_sessions.as_mut(), address::REDIS),
            (c.jobs.as_mut(), address::STORE),
            (
                c.shared.as_mut().and_then(|shared| shared.url.as_mut()),
                address::STORE,
            ),
        ] {
            if let Some(url) = url {
                address::resolve(url, kinds, &c.pass_variables, read)?;
            }
        }
        let resolved = |map: Option<BTreeMap<String, address::Address>>, kinds| {
            let mut found = BTreeMap::new();
            for (name, address::Address(mut url)) in map.unwrap_or_default() {
                address::resolve(&mut url, kinds, &c.pass_variables, read)?;
                found.insert(name, url);
            }
            Ok::<_, &'static str>(found)
        };
        let databases = resolved(c.databases.take(), address::DATABASE)?;
        let redis_named = resolved(c.redis_named.take(), address::REDIS)?;
        let jobs_named = resolved(c.jobs_named.take(), address::STORE)?;
        // From here on an address has its password, wherever it was written.
        for (setting, url, file) in [
            (
                "databasePasswordFile",
                c.database.as_mut(),
                c.database_password_file.take(),
            ),
            (
                "jobsPasswordFile",
                c.jobs.as_mut(),
                c.jobs_password_file.take(),
            ),
            (
                "identityPasswordFile",
                c.identity.as_mut(),
                c.identity_password_file.take(),
            ),
            (
                "identitySessionsPasswordFile",
                c.identity_sessions.as_mut(),
                c.identity_sessions_password_file.take(),
            ),
            (
                "redisPasswordFile",
                c.redis.as_mut().map(|redis| &mut redis.url),
                c.redis_password_file.take(),
            ),
        ] {
            private::password(setting, url, file)?;
        }
        if let Some(shared) = &mut c.shared {
            let file = shared.password_file.take();
            private::password("shared.passwordFile", shared.url.as_mut(), file)?;
        }
        let accounts = c.recovery_outbox.is_some()
            || c.auth_throttle.is_some()
            || c.accounts.is_some()
            || c.account_mail.is_some()
            || c.codes.is_some()
            || c.tokens.is_some()
            || c.passkeys.is_some();
        if accounts && c.identity.is_none() {
            return Err("configuration");
        }
        if (c.identity_ca.is_some() || c.identity_name.is_some() || c.identity_sessions.is_some())
            && c.identity.is_none()
        {
            return Err("configuration");
        }
        if c.identity_sessions_ca.is_some() && c.identity_sessions.is_none() {
            return Err("configuration");
        }
        // Scripts of the application reach every key of their user.
        if let (Some(redis), Some(sessions)) = (&c.redis, &c.identity_sessions)
            && redis.scripts()
            && redis::same(&redis.url, sessions)
        {
            return Err("configuration");
        }
        if c.database_ca.is_some() && c.database.is_none() {
            return Err("configuration");
        }
        if (c.jobs_ca.is_some() || c.jobs_name.is_some()) && c.jobs.is_none() {
            return Err("configuration");
        }
        named::settled(&databases)?;
        named::settled(&redis_named)?;
        named::settled(&jobs_named)?;
        // Application SQL of the same user could read and change what the
        // provider keeps for itself.
        let shared = c.shared.as_ref();
        for database in c.database.iter().chain(databases.values()) {
            if [
                c.identity.as_ref(),
                c.jobs.as_ref(),
                shared.and_then(|s| s.url.as_ref()),
            ]
            .into_iter()
            .flatten()
            .chain(jobs_named.values())
            .any(|own| storage::pg::same(own, database))
            {
                return Err("configuration");
            }
        }
        // A further connection is a database of its own, however its URL is
        // written.
        let mut servers: Vec<&String> = [
            c.database.as_ref(),
            c.jobs.as_ref(),
            shared.and_then(|s| s.url.as_ref()),
        ]
        .into_iter()
        .flatten()
        .collect();
        for further in databases.values().chain(jobs_named.values()) {
            if servers.iter().any(|one| storage::pg::same(one, further)) {
                return Err("configuration");
            }
            servers.push(further);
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
        .chain(databases.values())
        .chain(jobs_named.values())
        {
            if !paths.insert(file) {
                return Err("configuration");
            }
        }
        if c.oidc.is_some() && c.identity.is_none() {
            return Err("configuration");
        }
        let sign_in = private::Secret::new(None, c.proxy_auth_file, c.proxy_auth_env)?;
        if c.proxy.is_none() && sign_in.is_some() {
            return Err("configuration");
        }
        let log = match c.log_database_errors {
            false => None,
            true if c.database.is_none() => return Err("configuration"),
            true => Some(storage::Log::open(c.database_log.into())?),
        };
        // `allowPlainHttp` of the application. The host alone sets this name.
        let plain: Vec<String> = std::env::var("KSCRIPT_ALLOW_PLAIN_HTTP")
            .map(|listed| listed.lines().map(str::to_owned).collect())
            .unwrap_or_default();
        let client = if c.origins.is_empty() && !c.any_public_origin && c.proxy.is_none() {
            None
        } else {
            let mut client = client::Client::open_in(&c.origins, c.private_network, &plain)?;
            if let Some(address) = &c.proxy {
                client = client.through(address, sign_in)?;
            }
            if c.any_public_origin {
                client = client.any_public()?;
            }
            Some(client)
        };
        let private = c.private_network;
        let databases = databases
            .into_iter()
            .map(|(name, url)| Ok((name, storage::Storage::open_with(&url, None, private)?)))
            .collect::<Result<_, &'static str>>()?;
        let redis_named = redis_named
            .into_iter()
            .map(|(name, url)| Ok((name, redis::Keys::open(&redis::Settings::at(url), private)?)))
            .collect::<Result<_, &'static str>>()?;
        let jobs_named = jobs_named
            .into_iter()
            .map(|(key, url)| {
                let place = jobs::Place {
                    url,
                    ca: None,
                    name: None,
                    private,
                };
                Ok((key, jobs::Jobs::open_with(place)?))
            })
            .collect::<Result<_, &'static str>>()?;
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
            .map(|url| {
                let place = identity::Place {
                    url,
                    ca: c.identity_ca,
                    name: c.identity_name,
                    private: c.private_network,
                    sessions: c.identity_sessions,
                    sessions_ca: c.identity_sessions_ca,
                };
                identity::Identity::open_at(place, c.auth_throttle.unwrap_or_default())?
                    .with_recovery_outbox(c.recovery_outbox.as_deref())?
                    .with_accounts(c.accounts, account_mail, c.codes)?
                    .with_passkeys(c.passkeys)?
                    .with_sessions(c.sessions)?
                    .with_tokens(c.tokens)?
                    .with_password_minimum(c.password_minimum)
            })
            .transpose()?;
        let oidc = match (c.oidc, &identity) {
            (Some(settings), Some(identity)) => {
                Some(oidc::Oidc::open(settings, identity.connection())?)
            }
            _ => None,
        };
        let notices = notices(c.password_minimum, c.oidc_provider.as_ref());
        let idp = match (c.oidc_provider, &identity) {
            (Some(settings), Some(identity)) => {
                Some(idp::Provider::open(settings, identity.connection())?)
            }
            (Some(_), None) => return Err("configuration"),
            (None, _) => None,
        };
        Ok(Self {
            notices,
            databases,
            redis_named,
            jobs_named,
            buckets: c
                .buckets
                .map(|buckets| bucket::Buckets::open(buckets, c.private_network, &plain))
                .transpose()?,
            identity,
            oidc,
            idp,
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
                        private: c.private_network,
                    })
                })
                .transpose()?,
            shared: c
                .shared
                .map(|config| shared::Shared::open_with(config, c.private_network))
                .transpose()?,
            redis: c
                .redis
                .map(|settings| redis::Keys::open(&settings, c.private_network))
                .transpose()?,
            database: c
                .database
                .as_deref()
                .map(|url| {
                    storage::Storage::open_logged(
                        url,
                        c.database_ca.as_deref(),
                        c.private_network,
                        log,
                    )
                })
                .transpose()?,
            crypto: c.crypto,
            desktop: c.desktop,
            client,
        })
    }

    /// No rollback takes back what `op` does outside the database, so an open
    /// transaction refuses it and keeps nothing.
    pub(crate) fn outside(&mut self, op: &str) -> Result<(), &'static str> {
        match self.database.as_mut().is_some_and(|db| db.refuses(op)) {
            true => Err(storage::OPEN),
            false => Ok(()),
        }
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
            Some("crypto.sha256Bytes") if named.len() == 1 => {
                if !self.crypto {
                    return Err("denied");
                }
                let data = data.ok_or("input")?;
                return Ok((vec![identity::digest_bytes(&data)], None));
            }
            Some("http.requestBytes") => {
                self.outside("http.requestBytes")?;
                return self.client.as_mut().ok_or("denied")?.bytes(
                    named,
                    data.unwrap_or_default(),
                    flight,
                );
            }
            Some("http.start") => {
                self.outside("http.start")?;
                let client = self.client.as_ref().ok_or("denied")?;
                return self.later.start(client, named, data.unwrap_or_default());
            }
            Some("http.wait") if data.is_none() => {
                self.outside("http.wait")?;
                self.client.as_ref().ok_or("denied")?;
                return self.later.wait(named, flight);
            }
            Some(op @ ("http.add" | "http.drop")) => {
                self.outside(op)?;
                let client = self.client.as_mut().ok_or("denied")?;
                let values = client.hold(op, data.unwrap_or_default())?;
                return Ok((values, None));
            }
            Some("http.startHeld") if data.is_none() => {
                self.outside("http.startHeld")?;
                let client = self.client.as_mut().ok_or("denied")?;
                let body = client.take_held();
                return self.later.start(client, named, body);
            }
            Some("http.pause") if data.is_none() => {
                self.outside("http.pause")?;
                self.client.as_ref().ok_or("denied")?;
                let [_, millis] = named else {
                    return Err("input");
                };
                return client::pause(millis).map(|()| (vec![], None));
            }
            Some(op) if op.starts_with("bucket.") => {
                self.outside(op)?;
                return self
                    .buckets
                    .as_mut()
                    .ok_or("denied")?
                    .call(named, data, flight);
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
        // A digest and JSON change nothing.
        if !matches!(domain, "sql" | "crypto") && args[0] != "http.jsonString" {
            self.outside(&args[0])?;
        }
        if args[0].ends_with(".on") && matches!(domain, "sql" | "redis" | "queue") {
            return self.named(args, flight);
        }
        match domain {
            "desktop" => self.desktop.as_ref().ok_or("denied")?.call(args),
            "auth" => {
                // The provider's apps are asked before an account goes.
                // Any other shape of the call is refused by the deletion itself.
                if let (Some(idp), [op, secret, proof, password]) = (&self.idp, args)
                    && op == "auth.deleteAccount"
                {
                    let identity = self.identity.as_mut().ok_or("denied")?;
                    // Who asks is proved first, so a wrong password calls no app.
                    idp::before_deletion(identity, secret, proof, password)?;
                    idp.may_delete(identity.connection(), secret, proof)?;
                }
                self.identity.as_mut().ok_or("denied")?.call(args)
            }
            // These end in the sessions of the identity store.
            "oidc"
                if [
                    "oidc.signIn",
                    "oidc.connect",
                    "oidc.links",
                    "oidc.disconnect",
                ]
                .contains(&args[0].as_str()) =>
            {
                let oidc = self.oidc.as_mut().ok_or("denied")?;
                self.identity.as_mut().ok_or("denied")?.outside(oidc, args)
            }
            "oidc" => self
                .oidc
                .as_mut()
                .ok_or("denied")?
                .call(args, self.identity.as_ref().ok_or("denied")?.connection()),
            "idp" => self
                .idp
                .as_mut()
                .ok_or("denied")?
                .call(args, self.identity.as_ref().ok_or("denied")?.connection()),
            "crypto" if self.crypto => identity::crypto(args),
            "queue" if matches!(args, [op] if op == "queue.held" || op == "queue.holding") => {
                self.running(args)
            }
            "queue" => self.jobs.as_mut().ok_or("denied")?.call(args),
            "shared" => self.shared.as_mut().ok_or("denied")?.call(args),
            "redis" => self.redis.as_mut().ok_or("denied")?.call(args),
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
        // The same read of a further database.
        [op, _, inner, ..] if op == "sql.on" => inner == "sql.query",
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
    let notices = services.notices.clone();
    thread::Builder::new()
        .spawn(move || {
            let mut intake = flight::Intake::saying(notices);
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
        if services.database.as_ref().is_some_and(|db| db.lost())
            || services.identity.as_ref().is_some_and(|store| store.lost())
            || services.jobs.as_ref().is_some_and(|jobs| jobs.lost())
            || services.shared.as_ref().is_some_and(|state| state.lost())
            || services.databases.values().any(|db| db.lost())
            || services.jobs_named.values().any(|jobs| jobs.lost())
        {
            return Err("database_unavailable");
        }
    }
    Ok(())
}

/// The host shows neither what the provider prints nor more than a code, and
/// the first call connects. So this says what is wrong with each store.
fn check(services: &mut Services, mut output: impl Write) -> Result<(), &'static str> {
    let mut found = Ok(());
    let parts = [
        ("jobs", services.jobs.is_some(), &["queue.now"][..]),
        (
            "shared",
            services.shared.is_some(),
            &["shared.get", "check"],
        ),
        ("redis", services.redis.is_some(), &["redis.ping"]),
    ];
    for (part, _, fields) in parts.into_iter().filter(|(_, there, _)| *there) {
        let fields: Vec<String> = fields.iter().map(|field| field.to_string()).collect();
        let line = match services.call(&fields, None) {
            Ok(_) => format!("{part}: ok"),
            Err(code) => {
                found = Err(code);
                format!("{part}: {code}. {}", redis::advice(code))
            }
        };
        writeln!(output, "{line}").map_err(|_| "io")?;
    }
    found
}

/// The lines for the start log of a site.
fn notices(password_minimum: Option<usize>, provider: Option<&idp::Settings>) -> Vec<String> {
    password_minimum
        .map(|minimum| format!("passwordMinimum is {minimum}. The default is 15."))
        .into_iter()
        .chain(provider.into_iter().flat_map(idp::Settings::exposed_keys))
        .collect()
}

/// Keeps what was read, so that it can be read again.
struct Kept<R>(R, Vec<u8>);

impl<R: Read> Read for Kept<R> {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        let count = self.0.read(buffer)?;
        self.1.extend_from_slice(&buffer[..count]);
        Ok(count)
    }
}

/// A host asks `features` when its site starts, and waits for the lines for the
/// start log, not for a store. So the stores are opened after the first frame:
/// `features` is answered from the settings, and any other frame is read again
/// once they are open. Without a frame they are opened too, so that what is
/// wrong with them shows.
fn start(
    input: impl Read + Send + 'static,
    mut output: impl Write,
    settings: Config,
) -> Result<(), &'static str> {
    let mut kept = Kept(input, Vec::new());
    if let Ok(Some((fields, data))) = wire::read(&mut kept)
        && fields.first().is_some_and(|op| op == "features")
        && let flight::Job::Answer(reply) = flight::Intake::saying(notices(
            settings.password_minimum,
            settings.oidc_provider.as_ref(),
        ))
        .accept(fields, data)
    {
        wire::write(&mut output, reply.map(|values| (values, None)))?;
        kept.1.clear();
    }
    let mut services = Services::open(settings)?;
    let Kept(input, first) = kept;
    serve(io::Cursor::new(first).chain(input), output, &mut services)
}

fn run() -> Result<(), &'static str> {
    let mut args = std::env::args_os().skip(1);
    let checks = match (args.next(), args.next(), args.next()) {
        (None, ..) => false,
        (Some(word), None, _) if word == "check" => true,
        // A signing key for `oidcProvider`. Only its `kid` is printed.
        (Some(word), Some(file), None) if word == "new-key" => {
            println!("{}", idp::keys::create(file.to_str().ok_or("arguments")?)?);
            return Ok(());
        }
        _ => return Err("arguments"),
    };
    let path = std::env::current_exe()
        .map_err(|_| "configuration")?
        .with_file_name("kscript-services.json");
    if !checks && unready(&path).is_some() {
        return refuse(io::stdin(), io::stdout().lock(), &path);
    }
    let mut settings = config(&path)?;
    let beside = |name| path.with_file_name(name).display().to_string();
    let state = &mut settings.state;
    state.get_or_insert_with(|| beside("kscript-services-state.sqlite"));
    let visits = &mut settings.visits;
    visits.get_or_insert_with(|| beside("kscript-services-visits.sqlite"));
    settings.database_log = beside("kscript-services-database.log");
    for notice in notices(settings.password_minimum, settings.oidc_provider.as_ref()) {
        eprintln!("KScript service: {notice}");
    }
    if checks {
        return check(&mut Services::open(settings)?, io::stdout().lock());
    }
    start(io::stdin(), io::stdout().lock(), settings)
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
#[cfg(test)]
#[path = "../../tests/service_start.rs"]
mod starts;
