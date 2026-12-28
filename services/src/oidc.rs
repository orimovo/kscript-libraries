//! OpenID Connect relying party: authorization code flow with PKCE, ES256 ID
//! tokens, server-side sessions and signed back-channel messages. The client
//! secret, tokens and session digests never leave this process.
use super::client::{address, http_client};
use super::identity::{digest, token};
use crate::identity::db::{Db, OptionalExtension, params};
use base64::{
    Engine,
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
};
use reqwest::Url;
use ring::signature::{ECDSA_P256_SHA256_FIXED, UnparsedPublicKey};
use rusqlite::{Connection, Transaction, TransactionBehavior};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tokio::runtime::{Builder, Runtime};

type Reply = Result<Vec<String>, &'static str>;
// Subject, name, email and when the person last authenticated.
type Identified = (String, String, String, Option<i64>, String, bool);
/// The most bytes of the claims that a session keeps.
const MAX_CLAIMS: usize = 4096;
/// Lists and objects inside one another in a claim. `parseJson` stops at 48.
const MAX_NESTING: usize = 32;

/// Time to finish a sign-in, unless `signInSeconds` says otherwise.
const LOGIN_SECONDS: i64 = 600;
const MAX_LOGIN_SECONDS: i64 = 3600;
const MAX_LOGINS: i64 = 16_384;
const MAX_TOKEN: usize = 16 * 1024;
const MAX_DOCUMENT: usize = 64 * 1024;
const MAX_KEYS: usize = 16;
// Three requests must still fit inside the host's five-second deadline.
const FETCH_TIMEOUT: Duration = Duration::from_millis(1200);
// How long a failed discovery or key request is remembered, so an outage or
// forged messages cannot make every call wait on the provider.
const BACKOFF: Duration = Duration::from_secs(10);
const CACHE_LIFETIME: Duration = Duration::from_secs(3600);
const REFETCH_GAP: Duration = Duration::from_secs(60);
const SKEW: i64 = 60;
const NOTICE_AGE: i64 = 600;
const QUESTION_AGE: i64 = 120;
const MAX_SESSION_SECONDS: i64 = 2_592_000;
// Longest `maxAge` a step-up may ask for.
const MAX_AUTH_AGE: i64 = 2_592_000;

const PURGED: &str = "https://schemas.openid.net/secevent/risc/event-type/account-purged";
const VERIFICATION: &str = "https://schemas.openid.net/secevent/ssf/event-type/verification";

#[derive(serde::Deserialize, Clone)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    issuer: String,
    client_id: String,
    client_secret: String,
    redirect_uri: String,
    #[serde(default)]
    post_logout_redirect_uri: Option<String>,
    #[serde(default = "default_scopes")]
    scopes: Vec<String>,
    #[serde(default = "default_session")]
    session_seconds: i64,
    /// How long a person has to finish a sign-in at the provider.
    #[serde(default = "default_login")]
    sign_in_seconds: i64,
    /// Other origins the authorization and logout endpoints may use. The
    /// token and key endpoints always stay on the issuer's origin.
    #[serde(default)]
    browser_origins: Vec<String>,
    /// Further claims of the ID token that the application may read.
    #[serde(default)]
    claims: Vec<String>,
    /// A sign-in can end in the session of an account of the identity store.
    #[serde(default)]
    accounts: bool,
}

fn default_scopes() -> Vec<String> {
    vec!["profile".into(), "email".into()]
}

fn default_login() -> i64 {
    LOGIN_SECONDS
}

fn default_session() -> i64 {
    MAX_SESSION_SECONDS
}

struct Discovery {
    fetched: Instant,
    issuer: String,
    authorization: Url,
    token: Url,
    keys: Url,
    end_session: Option<Url>,
}

struct Key {
    kid: Option<String>,
    point: [u8; 65],
}

impl Settings {
    // Sizes and character sets of the values the URL checks do not cover.
    fn bounded(&self) -> bool {
        let sized = |value: &str, max: usize| !value.is_empty() && value.len() <= max;
        let scope = |s: &String| sized(s, 64) && s.bytes().all(|b| b.is_ascii_graphic());
        sized(&self.client_id, 255)
            && sized(&self.client_secret, 1024)
            && (60..=MAX_SESSION_SECONDS).contains(&self.session_seconds)
            && (60..=MAX_LOGIN_SECONDS).contains(&self.sign_in_seconds)
            && self.scopes.len() <= 16
            && self.scopes.iter().all(scope)
            && self.claims.len() <= 16
            // `email` has its own field, empty when the provider calls it
            // unverified. It must not come by another door.
            && self.claims.iter().all(|claim| scope(claim) && claim != "email")
    }
}

pub struct Oidc {
    settings: Settings,
    issuer_origin: String,
    transport: Option<(Runtime, reqwest::Client)>,
    discovery: Option<Discovery>,
    keys: Option<(Instant, Vec<Key>)>,
    discovery_failed: Option<Instant>,
    keys_failed: Option<Instant>,
}

fn now() -> Result<i64, &'static str> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .map_err(|_| "unavailable")
}

fn is_token(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

// Compare digests so timing does not depend on where two values differ.
fn same(a: &str, b: &str) -> bool {
    digest(a) == digest(b)
}

fn csrf(secret: &str) -> String {
    digest(&format!("kscript.oidc.csrf.v1\0{secret}"))
}

// Only a path on this site. Anything that could leave it becomes `/`.
fn safe_path(raw: &str) -> &str {
    let ok = raw.len() <= 2048
        && raw.starts_with('/')
        && raw.bytes().all(|b| b.is_ascii_graphic())
        && !raw.contains(['\\', '#']);
    let path = raw.split('?').next().unwrap_or(raw);
    let segments = path.strip_prefix('/').unwrap_or(path);
    let dots = segments.split('/').any(|s| {
        let s = s.to_ascii_lowercase().replace("%2e", ".");
        s == "." || s == ".."
    });
    if ok && !path.starts_with("//") && !dots {
        raw
    } else {
        "/"
    }
}

fn form(pairs: &[(&str, &str)]) -> String {
    let mut url = Url::parse("http://form.invalid/").expect("constant URL");
    url.query_pairs_mut().extend_pairs(pairs);
    url.query().unwrap_or_default().to_owned()
}

// RFC 6749 section 2.3.1: each half is form-encoded before they are joined.
fn basic(client_id: &str, secret: &str) -> String {
    let half = |value: &str| form(&[("v", value)])[2..].to_owned();
    let pair = format!("{}:{}", half(client_id), half(secret));
    format!("Basic {}", STANDARD.encode(pair))
}

fn clean(value: Option<&Value>, max: usize) -> String {
    value
        .and_then(Value::as_str)
        .unwrap_or_default()
        .chars()
        .filter(|c| !c.is_control())
        .take(max)
        .collect()
}

fn text<'a>(claims: &'a Map<String, Value>, name: &str) -> Option<&'a str> {
    claims.get(name).and_then(Value::as_str)
}

// Whether `parseJson` takes the value: it keeps every digit of a whole number
// or fails, and it stops at a depth. One claim must not break every sign-in.
fn readable(value: &Value, depth: usize) -> bool {
    match value {
        Value::Number(number) => number.is_i64() || number.is_f64(),
        Value::Array(items) => depth < MAX_NESTING && items.iter().all(|v| readable(v, depth + 1)),
        Value::Object(map) => depth < MAX_NESTING && map.values().all(|v| readable(v, depth + 1)),
        _ => true,
    }
}

fn subject_ok(subject: &str) -> bool {
    !subject.is_empty() && subject.len() <= 255 && !subject.chars().any(char::is_control)
}

fn time(claims: &Map<String, Value>, name: &str) -> Option<i64> {
    claims
        .get(name)
        .and_then(Value::as_f64)
        .filter(|t| t.is_finite() && *t >= 0.0 && *t < 1e12)
        .map(|t| t as i64)
}

// What a sign-in asked of the provider beyond the usual: a forced prompt and
// a longest age for the person's last authentication.
#[derive(Clone, Copy, Default)]
struct Step {
    prompt_login: bool,
    max_age: Option<i64>,
    // When the sign-in began, in seconds.
    started: i64,
}

impl Step {
    fn requested(&self) -> bool {
        self.prompt_login || self.max_age.is_some()
    }
}

// The moment the person last authenticated, from `auth_time`. A claim that is
// not a number, is negative or lies in the future is never passed on. When the
// sign-in asked for a step-up, the claim is required and must also be recent
// enough, and any failure is `Err`. Otherwise a bad claim is just dropped.
fn authenticated(claims: &Map<String, Value>, now: i64, step: &Step) -> Result<Option<i64>, ()> {
    let issued = time(claims, "iat").ok_or(())?;
    let at = match claims.get("auth_time") {
        Some(Value::Number(_)) => time(claims, "auth_time"),
        _ => None,
    }
    .filter(|at| *at <= now + SKEW && *at <= issued + SKEW);
    if !step.requested() {
        return Ok(at);
    }
    let at = at.ok_or(())?;
    if step.max_age.is_some_and(|age| now - at > age + SKEW) {
        return Err(());
    }
    if step.prompt_login && at < step.started - SKEW {
        return Err(());
    }
    Ok(Some(at))
}

fn audiences(claims: &Map<String, Value>) -> Vec<&str> {
    match claims.get("aud") {
        Some(Value::String(one)) => vec![one],
        Some(Value::Array(many)) if many.iter().all(Value::is_string) => {
            many.iter().filter_map(Value::as_str).collect()
        }
        _ => vec![],
    }
}

// The audience names this client. `azp` is required when there are others,
// and names this client whenever it is given.
fn for_client(claims: &Map<String, Value>, client: &str) -> bool {
    let audience = audiences(claims);
    let azp = claims.get("azp");
    audience.contains(&client)
        && (audience.len() == 1 || azp.is_some())
        && azp.is_none_or(|v| v.as_str() == Some(client))
}

// Not expired and not issued in the future, allowing for clock skew.
fn current(claims: &Map<String, Value>, now: i64) -> bool {
    time(claims, "exp").is_some_and(|exp| exp + SKEW > now)
        && time(claims, "iat").is_some_and(|iat| iat <= now + SKEW)
}

struct Jws<'a> {
    signed: &'a str,
    signature: Vec<u8>,
    typ: Option<String>,
    kid: Option<String>,
    claims: Map<String, Value>,
}

// Strict compact serialisation: three unpadded base64url parts, ES256 only.
// Header key references (`jku`, `x5u`, `jwk`) are never read.
fn read_jws(raw: &str) -> Option<Jws<'_>> {
    if raw.len() > MAX_TOKEN {
        return None;
    }
    let mut parts = raw.split('.');
    let (header, payload, signature) = (parts.next()?, parts.next()?, parts.next()?);
    if parts.next().is_some() {
        return None;
    }
    let object = |part: &str| {
        let bytes = URL_SAFE_NO_PAD.decode(part).ok()?;
        match serde_json::from_slice(&bytes).ok()? {
            Value::Object(map) => Some(map),
            _ => None,
        }
    };
    let head = object(header)?;
    if text(&head, "alg") != Some("ES256") || head.contains_key("crit") || head.contains_key("b64")
    {
        return None;
    }
    let optional = |name: &str| match head.get(name) {
        None => Some(None),
        Some(Value::String(s)) => Some(Some(s.clone())),
        Some(_) => None,
    };
    let signature = URL_SAFE_NO_PAD.decode(signature).ok()?;
    if signature.len() != 64 {
        return None;
    }
    Some(Jws {
        signed: &raw[..header.len() + 1 + payload.len()],
        signature,
        typ: optional("typ")?,
        kid: optional("kid")?,
        claims: object(payload)?,
    })
}

fn has_type(jws: &Jws, expected: &str) -> bool {
    let Some(typ) = jws.typ.as_deref() else {
        return false;
    };
    let typ = typ.to_ascii_lowercase();
    typ.strip_prefix("application/").unwrap_or(&typ) == expected
}

fn key(value: &Value) -> Option<Key> {
    let jwk = value.as_object()?;
    if text(jwk, "kty") != Some("EC")
        || text(jwk, "crv") != Some("P-256")
        || jwk.get("use").is_some_and(|u| u.as_str() != Some("sig"))
        || jwk.get("alg").is_some_and(|a| a.as_str() != Some("ES256"))
    {
        return None;
    }
    let mut point = [0u8; 65];
    point[0] = 4;
    for (name, slot) in [("x", 1..33), ("y", 33..65)] {
        let bytes = URL_SAFE_NO_PAD.decode(text(jwk, name)?).ok()?;
        if bytes.len() != 32 {
            return None;
        }
        point[slot].copy_from_slice(&bytes);
    }
    Some(Key {
        kid: text(jwk, "kid").map(str::to_owned),
        point,
    })
}

/// The tables of a file, and what one of an earlier version lacks.
fn upgrade(db: &Connection) -> Result<(), &'static str> {
    db.execute_batch(
        "
        CREATE TABLE IF NOT EXISTS oidc_logins (
            digest TEXT PRIMARY KEY, state TEXT NOT NULL, nonce TEXT NOT NULL,
            verifier TEXT NOT NULL, return_to TEXT NOT NULL, expires_at INTEGER NOT NULL
        ) STRICT;
        CREATE INDEX IF NOT EXISTS oidc_login_expiry ON oidc_logins(expires_at);
        CREATE TABLE IF NOT EXISTS oidc_sessions (
            digest TEXT PRIMARY KEY, client TEXT NOT NULL, issuer TEXT NOT NULL,
            subject TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL,
            expires_at INTEGER NOT NULL
        ) STRICT;
        CREATE TABLE IF NOT EXISTS oidc_purged (
            client TEXT NOT NULL, issuer TEXT NOT NULL, subject TEXT NOT NULL,
            expires_at INTEGER NOT NULL, PRIMARY KEY (client, issuer, subject)
        ) STRICT;
        CREATE INDEX IF NOT EXISTS oidc_session_subject ON oidc_sessions(issuer, subject);
        CREATE INDEX IF NOT EXISTS oidc_session_expiry ON oidc_sessions(expires_at);
        CREATE TABLE IF NOT EXISTS oidc_tokens (
            digest TEXT PRIMARY KEY, expires_at INTEGER NOT NULL
        ) STRICT;
        CREATE INDEX IF NOT EXISTS oidc_token_expiry ON oidc_tokens(expires_at);
    ",
    )
    .map_err(|_| "storage")?;
    // Another worker may be opening the same file, so the columns are read
    // and added in one transaction that writes.
    let upgrade =
        Transaction::new_unchecked(db, TransactionBehavior::Immediate).map_err(|_| "storage")?;
    // Sign-ins pending from an earlier version gain the defaults: no step-up.
    // Each column is checked on its own, so a store that stopped between the
    // two additions is repaired too.
    let columns: Vec<String> = upgrade
        .prepare("SELECT name FROM pragma_table_info('oidc_logins')")
        .and_then(|mut q| q.query_map([], |r| r.get(0))?.collect())
        .map_err(|_| "storage")?;
    for (name, definition) in [
        ("prompt", "TEXT NOT NULL DEFAULT ''"),
        ("max_age", "INTEGER"),
        // Null for a sign-in that an earlier version began.
        ("started", "INTEGER"),
        // Set for a sign-in that connects the provider to an account.
        ("connect_user", "INTEGER"),
        ("connect_session", "TEXT"),
    ] {
        if !columns.iter().any(|c| c == name) {
            upgrade
                .execute_batch(&format!(
                    "ALTER TABLE oidc_logins ADD COLUMN {name} {definition}"
                ))
                .map_err(|_| "storage")?;
        }
    }
    let kept: bool = upgrade
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM pragma_table_info('oidc_sessions') WHERE name='claims')",
            [],
            |r| r.get(0),
        )
        .map_err(|_| "storage")?;
    if !kept {
        upgrade
            .execute_batch("ALTER TABLE oidc_sessions ADD COLUMN claims TEXT NOT NULL DEFAULT '{}'")
            .map_err(|_| "storage")?;
    }
    upgrade.commit().map_err(|_| "storage")?;
    Ok(())
}

/// Who the provider says has signed in, with a token that checked out.
pub(crate) struct Person {
    pub return_to: String,
    /// The account and the session that asked to connect the provider.
    pub connect: Option<(i64, String)>,
    pub subject: String,
    pub name: String,
    pub email: String,
    /// The provider says so itself. Silence is not yes.
    pub verified: bool,
    auth_time: Option<i64>,
    claims: String,
}

/// What a callback came to.
pub(crate) enum Callback {
    /// Nobody is signed in by it.
    Done(Vec<String>),
    Person(Person),
}

impl Oidc {
    pub fn open(settings: Settings, db: &Db) -> Result<Self, &'static str> {
        let bad = |_| "configuration";
        let issuer = address(&settings.issuer).map_err(bad)?;
        address(&settings.redirect_uri).map_err(bad)?;
        if let Some(uri) = &settings.post_logout_redirect_uri {
            address(uri).map_err(bad)?;
        }
        for origin in &settings.browser_origins {
            address(origin).map_err(bad)?;
        }
        if settings.issuer.ends_with('/') || issuer.query().is_some() || !settings.bounded() {
            return Err("configuration");
        }
        // A store on a server has these tables from the start.
        if let Some(file) = db.file() {
            upgrade(file)?;
        }
        Ok(Self {
            issuer_origin: issuer.origin().ascii_serialization(),
            settings,
            transport: None,
            discovery: None,
            keys: None,
            discovery_failed: None,
            keys_failed: None,
        })
    }

    pub fn call(&mut self, fields: &[String], db: &Db) -> Reply {
        match fields {
            [op, return_to] if op == "oidc.begin" => {
                self.begin(db, return_to, "", "", ["", ""], None)
            }
            [op, return_to, prompt, max_age] if op == "oidc.begin" => {
                self.begin(db, return_to, prompt, max_age, ["", ""], None)
            }
            [op, return_to, prompt, max_age, hint, locales] if op == "oidc.begin" => {
                self.begin(db, return_to, prompt, max_age, [hint, locales], None)
            }
            [op, secret] if op == "oidc.claims" => self.claims(db, secret),
            [op, secret, state, code, error] if op == "oidc.finish" => {
                self.finish(db, secret, state, code, error)
            }
            [op, secret] if op == "oidc.session" => self.session(db, secret),
            [op, secret, proof] if op == "oidc.post" => {
                if !is_token(secret) || !is_token(proof) || !same(&csrf(secret), proof) {
                    return Err("credentials");
                }
                self.session(db, secret)
            }
            [op, secret, proof] if op == "oidc.logout" => self.logout(db, secret, proof),
            [op, jwt] if op == "oidc.notice" => self.notice(db, jwt),
            [op, jwt] if op == "oidc.question" => self.question(db, jwt),
            [op, subject] if op == "oidc.revoke" => {
                if !subject_ok(subject) {
                    return Err("input");
                }
                let count = db
                    .execute(
                        "DELETE FROM oidc_sessions
                         WHERE client=?1 AND rtrim(issuer,'/')=?2 AND subject=?3",
                        params![self.settings.client_id, self.settings.issuer, subject],
                    )
                    .map_err(|_| "storage")?;
                if self.settings.accounts {
                    let tx = db.write().map_err(|_| "storage")?;
                    crate::identity::outside_ended(&tx, &self.settings.issuer, subject, false)?;
                    tx.commit().map_err(|_| "storage")?;
                }
                Ok(vec![count.to_string()])
            }
            _ => Err("operation"),
        }
    }

    // One bounded request. No redirects, proxies or retries, and the body is
    // never longer than a discovery or token response can reasonably be.
    fn fetch(&mut self, url: Url, post: Option<String>) -> Result<(u16, String), &'static str> {
        if self.transport.is_none() {
            let runtime = Builder::new_current_thread()
                .enable_all()
                .max_blocking_threads(2)
                .build()
                .map_err(|_| "unavailable")?;
            // This runtime only runs during a call, so it would not notice a
            // server closing an idle connection. Never reuse one.
            let client = http_client()
                .pool_max_idle_per_host(0)
                .build()
                .map_err(|_| "unavailable")?;
            self.transport = Some((runtime, client));
        }
        let (runtime, client) = self.transport.as_ref().ok_or("unavailable")?;
        let request = match post {
            Some(body) => client
                .post(url)
                .header(
                    "authorization",
                    basic(&self.settings.client_id, &self.settings.client_secret),
                )
                .header("content-type", "application/x-www-form-urlencoded")
                .body(body),
            None => client.get(url),
        }
        .header("accept", "application/json");
        runtime.block_on(async {
            tokio::time::timeout(FETCH_TIMEOUT, async {
                let mut response = request.send().await.map_err(|_| "unavailable")?;
                let status = response.status().as_u16();
                let mut data = Vec::new();
                while let Some(chunk) = response.chunk().await.map_err(|_| "unavailable")? {
                    if chunk.len() > MAX_DOCUMENT - data.len() {
                        return Err("unavailable");
                    }
                    data.extend_from_slice(&chunk);
                }
                Ok((status, String::from_utf8(data).map_err(|_| "unavailable")?))
            })
            .await
            .map_err(|_| "unavailable")?
        })
    }

    fn json(&mut self, url: Url, post: Option<String>) -> Result<Map<String, Value>, &'static str> {
        let (status, body) = self.fetch(url, post)?;
        match (status, serde_json::from_str(&body)) {
            (200, Ok(Value::Object(map))) => Ok(map),
            _ => Err("unavailable"),
        }
    }

    fn discover(&mut self) -> Result<&Discovery, &'static str> {
        if self
            .discovery
            .as_ref()
            .is_none_or(|d| d.fetched.elapsed() >= CACHE_LIFETIME)
        {
            if self
                .discovery_failed
                .is_some_and(|at| at.elapsed() < BACKOFF)
            {
                return Err("unavailable");
            }
            match self.read_discovery() {
                Ok(found) => {
                    self.discovery = Some(found);
                    self.discovery_failed = None;
                }
                Err(code) => {
                    self.discovery_failed = Some(Instant::now());
                    return Err(code);
                }
            }
        }
        self.discovery.as_ref().ok_or("unavailable")
    }

    fn read_discovery(&mut self) -> Result<Discovery, &'static str> {
        let url = address(&format!(
            "{}/.well-known/openid-configuration",
            self.settings.issuer
        ))
        .map_err(|_| "unavailable")?;
        let doc = self.json(url, None)?;
        let issuer = text(&doc, "issuer").ok_or("unavailable")?;
        if issuer.strip_suffix('/').unwrap_or(issuer) != self.settings.issuer {
            return Err("unavailable");
        }
        let browser: Vec<String> = self
            .settings
            .browser_origins
            .iter()
            .filter_map(|o| address(o).ok())
            .map(|u| u.origin().ascii_serialization())
            .chain([self.issuer_origin.clone()])
            .collect();
        let endpoint = |name: &str, allowed: &[String]| {
            let url = text(&doc, name).and_then(|s| address(s).ok())?;
            allowed
                .contains(&url.origin().ascii_serialization())
                .then_some(url)
        };
        let server = std::slice::from_ref(&self.issuer_origin);
        let end_session = match doc.get("end_session_endpoint") {
            None => None,
            Some(_) => Some(endpoint("end_session_endpoint", &browser).ok_or("unavailable")?),
        };
        Ok(Discovery {
            fetched: Instant::now(),
            issuer: issuer.to_owned(),
            authorization: endpoint("authorization_endpoint", &browser).ok_or("unavailable")?,
            token: endpoint("token_endpoint", server).ok_or("unavailable")?,
            keys: endpoint("jwks_uri", server).ok_or("unavailable")?,
            end_session,
        })
    }

    // Keys are cached for an hour. An unknown `kid` refetches them, but not
    // more than once a minute, so forged tokens cannot drive traffic.
    fn load_keys(&mut self, kid: Option<&str>) -> Result<(), &'static str> {
        if let Some((fetched, keys)) = &self.keys {
            let age = fetched.elapsed();
            let known = kid.is_none_or(|kid| keys.iter().any(|k| k.kid.as_deref() == Some(kid)));
            if age < CACHE_LIFETIME && (known || age < REFETCH_GAP) {
                return Ok(());
            }
        }
        if self.keys_failed.is_some_and(|at| at.elapsed() < BACKOFF) {
            return Err("unavailable");
        }
        match self.read_keys() {
            Ok(keys) => {
                self.keys = Some((Instant::now(), keys));
                self.keys_failed = None;
                Ok(())
            }
            Err(code) => {
                self.keys_failed = Some(Instant::now());
                Err(code)
            }
        }
    }

    fn read_keys(&mut self) -> Result<Vec<Key>, &'static str> {
        let url = self.discover()?.keys.clone();
        let doc = self.json(url, None)?;
        Ok(doc
            .get("keys")
            .and_then(Value::as_array)
            .ok_or("unavailable")?
            .iter()
            .filter_map(key)
            .take(MAX_KEYS)
            .collect())
    }

    fn signed(&mut self, jws: &Jws) -> Result<bool, &'static str> {
        self.load_keys(jws.kid.as_deref())?;
        let (_, keys) = self.keys.as_ref().ok_or("unavailable")?;
        Ok(keys
            .iter()
            .filter(|k| jws.kid.is_none() || k.kid.is_none() || k.kid == jws.kid)
            .any(|k| {
                UnparsedPublicKey::new(&ECDSA_P256_SHA256_FIXED, k.point)
                    .verify(jws.signed.as_bytes(), &jws.signature)
                    .is_ok()
            }))
    }

    fn begin(
        &mut self,
        db: &Db,
        return_to: &str,
        prompt: &str,
        max_age: &str,
        [hint, locales]: [&str; 2],
        connect: Option<(i64, &str)>,
    ) -> Reply {
        // Who is likely to sign in, and the languages for the provider's pages.
        // Only these two can be added: no other parameter is the caller's.
        let language = |b: u8| b.is_ascii_alphanumeric() || b == b'-' || b == b' ';
        if hint.len() > 254
            || hint.chars().any(char::is_control)
            || locales.len() > 64
            || !locales.bytes().all(language)
        {
            return Err("input");
        }
        // Anything but the two exact forms is refused before the provider is asked.
        if !matches!(prompt, "" | "login") {
            return Err("input");
        }
        let max_age: Option<i64> = if max_age.is_empty() {
            None
        } else if max_age.len() <= 7 && max_age.bytes().all(|b| b.is_ascii_digit()) {
            Some(
                max_age
                    .parse::<i64>()
                    .ok()
                    .filter(|n| *n <= MAX_AUTH_AGE)
                    .ok_or("input")?,
            )
        } else {
            return Err("input");
        };
        let endpoint = self.discover()?.authorization.clone();
        // Warm the key cache now so the callback has less to fetch. A failure
        // here is retried when the token is checked.
        let _ = self.load_keys(None);
        let (secret, state, nonce, verifier) = (token()?, token()?, token()?, token()?);
        let tx = db.write().map_err(|_| "storage")?;
        let now = now()?;
        tx.execute(
            "DELETE FROM oidc_logins WHERE digest IN
             (SELECT digest FROM oidc_logins WHERE expires_at<=?1 LIMIT 128)",
            params![now],
        )
        .map_err(|_| "storage")?;
        // A flood of anonymous sign-ins drops the oldest instead of locking
        // everyone out.
        tx.execute(
            "DELETE FROM oidc_logins WHERE digest IN
             (SELECT digest FROM oidc_logins ORDER BY expires_at, rowid
              LIMIT greatest(0, (SELECT count(*) FROM oidc_logins) - ?1 + 1))",
            params![MAX_LOGINS],
        )
        .map_err(|_| "storage")?;
        tx.execute(
            "INSERT INTO oidc_logins
             (digest, state, nonce, verifier, return_to, expires_at, prompt, max_age, started,
              connect_user, connect_session)
             VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)",
            params![
                digest(&secret),
                digest(&state),
                nonce,
                verifier,
                safe_path(return_to),
                now + self.settings.sign_in_seconds,
                prompt,
                max_age,
                now,
                connect.map(|(user, _)| user),
                connect.map(|(_, session)| session)
            ],
        )
        .map_err(|_| "storage")?;
        tx.commit().map_err(|_| "storage")?;
        let challenge = URL_SAFE_NO_PAD.encode(Sha256::digest(verifier.as_bytes()));
        let scope = std::iter::once("openid")
            .chain(
                self.settings
                    .scopes
                    .iter()
                    .map(String::as_str)
                    .filter(|s| *s != "openid"),
            )
            .collect::<Vec<_>>()
            .join(" ");
        let mut url = endpoint;
        url.query_pairs_mut().extend_pairs([
            ("response_type", "code"),
            ("client_id", self.settings.client_id.as_str()),
            ("redirect_uri", self.settings.redirect_uri.as_str()),
            ("scope", scope.as_str()),
            ("state", state.as_str()),
            ("nonce", nonce.as_str()),
            ("code_challenge", challenge.as_str()),
            ("code_challenge_method", "S256"),
        ]);
        if !prompt.is_empty() {
            url.query_pairs_mut().append_pair("prompt", prompt);
        }
        if let Some(age) = max_age {
            url.query_pairs_mut()
                .append_pair("max_age", &age.to_string());
        }
        for (name, value) in [("login_hint", hint), ("ui_locales", locales)] {
            if !value.is_empty() {
                url.query_pairs_mut().append_pair(name, value);
            }
        }
        Ok(vec![
            secret,
            self.settings.sign_in_seconds.to_string(),
            url.into(),
        ])
    }

    /// Spends the pending sign-in that a callback names and checks what the
    /// provider says about who signed in.
    pub(crate) fn callback(
        &mut self,
        db: &Db,
        secret: &str,
        state: &str,
        code: &str,
        error: &str,
    ) -> Result<Callback, &'static str> {
        let done = |words: &[&str]| {
            let words = words.iter().map(|word| (*word).to_owned()).collect();
            Ok(Callback::Done(words))
        };
        let expired = || done(&["expired"]);
        if !is_token(secret) {
            return expired();
        }
        // Only a callback carrying the right state spends the sign-in, so
        // another site cannot cancel it. The first such callback spends it,
        // whatever happens next.
        type Pending = (
            String,
            String,
            String,
            i64,
            String,
            Option<i64>,
            Option<i64>,
            Option<i64>,
            Option<String>,
        );
        let pending: Option<Pending> = db
            .query_row(
                "DELETE FROM oidc_logins WHERE digest=?1 AND state=?2
                 RETURNING nonce, verifier, return_to, expires_at, prompt, max_age, started,
                    connect_user, connect_session",
                params![digest(secret), digest(state)],
                |r| {
                    Ok((
                        r.get(0)?,
                        r.get(1)?,
                        r.get(2)?,
                        r.get(3)?,
                        r.get(4)?,
                        r.get(5)?,
                        r.get(6)?,
                        r.get(7)?,
                        r.get(8)?,
                    ))
                },
            )
            .optional()
            .map_err(|_| "storage")?;
        let Some((nonce, verifier, return_to, expires, prompt, max_age, started, user, session)) =
            pending
        else {
            let waiting: bool = db
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM oidc_logins WHERE digest=?1 AND expires_at>?2)",
                    params![digest(secret), now()?],
                    |r| r.get(0),
                )
                .map_err(|_| "storage")?;
            return if waiting {
                done(&["mismatch"])
            } else {
                expired()
            };
        };
        if expires <= now()? {
            return expired();
        }
        // Why it failed is one of these fixed words, never text of the provider
        // or of the address.
        let failed = |why: &str| done(&["failed", &return_to, why]);
        if error == "access_denied" {
            return done(&["declined", &return_to]);
        }
        if !error.is_empty() {
            return failed("provider");
        }
        if code.is_empty() || code.len() > 4096 {
            return failed("callback");
        }
        let step = Step {
            prompt_login: prompt == "login",
            max_age,
            // Kept with the sign-in: the setting may have changed since.
            started: started.unwrap_or(expires - LOGIN_SECONDS),
        };
        let (subject, name, email, auth_time, claims, verified) =
            match self.exchange(code, &verifier, &nonce, &step) {
                Ok(Some(identified)) => identified,
                Ok(None) => return failed("token"),
                Err(_) => return failed("exchange"),
            };
        Ok(Callback::Person(Person {
            return_to,
            connect: user.zip(session),
            subject,
            name,
            email,
            verified,
            auth_time,
            claims,
        }))
    }

    /// Whether the provider has said that this account is deleted.
    pub(crate) fn purged(&self, db: &Db, subject: &str) -> Result<bool, &'static str> {
        db.query_row(
            "SELECT EXISTS(SELECT 1 FROM oidc_purged
             WHERE client=?1 AND rtrim(issuer,'/')=?2 AND subject=?3 AND expires_at>?4)",
            params![
                self.settings.client_id,
                self.settings.issuer,
                subject,
                now()?
            ],
            |r| r.get(0),
        )
        .map_err(|_| "storage")
    }

    pub(crate) fn accounts(&self) -> bool {
        self.settings.accounts
    }

    pub(crate) fn issuer(&self) -> &str {
        &self.settings.issuer
    }

    /// A sign-in that connects the provider to an account, for the session
    /// that asked for it.
    pub(crate) fn begin_connect(
        &mut self,
        db: &Db,
        return_to: &str,
        connect: (i64, &str),
    ) -> Reply {
        self.begin(db, return_to, "", "", ["", ""], Some(connect))
    }

    fn finish(&mut self, db: &Db, secret: &str, state: &str, code: &str, error: &str) -> Reply {
        let person = match self.callback(db, secret, state, code, error)? {
            Callback::Done(reply) => return Ok(reply),
            Callback::Person(person) => person,
        };
        let failed = |why: &str| {
            Ok(vec![
                "failed".to_owned(),
                person.return_to.clone(),
                why.to_owned(),
            ])
        };
        // One that was begun to connect an account signs nobody in here.
        if person.connect.is_some() {
            return failed("callback");
        }
        let issuer = self.discover()?.issuer.clone();
        let session = token()?;
        let now = now()?;
        let tx = db.write().map_err(|_| "storage")?;
        tx.execute(
            "DELETE FROM oidc_sessions WHERE digest IN
             (SELECT digest FROM oidc_sessions WHERE expires_at<=?1 LIMIT 128)",
            params![now],
        )
        .map_err(|_| "storage")?;
        // The account may have been deleted while the code was being exchanged.
        let purged: bool = tx
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM oidc_purged
                 WHERE client=?1 AND issuer=?2 AND subject=?3 AND expires_at>?4)",
                params![self.settings.client_id, issuer, person.subject, now],
                |r| r.get(0),
            )
            .map_err(|_| "storage")?;
        if purged {
            return failed("removed");
        }
        tx.execute(
            "INSERT INTO oidc_sessions
             (digest, client, issuer, subject, name, email, expires_at, claims)
             VALUES (?1,?2,?3,?4,?5,?6,?7,?8)",
            params![
                digest(&session),
                self.settings.client_id,
                issuer,
                person.subject,
                person.name,
                person.email,
                now + self.settings.session_seconds,
                person.claims
            ],
        )
        .map_err(|_| "storage")?;
        tx.commit().map_err(|_| "storage")?;
        let Person {
            return_to,
            subject,
            name,
            email,
            auth_time,
            claims,
            ..
        } = person;
        let mut reply = vec![
            "signed_in".to_owned(),
            session,
            self.settings.session_seconds.to_string(),
            return_to,
            subject,
            name,
            email,
            auth_time.map(|t| t.to_string()).unwrap_or_default(),
        ];
        if claims != "{}" {
            reply.push(claims);
        }
        Ok(reply)
    }

    // `None` means the provider's answer did not check out.
    fn exchange(
        &mut self,
        code: &str,
        verifier: &str,
        nonce: &str,
        step: &Step,
    ) -> Result<Option<Identified>, &'static str> {
        let url = self.discover()?.token.clone();
        let body = form(&[
            ("grant_type", "authorization_code"),
            ("code", code),
            ("redirect_uri", &self.settings.redirect_uri),
            ("code_verifier", verifier),
        ]);
        let tokens = self.json(url, Some(body))?;
        let Some(jws) = text(&tokens, "id_token").and_then(read_jws) else {
            return Ok(None);
        };
        if jws.typ.is_some() && !has_type(&jws, "jwt") || !self.signed(&jws)? {
            return Ok(None);
        }
        let claims = &jws.claims;
        let now = now()?;
        let issuer = self.discover()?.issuer.clone();
        let client = self.settings.client_id.as_str();
        if text(claims, "iss") != Some(issuer.as_str())
            || !for_client(claims, client)
            || !current(claims, now)
            || !text(claims, "nonce").is_some_and(|n| same(n, nonce))
        {
            return Ok(None);
        }
        let Some(subject) = text(claims, "sub").filter(|s| subject_ok(s)) else {
            return Ok(None);
        };
        let Ok(auth_time) = authenticated(claims, now, step) else {
            return Ok(None);
        };
        let named = self.named_claims(claims);
        Ok(Some((
            subject.to_owned(),
            clean(claims.get("name"), 200),
            // An address the provider calls unverified is not passed on.
            if claims.get("email_verified") == Some(&Value::Bool(false)) {
                String::new()
            } else {
                clean(claims.get("email"), 254)
            },
            auth_time,
            named,
            claims.get("email_verified") == Some(&Value::Bool(true)),
        )))
    }

    // The claims that the settings name, as the signed token has them. One that
    // would pass the limit is left out.
    fn named_claims(&self, claims: &Map<String, Value>) -> String {
        // Counted as it is written: the limit is on the bytes that are kept.
        // The braces are two, and the first claim has no comma.
        let (mut kept, mut size) = (Map::new(), 1);
        for name in &self.settings.claims {
            let Some(value) = claims.get(name).filter(|value| readable(value, 1)) else {
                continue;
            };
            // Its quoted name, a colon, its value and a comma.
            let more = Value::from(name.as_str()).to_string().len() + value.to_string().len() + 2;
            if size + more <= MAX_CLAIMS {
                size += more;
                kept.insert(name.clone(), value.clone());
            }
        }
        Value::Object(kept).to_string()
    }

    fn claims(&self, db: &Db, secret: &str) -> Reply {
        if !is_token(secret) {
            return Err("credentials");
        }
        let claims: String = db
            .query_row(
                "SELECT claims FROM oidc_sessions
                 WHERE digest=?1 AND expires_at>?2 AND rtrim(issuer,'/')=?3 AND client=?4",
                params![
                    digest(secret),
                    now()?,
                    self.settings.issuer,
                    self.settings.client_id
                ],
                |r| r.get(0),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("credentials")?;
        Ok(vec![claims])
    }

    fn session(&self, db: &Db, secret: &str) -> Reply {
        if !is_token(secret) {
            return Err("credentials");
        }
        let (subject, name, email): (String, String, String) = db
            .query_row(
                "SELECT subject, name, email FROM oidc_sessions
                 WHERE digest=?1 AND expires_at>?2 AND rtrim(issuer,'/')=?3 AND client=?4",
                params![
                    digest(secret),
                    now()?,
                    self.settings.issuer,
                    self.settings.client_id
                ],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("credentials")?;
        Ok(vec![csrf(secret), subject, name, email])
    }

    fn logout(&mut self, db: &Db, secret: &str, proof: &str) -> Reply {
        if !is_token(secret) || !is_token(proof) || !same(&csrf(secret), proof) {
            return Err("credentials");
        }
        let removed = db
            .execute(
                "DELETE FROM oidc_sessions WHERE digest=?1 AND client=?2",
                params![digest(secret), self.settings.client_id],
            )
            .map_err(|_| "storage")?;
        if removed != 1 {
            return Err("credentials");
        }
        // The local session is gone even when the provider cannot be reached.
        let endpoint = self.discover().ok().and_then(|d| d.end_session.clone());
        let Some(mut url) = endpoint else {
            return Ok(vec![String::new()]);
        };
        url.query_pairs_mut()
            .append_pair("client_id", &self.settings.client_id);
        if let Some(uri) = &self.settings.post_logout_redirect_uri {
            url.query_pairs_mut()
                .append_pair("post_logout_redirect_uri", uri);
        }
        Ok(vec![url.into()])
    }

    // Checks what every signed back-channel message needs: signature, type,
    // issuer and an audience of this client alone.
    fn message<'a>(
        &mut self,
        raw: &'a str,
        types: &[&'static str],
    ) -> Result<(Jws<'a>, &'static str, String), &'static str> {
        let jws = read_jws(raw).ok_or("invalid_request")?;
        let kind = types
            .iter()
            .copied()
            .find(|t| has_type(&jws, t))
            .ok_or("invalid_request")?;
        if !self.signed(&jws)? {
            return Err("authentication_failed");
        }
        let issuer = self.discover()?.issuer.clone();
        if text(&jws.claims, "iss") != Some(issuer.as_str()) {
            return Err("invalid_issuer");
        }
        if audiences(&jws.claims) != [self.settings.client_id.as_str()] {
            return Err("invalid_audience");
        }
        Ok((jws, kind, issuer))
    }

    fn notice(&mut self, db: &Db, raw: &str) -> Reply {
        let (jws, _, issuer) = self.message(raw.trim(), &["secevent+jwt"])?;
        let claims = &jws.claims;
        let now = now()?;
        let iat = time(claims, "iat")
            .filter(|iat| (now - iat).abs() <= NOTICE_AGE)
            .ok_or("invalid_request")?;
        if claims.contains_key("nonce") || claims.contains_key("exp") {
            return Err("invalid_request");
        }
        let events = claims
            .get("events")
            .and_then(Value::as_object)
            .filter(|e| e.len() == 1)
            .ok_or("invalid_request")?;
        let event = events.keys().next().map(String::as_str);
        let subject = match event {
            Some(VERIFICATION) => None,
            Some(PURGED) => Some(named_subject(claims, &issuer)?),
            _ => return Err("invalid_request"),
        };
        let tx = db.write().map_err(|_| "storage")?;
        // Remember the ID for as long as the message would still be accepted.
        use_once(&tx, claims, &issuer, iat + NOTICE_AGE + SKEW, now)?;
        if let Some(subject) = subject {
            let client = &self.settings.client_id;
            tx.execute(
                "DELETE FROM oidc_sessions WHERE client=?1 AND issuer=?2 AND subject=?3",
                params![client, issuer, subject],
            )
            .map_err(|_| "storage")?;
            if self.settings.accounts {
                crate::identity::outside_ended(&tx, &self.settings.issuer, subject, true)?;
            }
            // Outlives any sign-in that had already started.
            tx.execute("DELETE FROM oidc_purged WHERE expires_at<=?1", params![now])
                .map_err(|_| "storage")?;
            tx.execute(
                "INSERT INTO oidc_purged VALUES (?1,?2,?3,?4)
                 ON CONFLICT(client,issuer,subject) DO UPDATE SET expires_at=excluded.expires_at",
                params![client, issuer, subject, now + MAX_LOGIN_SECONDS + SKEW],
            )
            .map_err(|_| "storage")?;
        }
        tx.commit().map_err(|_| "storage")?;
        Ok(match subject {
            Some(subject) => vec!["purged".to_owned(), subject.to_owned()],
            None => vec!["verification".to_owned(), String::new()],
        })
    }

    fn question(&mut self, db: &Db, raw: &str) -> Reply {
        let (jws, kind, issuer) = self.message(
            raw.trim(),
            &["data-export-query+jwt", "subscriptions-query+jwt"],
        )?;
        let claims = &jws.claims;
        let now = now()?;
        let exp = time(claims, "exp")
            .filter(|exp| exp + SKEW > now)
            .ok_or("authentication_failed")?;
        let iat = time(claims, "iat")
            .filter(|iat| now - iat <= QUESTION_AGE && *iat <= now + SKEW)
            .ok_or("authentication_failed")?;
        if claims.contains_key("nonce") || claims.contains_key("events") {
            return Err("invalid_request");
        }
        let subject = named_subject(claims, &issuer)?;
        let tx = db.write().map_err(|_| "storage")?;
        let until = (exp + SKEW).min(iat + QUESTION_AGE) + 1;
        use_once(&tx, claims, &issuer, until, now)?;
        tx.commit().map_err(|_| "storage")?;
        let kind = if kind.starts_with("data") {
            "data_export"
        } else {
            "subscriptions"
        };
        Ok(vec![kind.to_owned(), subject.to_owned()])
    }
}

fn named_subject<'a>(
    claims: &'a Map<String, Value>,
    issuer: &str,
) -> Result<&'a str, &'static str> {
    claims
        .get("sub_id")
        .and_then(Value::as_object)
        .filter(|s| text(s, "format") == Some("iss_sub") && text(s, "iss") == Some(issuer))
        .and_then(|s| text(s, "sub"))
        .filter(|s| subject_ok(s))
        .ok_or("invalid_request")
}

// A `jti` is required and accepted once.
fn use_once(
    db: &Db,
    claims: &Map<String, Value>,
    issuer: &str,
    until: i64,
    now: i64,
) -> Result<(), &'static str> {
    let id = text(claims, "jti")
        .filter(|id| !id.is_empty() && id.len() <= 255)
        .ok_or("invalid_request")?;
    db.execute(
        "DELETE FROM oidc_tokens WHERE digest IN
         (SELECT digest FROM oidc_tokens WHERE expires_at<?1 LIMIT 128)",
        params![now],
    )
    .map_err(|_| "storage")?;
    let added = db
        .execute(
            "INSERT INTO oidc_tokens VALUES (?1,?2) ON CONFLICT(digest) DO NOTHING",
            params![digest(&format!("{issuer}\0{id}")), until],
        )
        .map_err(|_| "storage")?;
    if added != 1 {
        return Err("invalid_request");
    }
    Ok(())
}

#[cfg(test)]
#[path = "../../tests/oidc_service.rs"]
mod tests;
