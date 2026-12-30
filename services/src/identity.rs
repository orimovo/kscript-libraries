//! The service owns password verification, the clock and token generation.
//! No identity query, path or credential is taken from application SQL.
use crate::mail::Mailer;
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier, password_hash::SaltString};
use hmac::{Hmac, KeyInit, Mac};
use rusqlite::{Connection, OpenFlags, TransactionBehavior};
use sha2::{Digest, Sha256};
use std::{
    path::{Path, PathBuf},
    sync::Arc,
    time::{Duration, Instant},
};

type Reply = Result<Vec<String>, &'static str>;

// A browser session is live until its fixed end and, with a quiet limit, only
// while somebody uses it. A visit in the future comes from a clock that was
// ahead, and says nothing.
macro_rules! live {
    () => {
        "expires_at>unixepoch('subsec')
         AND (idle_seconds IS NULL OR abs(unixepoch('subsec')-seen_at)<idle_seconds)"
    };
}

pub(crate) mod accounts;
mod codes;
pub(crate) mod db;
mod guests;
mod hashes;
mod kept;
mod keys;
#[cfg(all(test, unix))]
pub(crate) use keys::from_base64url;
pub(crate) use keys::{Es256, base64url, es256};
mod mailer;
mod outside;
mod passkeys;
mod schema;
mod seal;
mod tokens;
mod values;

pub use accounts::Access;
pub use codes::Lifetimes;
use codes::Purpose;
use db::{Db, OptionalExtension, params};
pub use mailer::Settings as MailSettings;
pub(crate) use outside::ended as outside_ended;
pub use passkeys::Settings as PasskeySettings;
pub use tokens::TokenLimits;

/// `identity`: the path of a file, or the address of a PostgreSQL database
/// with what it takes to reach it.
#[derive(Clone, Default)]
pub struct Place {
    pub url: String,
    pub ca: Option<String>,
    /// Keeps the stores of several sites apart in one database.
    pub name: Option<String>,
    pub private: bool,
    /// The Redis server for sessions, and the authority of its certificate.
    pub sessions: Option<String>,
    pub sessions_ca: Option<String>,
}

impl Place {
    pub(crate) fn on_server(&self) -> bool {
        self.url.starts_with("postgres://") || self.url.starts_with("postgresql://")
    }

    fn server(&self) -> db::Server<'_> {
        db::Server {
            url: &self.url,
            ca: self.ca.as_deref(),
            name: self.name.as_deref(),
            private: self.private,
            steps: schema::STEPS,
        }
    }
}

/// `sessions` in the configuration: the longest a sign-in lasts and may stay
/// quiet, whatever the program asks for. It only shortens.
#[derive(Clone, Copy, Default, serde::Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields, default)]
pub struct Sessions {
    seconds: Option<i64>,
    idle_seconds: Option<i64>,
}

impl Sessions {
    fn lasts(self, asked: i64) -> i64 {
        self.seconds.map_or(asked, |most| asked.min(most))
    }

    /// The quiet time of a sign-in that lasts `ttl`, from what was asked for.
    fn quiet(self, asked: Option<i64>, ttl: i64) -> Option<i64> {
        let most = self.idle_seconds.filter(|most| *most <= ttl);
        match (asked, most) {
            (Some(asked), Some(most)) => Some(asked.min(most)),
            (asked, most) => asked.or(most),
        }
        .filter(|quiet| *quiet <= ttl)
    }
}

pub struct Identity {
    db: Db,
    place: Place,
    throttle: AuthThrottle,
    outbox: Option<PathBuf>,
    tidied: Option<Instant>,
    mail: Option<mailer::Mail>,
    codes: Lifetimes,
    sessions: Sessions,
    access: Option<Access>,
    guests: guests::Guests,
    tokens: Option<TokenLimits>,
    passkeys: Option<passkeys::Passkeys>,
    /// The shortest new password, `passwordMinimum` of the settings.
    password_minimum: usize,
    /// See `refusal_floor`.
    costs: Costs,
    /// Password checks that run at once while old hashes are held. See `turns`.
    turns: i64,
}

#[derive(serde::Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct AuthThrottle {
    max_attempts: i64,
    window_seconds: i64,
}

impl Default for AuthThrottle {
    fn default() -> Self {
        Self {
            max_attempts: 5,
            window_seconds: 60,
        }
    }
}

const BUSY: Duration = Duration::from_secs(3);
const MAX_PENDING_ATTEMPTS: i64 = 16_384;
const RECOVERY_COOLDOWN: i64 = 60;
const MAX_SESSION: i64 = 2_592_000;
const MIN_IDLE: i64 = 300;
/// How often a visit is written down for a session with a quiet limit.
const SEEN_SECONDS: i64 = 60;
const MINIMUM_PASSWORD: usize = 15;
/// The lowest that `passwordMinimum` may set for a project.
const LOWEST_PASSWORD_MINIMUM: usize = 8;
/// Kept instead of a hash by an account that has no password. No password
/// verifies against it.
const NO_PASSWORD: &str = "!";
const MAX_MAC_KEY: usize = 1024;
const MAX_MAC_MESSAGE: usize = 65_536;

fn is_token(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

// Browser secrets are random, private HttpOnly values. Only their digest is
// persisted. The form token has a distinct domain from the database lookup.
pub(crate) fn csrf(secret: &str) -> String {
    digest(&format!("kscript.auth.csrf.v1\0{secret}"))
}

pub(crate) fn proof(secret: &str, submitted: &str) -> Result<(), &'static str> {
    if is_token(secret) && is_token(submitted) && digest(&csrf(secret)) == digest(submitted) {
        Ok(())
    } else {
        Err("credentials")
    }
}

/// Whether a project may set this as its shortest password.
pub fn allows_minimum(minimum: usize) -> bool {
    (LOWEST_PASSWORD_MINIMUM..=MINIMUM_PASSWORD).contains(&minimum)
}

fn validate_new_password(password: &str, minimum: usize) -> Result<(), &'static str> {
    if password.len() > 1024 || password.chars().count() < minimum {
        return Err("input");
    }
    Ok(())
}

// Private databases carry distinct application IDs. Never initialise one over
// another application's schema. Leave URI interpretation and symlinks off.
pub(super) fn database(path: &str, app_id: i32, schema: &str) -> Result<Connection, &'static str> {
    if !Path::new(path).is_absolute() {
        return Err("storage");
    }
    let mut options = std::fs::OpenOptions::new();
    options.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    if let Err(e) = options.open(path)
        && e.kind() != std::io::ErrorKind::AlreadyExists
    {
        return Err("storage");
    }
    let info = std::fs::symlink_metadata(path).map_err(|_| "storage")?;
    if !info.is_file() {
        return Err("storage");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if info.mode() & 0o077 != 0 || info.nlink() != 1 {
            return Err("storage");
        }
    }
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NOFOLLOW;
    let mut db = Connection::open_with_flags(path, flags).map_err(|_| "storage")?;
    crate::test_clock::apply(&db);
    db.busy_timeout(BUSY).map_err(|_| "storage")?;
    db.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA foreign_keys=ON; PRAGMA synchronous=FULL;")
        .map_err(|_| "storage")?;
    let tx = db
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(|_| "storage")?;
    let id: i32 = tx
        .query_row("PRAGMA application_id", [], |r| r.get(0))
        .map_err(|_| "storage")?;
    if id == 0 {
        let empty: bool = tx
            .query_row("SELECT NOT EXISTS(SELECT 1 FROM sqlite_schema)", [], |r| {
                r.get(0)
            })
            .map_err(|_| "storage")?;
        if !empty {
            return Err("storage");
        }
        tx.execute_batch(schema).map_err(|_| "storage")?;
        tx.pragma_update(None, "application_id", app_id)
            .map_err(|_| "storage")?;
    } else if id != app_id {
        return Err("storage");
    }
    tx.commit().map_err(|_| "storage")?;
    db.execute_batch("PRAGMA journal_mode=WAL;")
        .map_err(|_| "storage")?;
    Ok(db)
}

/// The store in a file: its tables, and what an older file lacks.
fn file(path: &str) -> Result<Db, &'static str> {
    let mut db = database(
        path,
        i32::from_be_bytes(*b"KSID"),
        "
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            subject TEXT NOT NULL UNIQUE,
            address TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL
        ) STRICT;
        CREATE TABLE sessions (
            digest TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at REAL NOT NULL
        ) STRICT;
        CREATE INDEX session_expiry ON sessions(expires_at);
    ",
    )?;
    db.execute_batch(
        "
        CREATE INDEX IF NOT EXISTS session_user ON sessions(user_id);
        CREATE INDEX IF NOT EXISTS users_old_hash ON users(password_hash)
            WHERE substr(password_hash,1,31)<>'$argon2id$v=19$m=19456,t=2,p=1$' AND password_hash<>'!';
        CREATE TABLE IF NOT EXISTS browsers (
            digest TEXT PRIMARY KEY,
            user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            expires_at REAL NOT NULL
        ) STRICT;
        CREATE INDEX IF NOT EXISTS browser_expiry ON browsers(expires_at);
        CREATE INDEX IF NOT EXISTS browser_user ON browsers(user_id);
        CREATE TABLE IF NOT EXISTS password_resets (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            digest TEXT NOT NULL UNIQUE,
            expires_at INTEGER NOT NULL
        ) STRICT;
        CREATE INDEX IF NOT EXISTS reset_expiry ON password_resets(expires_at);
        CREATE TABLE IF NOT EXISTS auth_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            digest TEXT NOT NULL,
            expires_at REAL NOT NULL
        ) STRICT;
        CREATE INDEX IF NOT EXISTS attempt_expiry ON auth_attempts(expires_at);
        CREATE INDEX IF NOT EXISTS attempt_key ON auth_attempts(digest, expires_at);
    ",
    )
    .map_err(|_| "storage")?;
    accounts::migrate(&mut db)?;
    // A deleted account must not stay readable in the free pages.
    db.execute_batch("PRAGMA secure_delete=ON")
        .map_err(|_| "storage")?;
    Ok(db.into())
}

/// The store on a server. Every host signs with the same keys.
fn server(place: &Place) -> Result<Db, &'static str> {
    let db = Db::server(&place.server())?;
    for name in ["guest_key", "passkey_key"] {
        db.execute(
            "INSERT INTO settings(name,value) VALUES(?1,?2) ON CONFLICT(name) DO NOTHING",
            params![name, token()?],
        )
        .map_err(|_| "storage")?;
    }
    Ok(db)
}

pub(super) fn bound(text: &str, min: i64, max: i64) -> Result<i64, &'static str> {
    let value = text.parse::<i64>().map_err(|_| "input")?;
    if !(min..=max).contains(&value) || value.to_string() != text {
        return Err("input");
    }
    Ok(value)
}

pub(crate) fn token() -> Result<String, &'static str> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|_| "random")?;
    let mut output = String::with_capacity(64);
    for byte in bytes {
        use std::fmt::Write;
        write!(output, "{byte:02x}").expect("writing to a String cannot fail");
    }
    Ok(output)
}

pub(crate) fn digest(value: &str) -> String {
    format!("{:x}", Sha256::digest(value.as_bytes()))
}

pub(super) fn digest_bytes(value: &[u8]) -> String {
    format!("{:x}", Sha256::digest(value))
}

fn hash_password(password: &str) -> Result<String, &'static str> {
    if password.is_empty() || password.len() > 1024 {
        return Err("input");
    }
    #[cfg(test)]
    CHECKED.with_borrow_mut(|checked| checked.push(OWN_KIND.to_owned()));
    let mut salt = [0u8; 16];
    getrandom::fill(&mut salt).map_err(|_| "random")?;
    let salt = SaltString::encode_b64(&salt).map_err(|_| "crypto")?;
    Argon2::default()
        .hash_password(password.as_bytes(), &salt)
        .map(|hash| hash.to_string())
        .map_err(|_| "crypto")
}

// PasswordVerifier reads work factors from the PHC string. Accept only hashes
// using our fixed profile before asking the library to allocate any memory.
fn verify_password(password: &str, encoded: &str) -> bool {
    if password.is_empty() || password.len() > 1024 || encoded.len() > 128 {
        return false;
    }
    let Some(hash) = own_profile(encoded) else {
        return false;
    };
    Argon2::default()
        .verify_password(password.as_bytes(), &hash)
        .is_ok()
}

// Argon2 as another system made it, such as at an import that asked to keep it.
// The bounds keep one sign-in at 64 MiB and a few passes. Our own settings are
// not one of these.
fn other_profile(encoded: &str) -> Option<PasswordHash<'_>> {
    if encoded.len() > 256 || own_profile(encoded).is_some() {
        return None;
    }
    let hash = PasswordHash::new(encoded).ok()?;
    let params = argon2::Params::try_from(&hash).ok()?;
    (matches!(hash.algorithm.as_str(), "argon2id" | "argon2i")
        && hash.version == Some(19)
        && params.m_cost() <= 65_536
        && params.t_cost() <= 4
        && params.p_cost() <= 4
        && hash.salt.is_some()
        && hash
            .hash
            .is_some_and(|output| (16..=64).contains(&output.len())))
    .then_some(hash)
}

// Ours, or Argon2 of another system.
fn verify_argon2(password: &str, encoded: &str) -> bool {
    if verify_password(password, encoded) {
        return true;
    }
    !password.is_empty()
        && password.len() <= 1024
        && other_profile(encoded).is_some_and(|hash| {
            Argon2::default()
                .verify_password(password.as_bytes(), &hash)
                .is_ok()
        })
}

// A bcrypt hash of another system. Only an import that asked to keep it stores
// one, and the cost bounds what one sign-in takes. bcrypt reads 72 bytes.
fn bcrypt_hash(encoded: &str) -> bool {
    encoded.len() == 60
        && ["$2a$", "$2b$", "$2y$"]
            .iter()
            .any(|version| encoded.starts_with(version))
        && encoded
            .parse::<bcrypt::HashParts>()
            .is_ok_and(|parts| (4..=12).contains(&parts.get_cost()))
}

// The hash that an account holds: ours, or one kept from another system.
fn verify_stored(password: &str, encoded: &str) -> bool {
    #[cfg(test)]
    CHECKED.with_borrow_mut(|checked| checked.push(work_of(encoded).to_owned()));
    verify_argon2(password, encoded)
        || (!password.is_empty()
            && password.len() <= 1024
            && bcrypt_hash(encoded)
            && bcrypt::verify(password, encoded).unwrap_or(false))
}

// The algorithm and costs of a stored hash of another system: what its time
// depends on.
fn kind_of(hash: &str) -> &str {
    if hash.starts_with("$2") {
        return hash.get(..7).unwrap_or(hash);
    }
    match hash.match_indices('$').nth(3) {
        Some((end, _)) => &hash[..=end],
        None => hash,
    }
}

// What the time of a check depends on. Versions of bcrypt take the same.
fn work_of(hash: &str) -> &str {
    let kind = kind_of(hash);
    match kind.starts_with("$2") {
        true => kind.get(4..).unwrap_or(kind),
        false => kind,
    }
}

/// How a hash of our own settings starts. An imported one with these settings
/// but another salt or output length starts so too, and takes as long.
const OWN_KIND: &str = "$argon2id$v=19$m=19456,t=2,p=1$";
// The checks that this thread made, so a test can compare them.
#[cfg(test)]
thread_local! {
    static CHECKED: std::cell::RefCell<Vec<String>> = const { std::cell::RefCell::new(Vec::new()) };
}

/// What a check of each kind of hash took here, the first time it was made.
type Costs = std::collections::HashMap<String, Duration>;

/// Makes one check and keeps what it took, if it is the first of its kind.
fn timed<T>(costs: &mut Costs, kind: &str, check: impl FnOnce() -> T) -> T {
    let start = Instant::now();
    let result = check();
    if !costs.contains_key(kind) {
        costs.insert(kind.to_owned(), start.elapsed());
    }
    result
}

/// Checks `password` against the hash of the account, if there is one. Every
/// refusal does the same work: one check of our own kind and one of each kind
/// in `held`.
fn check_alike(
    password: &str,
    stored: Option<&str>,
    held: &[(String, String)],
    costs: &mut Costs,
) -> Result<bool, &'static str> {
    if stored.is_some_and(|hash| timed(costs, work_of(hash), || verify_stored(password, hash))) {
        return Ok(true);
    }
    check_rest(password, stored, held, costs)?;
    Ok(false)
}

/// The checks of a refusal beside the one of the account's hash, which takes
/// the place of the one of its kind. `held` has a hash for each of the others.
/// The checks run one after another, so they need the memory of one.
fn check_rest(
    password: &str,
    stored: Option<&str>,
    held: &[(String, String)],
    costs: &mut Costs,
) -> Result<(), &'static str> {
    if stored.is_none_or(|hash| work_of(hash) != OWN_KIND) {
        timed(costs, OWN_KIND, || hash_password(password))?;
    }
    for (kind, other) in held {
        if stored.is_none_or(|hash| work_of(hash) != work_of(kind)) {
            timed(costs, work_of(kind), || verify_stored(password, other));
        }
    }
    Ok(())
}

fn own_profile(encoded: &str) -> Option<PasswordHash<'_>> {
    let hash = PasswordHash::new(encoded).ok()?;
    (encoded.len() <= 128
        && hash.algorithm.as_str() == "argon2id"
        && hash.version == Some(19)
        && hash.params.as_str() == "m=19456,t=2,p=1"
        && hash.salt.is_some_and(|salt| salt.as_str().len() == 22)
        && hash.hash.is_some_and(|output| output.len() == 32))
    .then_some(hash)
}

// Errors carry a fixed code. Never add the key or message to them.
fn keyed_mac(key: &[u8], message: &[u8]) -> Result<Hmac<hmac_sha2::Sha256>, &'static str> {
    if key.is_empty() || key.len() > MAX_MAC_KEY || message.len() > MAX_MAC_MESSAGE {
        return Err("input");
    }
    let mut mac = Hmac::<hmac_sha2::Sha256>::new_from_slice(key).map_err(|_| "crypto")?;
    mac.update(message);
    Ok(mac)
}

fn sign(key: &[u8], message: &[u8]) -> Result<String, &'static str> {
    use std::fmt::Write;
    let mut output = String::with_capacity(64);
    for byte in keyed_mac(key, message)?.finalize().into_bytes() {
        write!(output, "{byte:02x}").expect("writing to a String cannot fail");
    }
    Ok(output)
}

// Parse the caller's lowercase hex, then let the MAC compare in constant time.
fn verify_mac(key: &[u8], message: &[u8], encoded: &str) -> Result<bool, &'static str> {
    let mac = keyed_mac(key, message)?;
    if !is_token(encoded) {
        return Ok(false);
    }
    let mut tag = [0u8; 32];
    for (index, byte) in tag.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&encoded[index * 2..index * 2 + 2], 16).map_err(|_| "crypto")?;
    }
    Ok(mac.verify_slice(&tag).is_ok())
}

const MAX_PUBLIC_KEY: usize = 1024;
const SSH_ED25519: &[u8] = b"ssh-ed25519";

fn b64() -> base64::engine::GeneralPurpose {
    base64::engine::general_purpose::STANDARD
}

fn decode_exact<const N: usize>(text: &str) -> Option<[u8; N]> {
    use base64::Engine;
    let bytes = b64().decode(text).ok()?;
    <[u8; N]>::try_from(bytes).ok()
}

// An `ssh-ed25519 BLOB [comment]` line or the 32 raw bytes in base64. Any other
// key type, length or encoding is refused, and nothing from the input is echoed.
fn public_key(text: &str) -> Result<[u8; 32], &'static str> {
    let key = parse_public_key(text)?;
    // A small-order key makes the identity-point forgery verify for any message.
    if is_small_order(&key) {
        return Err("input");
    }
    Ok(key)
}

// Every encoding (canonical, non-canonical and sign-bit variants) of the eight
// points of order dividing 8, derived from the curve (see the tests).
const SMALL_ORDER: [[u8; 32]; 14] = [
    [
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00,
    ],
    [
        0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00,
    ],
    [
        0x26, 0xe8, 0x95, 0x8f, 0xc2, 0xb2, 0x27, 0xb0, 0x45, 0xc3, 0xf4, 0x89, 0xf2, 0xef, 0x98,
        0xf0, 0xd5, 0xdf, 0xac, 0x05, 0xd3, 0xc6, 0x33, 0x39, 0xb1, 0x38, 0x02, 0x88, 0x6d, 0x53,
        0xfc, 0x05,
    ],
    [
        0xc7, 0x17, 0x6a, 0x70, 0x3d, 0x4d, 0xd8, 0x4f, 0xba, 0x3c, 0x0b, 0x76, 0x0d, 0x10, 0x67,
        0x0f, 0x2a, 0x20, 0x53, 0xfa, 0x2c, 0x39, 0xcc, 0xc6, 0x4e, 0xc7, 0xfd, 0x77, 0x92, 0xac,
        0x03, 0x7a,
    ],
    [
        0xec, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0x7f,
    ],
    [
        0xed, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0x7f,
    ],
    [
        0xee, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0x7f,
    ],
    [
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x80,
    ],
    [
        0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x80,
    ],
    [
        0x26, 0xe8, 0x95, 0x8f, 0xc2, 0xb2, 0x27, 0xb0, 0x45, 0xc3, 0xf4, 0x89, 0xf2, 0xef, 0x98,
        0xf0, 0xd5, 0xdf, 0xac, 0x05, 0xd3, 0xc6, 0x33, 0x39, 0xb1, 0x38, 0x02, 0x88, 0x6d, 0x53,
        0xfc, 0x85,
    ],
    [
        0xc7, 0x17, 0x6a, 0x70, 0x3d, 0x4d, 0xd8, 0x4f, 0xba, 0x3c, 0x0b, 0x76, 0x0d, 0x10, 0x67,
        0x0f, 0x2a, 0x20, 0x53, 0xfa, 0x2c, 0x39, 0xcc, 0xc6, 0x4e, 0xc7, 0xfd, 0x77, 0x92, 0xac,
        0x03, 0xfa,
    ],
    [
        0xec, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff,
    ],
    [
        0xed, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff,
    ],
    [
        0xee, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
        0xff, 0xff,
    ],
];

fn is_small_order(point: &[u8]) -> bool {
    SMALL_ORDER.iter().any(|bad| bad[..] == *point)
}

fn parse_public_key(text: &str) -> Result<[u8; 32], &'static str> {
    if text.is_empty() || text.len() > MAX_PUBLIC_KEY {
        return Err("input");
    }
    if let Some(rest) = text.strip_prefix("ssh-ed25519 ") {
        let blob = rest.split(' ').next().unwrap_or("");
        let blob: [u8; 51] = decode_exact(blob).ok_or("input")?;
        let mut expected = Vec::with_capacity(51);
        expected.extend_from_slice(&(SSH_ED25519.len() as u32).to_be_bytes());
        expected.extend_from_slice(SSH_ED25519);
        expected.extend_from_slice(&32u32.to_be_bytes());
        if blob[..19] != expected[..] {
            return Err("input");
        }
        return Ok(blob[19..].try_into().expect("32 bytes remain"));
    }
    decode_exact(text).ok_or("input")
}

// A wrong length or encoding is simply not a valid signature.
fn verify_ed25519(key: &str, message: &str, signature: &str) -> Result<bool, &'static str> {
    use ring::signature::{ED25519, UnparsedPublicKey};
    if message.len() > MAX_MAC_MESSAGE {
        return Err("input");
    }
    let key = public_key(key)?;
    let Some(signature) = decode_exact::<64>(signature) else {
        return Ok(false);
    };
    // No honest signer produces a small-order R, so it is simply not valid.
    if is_small_order(&signature[..32]) {
        return Ok(false);
    }
    Ok(UnparsedPublicKey::new(&ED25519, key)
        .verify(message.as_bytes(), &signature)
        .is_ok())
}

fn key_pair(seed: &[u8; 32]) -> Result<ring::signature::Ed25519KeyPair, &'static str> {
    ring::signature::Ed25519KeyPair::from_seed_unchecked(seed).map_err(|_| "crypto")
}

// The private key is the 32-byte seed in base64.
fn sign_ed25519(private: &str, message: &str) -> Result<String, &'static str> {
    use base64::Engine;
    if message.len() > MAX_MAC_MESSAGE {
        return Err("input");
    }
    let mut seed: [u8; 32] = decode_exact(private).ok_or("input")?;
    let pair = key_pair(&seed);
    seed.fill(0);
    Ok(b64().encode(pair?.sign(message.as_bytes()).as_ref()))
}

fn generate_ed25519() -> Result<Vec<String>, &'static str> {
    use base64::Engine;
    use ring::signature::KeyPair;
    let mut seed = [0u8; 32];
    getrandom::fill(&mut seed).map_err(|_| "random")?;
    let pair = key_pair(&seed);
    let private = b64().encode(seed);
    seed.fill(0);
    Ok(vec![b64().encode(pair?.public_key().as_ref()), private])
}

pub fn crypto(fields: &[String]) -> Reply {
    if let [op] = fields
        && op == "crypto.ed25519KeyPair"
    {
        return generate_ed25519();
    }
    let value = match fields {
        [op, key, message, signature] if op == "crypto.verifyEd25519" => {
            u8::from(verify_ed25519(key, message, signature)?).to_string()
        }
        [op, private, message] if op == "crypto.signEd25519" => sign_ed25519(private, message)?,
        _ => return crypto_basic(fields),
    };
    Ok(vec![value])
}

fn crypto_basic(fields: &[String]) -> Reply {
    let value = match fields {
        [op, password] if op == "crypto.hashPassword" => hash_password(password)?,
        [op, password, encoded] if op == "crypto.verifyPassword" => {
            u8::from(verify_password(password, encoded)).to_string()
        }
        [op, password, encoded] if op == "crypto.verifyOldPassword" => {
            u8::from(verify_argon2(password, encoded)).to_string()
        }
        [op] if op == "crypto.randomToken" => token()?,
        [op, text] if op == "crypto.sha256" => digest(text),
        [op, key, message] if op == "crypto.hmacSha256" => {
            sign(key.as_bytes(), message.as_bytes())?
        }
        [op, key, message, mac] if op == "crypto.verifyHmacSha256" => {
            u8::from(verify_mac(key.as_bytes(), message.as_bytes(), mac)?).to_string()
        }
        _ => return hashes::crypto(fields),
    };
    Ok(vec![value])
}

// Match KScript's ASCII email boundary, including when a direct service call
// bypasses the typed package. Keep the original local part for display.
pub(super) fn address(text: &str) -> Result<String, &'static str> {
    let (local, domain) = text.split_once('@').ok_or("input")?;
    let domain = domain.to_ascii_lowercase();
    let (_, tld) = domain.rsplit_once('.').ok_or("input")?;
    if text.len() > 254
        || local.is_empty()
        || local.len() > 64
        || local.starts_with('.')
        || local.ends_with('.')
        || local.contains("..")
        || !local
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-/=?^_`{|}~.".contains(&b))
        || tld.len() < 2
        || !tld.bytes().all(|b| b.is_ascii_alphabetic())
        || domain.split('.').any(|label| {
            label.is_empty()
                || label.len() > 63
                || label.starts_with('-')
                || label.ends_with('-')
                || label.starts_with("xn--")
                || !label
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        })
    {
        return Err("input");
    }
    Ok(format!("{local}@{domain}"))
}

// Match users.address COLLATE NOCASE. Never persist submitted addresses for
// misses, and keep registration independent from password verification.
fn attempt_key(scope: &str, email: &str) -> String {
    digest(&format!(
        "kscript.auth.{scope}.v1\0{}",
        email.to_ascii_lowercase()
    ))
}

impl Identity {
    #[cfg(test)]
    pub fn open(path: &str, throttle: AuthThrottle) -> Result<Self, &'static str> {
        Self::open_at(testing::place(path), throttle)
    }

    pub fn open_at(place: Place, throttle: AuthThrottle) -> Result<Self, &'static str> {
        if !(1..=100).contains(&throttle.max_attempts)
            || !(1..=3600).contains(&throttle.window_seconds)
        {
            return Err("configuration");
        }
        let mut db = match place.on_server() {
            true => server(&place)?,
            false if place.ca.is_some() || place.name.is_some() && place.sessions.is_none() => {
                return Err("configuration");
            }
            false => file(&place.url)?,
        };
        if let Some(url) = &place.sessions {
            let server = crate::redis::Place {
                url,
                ca: place.sessions_ca.as_deref(),
                private: place.private,
            };
            db.keep_sessions(kept::Kept::open(server, place.name.as_deref())?);
            // Sessions that are rows of the store end here: they would count
            // again, unchanged, if the setting were taken away.
            for sql in ["DELETE FROM sessions", "DELETE FROM browsers"] {
                db.execute(sql, []).map_err(|_| "storage")?;
            }
        }
        Ok(Self {
            guests: guests::Guests::open(&db)?,
            tokens: None,
            passkeys: None,
            password_minimum: MINIMUM_PASSWORD,
            costs: Default::default(),
            turns: turns(std::env::var(SERVE_WORKERS).ok().as_deref(), cores()),
            db,
            place,
            throttle,
            outbox: None,
            tidied: None,
            mail: None,
            codes: Lifetimes::default(),
            sessions: Sessions::default(),
            access: None,
        })
    }

    /// Whether a connection to the server of the store hung.
    pub fn lost(&self) -> bool {
        self.db.lost()
    }

    // Reserve before Argon2 so separate provider processes cannot race past
    // the limit. A failed or interrupted attempt ages out on its own. Never
    // evict an active record to make space for another submitted address.
    fn reserve_attempt(
        &mut self,
        key: &str,
        guest: Option<&str>,
    ) -> Result<Option<i64>, &'static str> {
        let tx = self.db.write().map_err(|_| "storage")?;
        if let Some(secret) = guest {
            self.guests.require(&tx, secret)?;
        }
        tx.execute(
            "DELETE FROM auth_attempts WHERE id IN (
                SELECT id FROM auth_attempts WHERE expires_at<=unixepoch('subsec')
                ORDER BY expires_at LIMIT 128)",
            [],
        )
        .map_err(|_| "storage")?;
        let id = tx
            .query_row(
                "INSERT INTO auth_attempts(digest,expires_at)
             SELECT ?1,unixepoch('subsec')+?2
             WHERE (SELECT count(*) FROM auth_attempts) < ?3
             AND (SELECT count(*) FROM auth_attempts
                  WHERE digest=?1 AND expires_at>unixepoch('subsec')
                  AND expires_at<=unixepoch('subsec')+?2) < ?4
             RETURNING id",
                params![
                    key,
                    self.throttle.window_seconds,
                    MAX_PENDING_ATTEMPTS,
                    self.throttle.max_attempts
                ],
                |row| row.get(0),
            )
            .optional()
            .map_err(|_| "storage")?;
        tx.commit().map_err(|_| "storage")?;
        Ok(id)
    }

    // OpenID Connect sessions live in the identity database, away from
    // application SQL.
    pub(super) fn connection(&self) -> &Db {
        &self.db
    }

    pub fn with_recovery_outbox(mut self, path: Option<&str>) -> Result<Self, &'static str> {
        if let Some(path) = path {
            let dir = Path::new(path);
            self.outbox = Some(dir.to_owned());
            self.sweep()?;
        }
        Ok(self)
    }

    /// The operator's settings for powers over all accounts and for mail with
    /// links. Without them those operations stay off.
    pub fn with_accounts(
        mut self,
        access: Option<Access>,
        mail: Option<(MailSettings, Option<Arc<Mailer>>)>,
        codes: Option<Lifetimes>,
    ) -> Result<Self, &'static str> {
        if let Some(access) = &access {
            access.check()?;
        }
        if let Some(codes) = codes {
            self.codes = codes.checked()?;
        }
        if let Some((settings, mailer)) = mail {
            let dir = self.outbox.as_deref().ok_or("configuration")?;
            self.mail = Some(mailer::Mail::open(settings, mailer, dir, &self.place)?);
        }
        self.access = access;
        Ok(self)
    }

    /// The operator's longest life of a named token. Without it a token can
    /// last until somebody revokes it.
    /// A project's own shortest password. It can lower the default, never
    /// below 8, for imported accounts too.
    pub fn with_password_minimum(mut self, minimum: Option<usize>) -> Result<Self, &'static str> {
        if let Some(minimum) = minimum {
            if !allows_minimum(minimum) {
                return Err("configuration");
            }
            self.password_minimum = minimum;
        }
        Ok(self)
    }

    pub fn with_sessions(mut self, sessions: Option<Sessions>) -> Result<Self, &'static str> {
        if let Some(sessions) = sessions {
            let most = sessions.seconds.unwrap_or(MAX_SESSION);
            let idle = sessions.idle_seconds;
            if !(1..=MAX_SESSION).contains(&most)
                || idle.is_some_and(|idle| !(MIN_IDLE..=most).contains(&idle))
            {
                return Err("configuration");
            }
            self.sessions = sessions;
        }
        Ok(self)
    }

    pub fn with_tokens(mut self, limits: Option<TokenLimits>) -> Result<Self, &'static str> {
        if let Some(limits) = &limits {
            limits.check()?;
        }
        self.tokens = limits;
        Ok(self)
    }

    /// Before each request. A form post also reads its session here, so that
    /// Redis need not be asked again under the write lock.
    fn fresh(&self, browser: Option<&str>) {
        if let Some(kept) = self.db.kept() {
            kept.fresh();
            if let Some(secret) = browser {
                let _ = kept.visit(&self.db, secret);
            }
        }
    }

    pub fn call(&mut self, fields: &[String]) -> Reply {
        self.fresh(None);
        match fields {
            [op, email, password, profile @ ..] if op == "auth.register" => {
                let created = self.register(email, password, accounts::profile(profile)?, None)?;
                Ok(short(created, 0, !profile.is_empty()))
            }
            [op, email, password, ttl] if op == "auth.login" => {
                let ttl = self.sessions.lasts(bound(ttl, 1, MAX_SESSION)?);
                self.login(email, password, ttl)
            }
            // A library that knows the full record asks for it by name.
            [op, token, version @ ..] if op == "auth.user" => {
                let full = full(version)?;
                Ok(short(self.user(token)?, 0, full))
            }
            [op, token] if op == "auth.logout" => self.logout(token),
            [op, seconds @ ..] if op == "auth.beginBrowser" => {
                let (secret, seconds) = self.guests.begin(seconds)?;
                let proof = csrf(&secret);
                Ok(vec![secret, seconds.to_string(), proof])
            }
            [op, held @ ..] if op == "auth.guest" => guests::lasting(held),
            [op, secret, args @ ..] if op.starts_with("auth.values.") => {
                self.values(op, secret, args)
            }
            [op, secret, version @ ..] if op == "auth.browser" => {
                let full = full(version)?;
                Ok(short(self.browser(secret)?, 1, full))
            }
            [op, secret, submitted, args @ ..]
                if matches!(
                    op.as_str(),
                    "auth.browserPost"
                        | "auth.browserRegister"
                        | "auth.browserLogin"
                        | "auth.browserRotate"
                        | "auth.browserLogout"
                        | "auth.changePassword"
                        | "auth.requestRecovery"
                        | "auth.resetPassword"
                        | "auth.update"
                        | "auth.deleteAccount"
                        | "auth.requestCode"
                        | "auth.redeemCode"
                        | "auth.token.create"
                        | "auth.token.revoke"
                ) =>
            {
                proof(secret, submitted)?;
                self.fresh(Some(secret));
                match (op.as_str(), args) {
                    ("auth.browserPost", version) => {
                        let full = full(version)?;
                        Ok(short(self.browser(secret)?, 1, full))
                    }
                    ("auth.browserRegister", [email, password, profile @ ..]) => {
                        let profile = accounts::profile(profile)?;
                        match self.register(email, password, profile, Some(secret)) {
                            Ok(_) | Err("duplicate") => Ok(vec![]),
                            other => other,
                        }
                    }
                    ("auth.browserLogin", [email, password, life @ ..]) => {
                        let life = Life::read(life, self.sessions)?;
                        self.by_password(email, password, Some(secret), |tx, user| {
                            accounts::open_browser(tx, Some(secret), user, &life, "password")
                        })
                    }
                    ("auth.browserRotate", []) => self.rotate(secret),
                    ("auth.browserLogout", []) => self.end_browser(secret),
                    ("auth.browserLogout", [all, tokens @ ..]) if all == "everywhere" => {
                        self.end_everywhere(secret, with_tokens(tokens)?)
                    }
                    ("auth.changePassword", [current, password]) => {
                        self.change_password(secret, current, password)
                    }
                    ("auth.requestRecovery", [email]) => self.request_recovery(secret, email),
                    ("auth.resetPassword", [code, password]) => {
                        self.reset_password(secret, code, password)
                    }
                    ("auth.update", changes) => self.update_own(secret, changes),
                    ("auth.deleteAccount", [password]) => self.delete_own(secret, password),
                    ("auth.requestCode", [purpose, args @ ..]) => {
                        self.request_code(secret, purpose, args)
                    }
                    ("auth.redeemCode", [purpose, code, args @ ..]) => {
                        self.redeem_code(secret, purpose, code, args)
                    }
                    ("auth.token.create", args) => self.create_token(secret, args),
                    ("auth.token.revoke", [id]) => self.revoke_token(secret, id),
                    _ => Err("operation"),
                }
            }
            [op, secret, args @ ..] if op.starts_with("auth.passkey.") => {
                self.passkey_call(op, secret, args)
            }
            [op, key, args @ ..] if op.starts_with("auth.accounts.") => {
                self.accounts(op, key, args)
            }
            [op, args @ ..] => self.token_call(op, args),
            _ => Err("operation"),
        }
    }

    fn register(
        &mut self,
        email: &str,
        password: &str,
        profile: accounts::Profile,
        guest: Option<&str>,
    ) -> Reply {
        let address = address(email)?;
        validate_new_password(password, self.password_minimum)?;
        self.reserve_attempt(&attempt_key("register", &address), guest)?
            .ok_or("duplicate")?;
        let hash = hash_password(password)?;
        let tx = self.db.write().map_err(|_| "storage")?;
        if let Some(secret) = guest {
            self.guests.require(&tx, secret)?;
        }
        let created = accounts::insert(&tx, &address, &hash, &profile)?.ok_or("duplicate")?;
        tx.commit().map_err(|_| "storage")?;
        Ok(created)
    }

    fn login(&mut self, email: &str, password: &str, ttl: i64) -> Reply {
        self.by_password(email, password, None, |tx, user| {
            let token = token()?;
            if let Some(kept) = tx.kept() {
                let expires = kept.open_bearer(tx, &token, user, ttl)?;
                return Ok(vec![user.to_string(), token, expires.to_string()]);
            }
            let expires: i64 = tx
                .execute(
                    "DELETE FROM sessions WHERE rowid IN
                     (SELECT rowid FROM sessions WHERE expires_at<=unixepoch('subsec') LIMIT 128)",
                    [],
                )
                .and_then(|_| {
                    tx.query_row(
                        "INSERT INTO sessions(digest,user_id,expires_at)
                         VALUES(?1,?2,unixepoch('subsec')+?3)
                         RETURNING CAST(round(expires_at*1000) AS INTEGER)",
                        params![digest(&token), user, ttl],
                        |row| row.get(0),
                    )
                })
                .map_err(|_| "storage")?;
            Ok(vec![user.to_string(), token, expires.to_string()])
        })
    }

    /// One stored hash of each kind of another system that still waits for its
    /// first sign-in, by its algorithm and costs. The index gives the next kind
    /// without reading every account.
    fn old_kinds(&self) -> Result<Vec<(String, String)>, &'static str> {
        const NEXT: &str = "SELECT password_hash FROM users INDEXED BY users_old_hash
                 WHERE substr(password_hash,1,31)<>'$argon2id$v=19$m=19456,t=2,p=1$' AND password_hash<>'!'
                 AND password_hash>?1 ORDER BY password_hash LIMIT 1";
        let mut kinds: Vec<(String, String)> = Vec::new();
        let mut after = String::new();
        while kinds.len() < OLD_KINDS {
            let found: Option<String> = self
                .db
                .query_row(NEXT, [&after], |row| row.get(0))
                .optional()
                .map_err(|_| "storage")?;
            let Some(hash) = found else { break };
            let kind = kind_of(&hash).to_owned();
            // After every hash that starts the same way.
            after = format!("{kind}\u{7f}");
            if !kinds
                .iter()
                .any(|(held, _)| work_of(held) == work_of(&kind))
            {
                kinds.push((kind, hash));
            }
        }
        Ok(kinds)
    }

    /// How long a refused password check takes at least, so that its time does
    /// not say whose address it was. None while the store holds no hash of
    /// another system. It follows from what the checks of a refusal took here,
    /// so it is complete once those of one refusal were made.
    fn refusal_floor(&self, held: &[(String, String)]) -> Option<Duration> {
        if held.is_empty() {
            // One refusal also writes a mail. Hide the time that takes.
            return self.outbox.is_some().then_some(REFUSED);
        }
        let kinds = held.iter().map(|(kind, _)| work_of(kind));
        let all: Duration = std::iter::once(OWN_KIND)
            .chain(kinds)
            .filter_map(|kind| self.costs.get(kind))
            .sum();
        Some(REFUSED.max(all * 3 / 2))
    }

    /// Every way in with a password: a browser, a login for a program, or a
    /// named token. `open` makes the credential in the same transaction.
    fn by_password(
        &mut self,
        email: &str,
        password: &str,
        guest: Option<&str>,
        open: impl FnOnce(&Db, i64) -> Reply,
    ) -> Reply {
        // Set once a password is about to be checked. What is refused before
        // that says nothing about an account, and nobody waits for it.
        let mut wait = None;
        // Asked before the account is looked up and before the attempt is
        // counted, so a refusal says nothing about the address and costs it
        // nothing.
        let turn = match self.old_kinds()?.is_empty() {
            true => None,
            false => Some(self.take_turn()?),
        };
        let result = self.checked_password(email, password, guest, &mut wait, open);
        if result == Err("credentials")
            && let Some((start, floor)) = wait
        {
            pad(start, floor);
        }
        if let Some(turn) = turn {
            self.end_turn(turn);
        }
        result
    }

    /// While the store holds hashes of another system, only `self.turns`
    /// password checks run at once, counted across every worker. Any other is
    /// refused at once with `busy`. So is one that waited too long to ask.
    fn take_turn(&mut self) -> Result<i64, &'static str> {
        let tx = self.db.write().map_err(|error| match error {
            db::Error::Busy => "busy",
            _ => "storage",
        })?;
        // One that ends later than a new turn would was not made by this rule.
        tx.execute(
            "DELETE FROM auth_attempts WHERE digest=?1
             AND (expires_at<=unixepoch('subsec') OR expires_at>unixepoch('subsec')+?2)",
            params![TURN, TURN_SECONDS],
        )
        .map_err(|_| "storage")?;
        let turn = tx
            .query_row(
                "INSERT INTO auth_attempts(digest,expires_at)
                 SELECT ?1,unixepoch('subsec')+?2
                 WHERE (SELECT count(*) FROM auth_attempts WHERE digest=?1) < ?3
                 RETURNING id",
                params![TURN, TURN_SECONDS, self.turns],
                |row| row.get(0),
            )
            .optional()
            .map_err(|_| "storage")?;
        tx.commit().map_err(|_| "storage")?;
        turn.ok_or("busy")
    }

    /// The answer is already decided, so a turn that cannot be given back
    /// is left to run out.
    fn end_turn(&self, turn: i64) {
        let _ = self
            .db
            .execute("DELETE FROM auth_attempts WHERE id=?1", [turn]);
    }

    /// Counts an attempt and checks the password of someone already signed
    /// in. A hash of another system takes a turn first, so that a refusal for
    /// want of one costs no attempt. Gives the attempt, and whether it matched.
    fn verify_counted(
        &mut self,
        address: &str,
        password: &str,
        hash: &str,
    ) -> Result<(i64, bool), &'static str> {
        let turn = match own_profile(hash).is_some() || hash == NO_PASSWORD {
            true => None,
            false => Some(self.take_turn()?),
        };
        let attempt = self.reserve_attempt(&attempt_key("verify", address), None);
        let verified = matches!(attempt, Ok(Some(_))) && verify_stored(password, hash);
        if let Some(turn) = turn {
            self.end_turn(turn);
        }
        Ok((attempt?.ok_or("credentials")?, verified))
    }

    fn checked_password(
        &mut self,
        email: &str,
        password: &str,
        guest: Option<&str>,
        wait: &mut Option<(Instant, Duration)>,
        open: impl FnOnce(&Db, i64) -> Reply,
    ) -> Reply {
        if password.is_empty() || password.len() > 1024 {
            return Err("credentials");
        }
        let address = address(email).map_err(|_| "credentials")?;
        let key = attempt_key("verify", &address);
        let attempt = self.reserve_attempt(&key, guest)?.ok_or("credentials")?;
        let held = self.old_kinds()?;
        let start = Instant::now();
        let user: Option<(i64, String)> = self
            .db
            .query_row(
                "SELECT id,password_hash FROM users WHERE address=?1",
                [&address],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .optional()
            .map_err(|_| "storage")?;
        let account = user.filter(|(_, hash)| hash != NO_PASSWORD);
        // No account, or one without a password, costs what a wrong one does.
        let stored = account.as_ref().map(|(_, hash)| hash.as_str());
        let matched = check_alike(password, stored, &held, &mut self.costs)?;
        let Some((id, hash)) = account.filter(|_| matched) else {
            *wait = self.refusal_floor(&held).map(|floor| (start, floor));
            return Err("credentials");
        };
        if password.chars().count() < self.password_minimum
            || (password.len() > BCRYPT_READS && bcrypt_hash(&hash))
        {
            // Only an imported account can be here: its password is too short,
            // or bcrypt did not read all of it, so it is not taken over. Its owner
            // chooses a new password through the mailbox. The attempt stays counted.
            // It is a refusal, so it takes the work of one.
            check_rest(password, Some(&hash), &held, &mut self.costs)?;
            *wait = self.refusal_floor(&held).map(|floor| (start, floor));
            if self.outbox.is_some() {
                codes::unseen(self.mail_reset(None, &address))?;
            }
            return Err("credentials");
        }

        // What is refused from here on waits too.
        *wait = self.refusal_floor(&held).map(|floor| (start, floor));

        // A hash of another system becomes one of ours at the first sign-in.
        // Never hold a write lock during Argon2.
        let renewed = match own_profile(&hash) {
            None => Some(hash_password(password)?),
            Some(_) => None,
        };

        let tx = self.db.write().map_err(|_| "storage")?;
        // An overlapping password change must also fence off a login which
        // started before revocation. Never hold a write lock during Argon2.
        let current: Option<String> = tx
            .query_row("SELECT password_hash FROM users WHERE id=?1", [id], |row| {
                row.get(0)
            })
            .optional()
            .map_err(|_| "storage")?;
        if current.as_deref() != Some(hash.as_str()) {
            drop(tx);
            // Another first sign-in may have renewed the old hash meanwhile.
            // Check once more against what is stored now: ours, so never again.
            if renewed.is_some() && current.is_some_and(|now| own_profile(&now).is_some()) {
                return self.checked_password(email, password, guest, wait, open);
            }
            check_rest(password, Some(&hash), &held, &mut self.costs)?;
            *wait = self.refusal_floor(&held).map(|floor| (start, floor));
            return Err("credentials");
        }
        if let Some(renewed) = renewed {
            tx.execute(
                "UPDATE users SET password_hash=?2 WHERE id=?1",
                params![id, renewed],
            )
            .map_err(|_| "storage")?;
        }
        // AUTOINCREMENT keeps later guesses distinct even if another worker
        // already cleared all earlier records during password verification.
        tx.execute(
            "DELETE FROM auth_attempts WHERE digest=?1 AND id<=?2",
            params![key, attempt],
        )
        .map_err(|_| "storage")?;
        if let Some(secret) = guest {
            self.guests.spend(&tx, secret)?;
        }
        let opened = open(&tx, id)?;
        tx.commit().map_err(|_| "storage")?;
        Ok(opened)
    }
}

impl Identity {
    fn browser(&self, secret: &str) -> Reply {
        self.visit(secret).map(|(_, values)| values)
    }

    /// Gives the number that the session's values hang on, if it has any, with
    /// the proof and the account.
    fn visit(&self, secret: &str) -> Result<(Option<i64>, Vec<String>), &'static str> {
        if !is_token(secret) {
            return Err("credentials");
        }
        if let Some(kept) = self.db.kept() {
            let mut values = vec![csrf(secret)];
            match kept.visit(&self.db, secret)? {
                Some(session) => {
                    if let Some(account) = session.account {
                        values.extend(accounts::find(&self.db, account.user)?);
                    }
                }
                None => self.guests.require(&self.db, secret)?,
            }
            return Ok((None, values));
        }
        let key = digest(secret);
        type Row = (bool, bool, Option<i64>, Vec<String>);
        let row: Option<Row> = self
            .db
            .query_row(
                concat!(
                    "SELECT ",
                    live!(),
                    ",coalesce(seen_at<unixepoch('subsec')-?2,FALSE),b.user_id IS NOT NULL,b.sid,",
                    accounts::columns!(),
                    " FROM browsers b LEFT JOIN users u ON u.id=b.user_id WHERE b.digest=?1"
                ),
                params![key, SEEN_SECONDS],
                |row| {
                    let mut values = vec![csrf(secret)];
                    if row.get(2)? {
                        values.extend(accounts::record(row, 4)?);
                    }
                    Ok((row.get(0)?, row.get(1)?, row.get(3)?, values))
                },
            )
            .optional()
            .map_err(|_| "storage")?;
        let Some((live, stale, session, values)) = row else {
            // Most guests have no row.
            self.guests.require(&self.db, secret)?;
            return Ok((None, vec![csrf(secret)]));
        };
        if !live {
            self.db
                .execute(
                    concat!(
                        "DELETE FROM browsers WHERE digest=?1 AND NOT (",
                        live!(),
                        ")"
                    ),
                    [key],
                )
                .map_err(|_| "storage")?;
            return Err("credentials");
        }
        if stale {
            // A visit that cannot be written ends the session early, never late.
            let _ = self.db.execute(
                concat!(
                    "UPDATE browsers SET seen_at=unixepoch('subsec') WHERE digest=?1 AND ",
                    live!()
                ),
                [key],
            );
        }
        Ok((session, values))
    }

    fn rotate(&mut self, secret: &str) -> Reply {
        // Rotate atomically without extending the absolute session lifetime.
        let next = token()?;
        if let Some(kept) = self.db.kept() {
            accounts::signed_in(&self.db, secret)?;
            let left = kept.rotate(secret, &next, false)?.ok_or("credentials")?;
            return Ok(vec![next, left.to_string()]);
        }
        let remaining: i64 = self
            .db
            .query_row(
                concat!(
                    "UPDATE browsers SET digest=?1 WHERE digest=?2 AND user_id IS NOT NULL AND ",
                    live!(),
                    " RETURNING greatest(1,CAST(expires_at-unixepoch('subsec') AS INTEGER))"
                ),
                params![digest(&next), digest(secret)],
                |row| row.get(0),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("credentials")?;
        Ok(vec![next, remaining.to_string()])
    }

    fn end_browser(&mut self, secret: &str) -> Reply {
        if let Some(kept) = self.db.kept() {
            accounts::signed_in(&self.db, secret)?;
            kept.drop_browser(secret)?;
            return Ok(vec![]);
        }
        let changed = self
            .db
            .execute(
                concat!(
                    "DELETE FROM browsers WHERE digest=?1 AND user_id IS NOT NULL AND ",
                    live!()
                ),
                [digest(secret)],
            )
            .map_err(|_| "storage")?;
        if changed == 0 {
            return Err("credentials");
        }
        Ok(vec![])
    }

    fn change_password(&mut self, secret: &str, current: &str, password: &str) -> Reply {
        if current.is_empty() || current.len() > 1024 {
            return Err("credentials");
        }
        let user = accounts::signed_in(&self.db, secret)?;
        let (hash, address): (String, String) = self
            .db
            .query_row(
                "SELECT password_hash,address FROM users WHERE id=?1",
                [user],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("credentials")?;
        validate_new_password(password, self.password_minimum)?;
        if !self.verify_counted(&address, current, &hash)?.1 {
            return Err("credentials");
        }
        let next = hash_password(password)?;
        // Hashing takes a while: a session that was signed out meanwhile is
        // seen only by asking Redis again, before the lock.
        self.fresh(Some(secret));
        let tx = self.db.write().map_err(|_| "storage")?;
        // Check again after password hashing in case another worker revoked
        // this session, changed the password or rotated its key.
        if accounts::signed_in(&tx, secret)? != user {
            return Err("credentials");
        }
        let revoked = replace_password(&tx, user, &next)?;
        tx.commit().map_err(|_| "storage")?;
        mailer::remove(self.outbox.as_deref(), &revoked);
        Ok(vec![])
    }

    fn reset_password(&mut self, secret: &str, code: &str, password: &str) -> Reply {
        if self.outbox.is_none() {
            return Err("denied");
        }
        if !is_token(code) {
            return Err("credentials");
        }
        let key = digest(code);
        // Reject guesses before Argon2. Recheck expiry and ownership under
        // the same write lock as consumption and session invalidation.
        self.guests.require(&self.db, secret)?;
        reset_user(&self.db, &key, self.codes.reset)?;
        validate_new_password(password, self.password_minimum)?;
        let next = hash_password(password)?;
        let tx = self.db.write().map_err(|_| "storage")?;
        self.guests.spend(&tx, secret)?;
        accounts::drop_browser(&tx, secret)?;
        let user = reset_user(&tx, &key, self.codes.reset)?;
        if passkeys::closed(&tx, user)? {
            return Err("credentials");
        }
        passkeys::drop_unproven(&tx, user)?;
        let revoked = replace_password(&tx, user, &next)?;
        // The code went to the stored address and nowhere else.
        accounts::mark_verified(&tx, user)?;
        tx.commit().map_err(|_| "storage")?;
        mailer::remove(self.outbox.as_deref(), &revoked);
        Ok(vec![])
    }

    fn end_everywhere(&mut self, secret: &str, tokens: bool) -> Reply {
        let tx = self.db.write().map_err(|_| "storage")?;
        let user = accounts::signed_in(&tx, secret)?;
        let revoked = revoke(&tx, user, tokens)?;
        tx.commit().map_err(|_| "storage")?;
        mailer::remove(self.outbox.as_deref(), &revoked);
        Ok(vec![])
    }

    fn request_recovery(&mut self, secret: &str, email: &str) -> Reply {
        let email = address(email)?;
        self.sweep()?;
        let start = Instant::now();
        let result = codes::unseen(self.mail_reset(Some(secret), &email));
        // Avoid a fast miss for unknown and throttled addresses. Do not hold
        // a DB lock while padding. The caller must also rate-limit requests.
        pad(start, QUEUED);
        result
    }

    // Without a guest the owner just signed in with a password that is too short.
    fn mail_reset(&mut self, guest: Option<&str>, email: &str) -> Reply {
        if let Some(secret) = guest
            && let Some(owner) = self.passkey_owner(email)?
        {
            return self.mail_hint(secret, &owner);
        }
        let dir = self.outbox.as_deref().ok_or("denied")?;
        let code = token()?;
        let key = digest(&code);
        let tx = self.db.write().map_err(|_| "storage")?;
        if let Some(secret) = guest {
            self.guests.require(&tx, secret)?;
        }
        let candidate: Option<(i64, String, i64, Option<String>)> = tx
            .query_row(
                "SELECT u.id,u.address,unixepoch()+?2,r.digest FROM users u
             LEFT JOIN password_resets r ON r.user_id=u.id
             WHERE u.address=?1 AND (r.user_id IS NULL OR r.expires_at<=unixepoch()+?2-?3
                                     OR r.expires_at>unixepoch()+?2)",
                params![email, self.codes.reset, RECOVERY_COOLDOWN],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
            )
            .optional()
            .map_err(|_| "storage")?;
        let Some((user, recipient, expires, previous)) = candidate else {
            return Ok(vec![]);
        };
        tx.execute(
            "INSERT INTO password_resets(user_id,digest,expires_at) VALUES(?1,?2,?3)
             ON CONFLICT(user_id) DO UPDATE SET digest=excluded.digest,expires_at=excluded.expires_at",
            params![user,key,expires]
        ).map_err(|_| "storage")?;
        // Deliver only to the stored address. No address, code, path or
        // delivery status ever comes back across the service protocol.
        let message = mailer::compose(
            self.mail.as_ref(),
            Purpose::Reset,
            &recipient,
            &code,
            expires - self.codes.reset,
            self.codes.reset,
        );
        if mailer::publish(dir, Purpose::Reset, &key, &message).is_err() {
            // Roll back the new digest while keeping a previous valid code.
            // The public response must not reveal that this account exists.
            return Ok(vec![]);
        }
        if tx.commit().is_err() {
            mailer::remove(Some(dir), &[(Purpose::Reset, key)]);
            return Err("storage");
        }
        let previous: Vec<_> = previous
            .map(|key| (Purpose::Reset, key))
            .into_iter()
            .collect();
        mailer::remove(Some(dir), &previous);
        mailer::wake(self.mail.as_ref());
        Ok(vec![])
    }
}

// Both hide how long a write took. A public endpoint still needs its own limit.
const QUEUED: Duration = Duration::from_millis(50);
const REFUSED: Duration = Duration::from_millis(100);
/// The most kinds of old hashes that are measured.
const OLD_KINDS: usize = 64;
/// The number of workers that serve, as the host tells each provider it starts.
const SERVE_WORKERS: &str = "KSCRIPT_SERVE_WORKERS";
/// A worker that stopped in its turn loses it after this.
const TURN_SECONDS: i64 = 10;
/// What a turn is stored under. No attempt has this digest.
const TURN: &str = "turn";
/// The bytes of a password that bcrypt reads.
const BCRYPT_READS: usize = 72;

/// The processor cores that this process may use. On Linux an affinity mask and
/// a CPU quota, such as of a container, count. One if the system does not say.
fn cores() -> usize {
    std::thread::available_parallelism().map_or(1, std::num::NonZeroUsize::get)
}

/// A worker runs one password check at a time, so one check fewer than the
/// workers that serve leaves one for other requests. No more run than there are
/// cores, as checks that share a core can take longer than a request has. It is one
/// check with one or two workers, and without a count from 1 to 32, such as
/// from a host that sets none: a larger guess could let sign-ins hold every
/// worker.
fn turns(workers: Option<&str>, cores: usize) -> i64 {
    workers
        .filter(|text| text.bytes().all(|byte| byte.is_ascii_digit()))
        .and_then(|text| text.parse::<i64>().ok())
        .filter(|workers| (1..=32).contains(workers))
        .map_or(1, |workers| (workers - 1).min(cores as i64).max(1))
}

fn pad(start: Instant, floor: Duration) {
    std::thread::sleep(floor.saturating_sub(start.elapsed()));
}

/// Whether the caller reads the full account record.
fn full(version: &[String]) -> Result<bool, &'static str> {
    match version {
        [] => Ok(false),
        [version] if version == "v2" => Ok(true),
        _ => Err("operation"),
    }
}

/// An older library reads only the ID, address and subject.
fn short(mut values: Vec<String>, before: usize, full: bool) -> Vec<String> {
    if !full {
        values.truncate(before + 3);
    }
    values
}

/// Whether signing out everywhere ends the named tokens too.
fn with_tokens(fields: &[String]) -> Result<bool, &'static str> {
    match fields {
        [] => Ok(false),
        [tokens] if tokens == "tokens" => Ok(true),
        _ => Err("operation"),
    }
}

/// The fixed end of a session and its quiet limit, both in seconds, and
/// whether the answer carries the account.
struct Life {
    ttl: i64,
    idle: Option<i64>,
    full: bool,
}

impl Life {
    fn read(fields: &[String], limit: Sessions) -> Result<Self, &'static str> {
        let (ttl, idle, version) = match fields {
            [ttl] => (ttl, "", &[][..]),
            [ttl, idle, version @ ..] => (ttl, idle.as_str(), version),
            [] => return Err("operation"),
        };
        let asked = bound(ttl, 1, MAX_SESSION)?;
        let idle = match idle {
            "" => None,
            idle => Some(bound(idle, MIN_IDLE, asked)?),
        };
        let ttl = limit.lasts(asked);
        let idle = limit.quiet(idle, ttl);
        let full = full(version)?;
        Ok(Self { ttl, idle, full })
    }
}

/// Some rows whose time is over. Their values go with them.
fn sweep_browsers(db: &Db) -> Result<(), &'static str> {
    db.execute(
        "DELETE FROM browsers WHERE rowid IN
         (SELECT rowid FROM browsers WHERE expires_at<=unixepoch('subsec') LIMIT 128)",
        [],
    )
    .map(|_| ())
    .map_err(|_| "storage")
}

fn reset_user(db: &Db, key: &str, seconds: i64) -> Result<i64, &'static str> {
    // One that ends later than a new one would comes from a clock that was ahead.
    db.query_row(
        "SELECT user_id FROM password_resets WHERE digest=?1 AND expires_at>unixepoch()
         AND expires_at<=unixepoch()+?2",
        params![key, seconds],
        |row| row.get(0),
    )
    .optional()
    .map_err(|_| "storage")?
    .ok_or("credentials")
}

fn replace_password(
    tx: &Db,
    user: i64,
    hash: &str,
) -> Result<Vec<(Purpose, String)>, &'static str> {
    let address: String = tx
        .query_row(
            concat!(
                "UPDATE users SET password_hash=?1,updated_at=",
                accounts::now!(),
                " WHERE id=?2 RETURNING address"
            ),
            params![hash, user],
            |row| row.get(0),
        )
        .map_err(|_| "storage")?;
    tx.execute(
        "DELETE FROM auth_attempts WHERE digest=?1",
        [attempt_key("verify", &address)],
    )
    .map_err(|_| "storage")?;
    revoke(tx, user, true)
}

/// Ends every session of an account and its unused codes, and with `tokens`
/// its named tokens. Gives the messages to take out of the outbox once this is
/// committed.
fn revoke(db: &Db, user: i64, tokens: bool) -> Result<Vec<(Purpose, String)>, &'static str> {
    if tokens {
        db.execute("DELETE FROM tokens WHERE user_id=?1", [user])
            .map_err(|_| "storage")?;
    }
    db.execute("DELETE FROM sessions WHERE user_id=?1", [user])
        .map_err(|_| "storage")?;
    db.execute("DELETE FROM browsers WHERE user_id=?1", [user])
        .map_err(|_| "storage")?;
    // What ends every session that is not a row of the store: see `kept`.
    db.execute(
        "UPDATE users SET session_mark=?2 WHERE id=?1",
        params![user, token()?],
    )
    .map_err(|_| "storage")?;
    if db.kept().is_some() {
        let subject: String = db
            .query_row("SELECT subject FROM users WHERE id=?1", [user], |row| {
                row.get(0)
            })
            .map_err(|_| "storage")?;
        // Only to free what they hold, so a server that is away ends nothing
        // later than now.
        db.later(move |kept| {
            let _ = kept.forget_user(&subject);
            Ok(())
        })?;
    }
    codes::drop_all(db, user)
}

fn private_directory(dir: &Path) -> Result<(), &'static str> {
    let info = dir.symlink_metadata().map_err(|_| "configuration")?;
    if !dir.is_absolute() || !info.is_dir() {
        return Err("configuration");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if info.mode() & 0o777 != 0o700 {
            return Err("permissions");
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if info.file_attributes() & 0x400 != 0 {
            return Err("permissions");
        }
    }
    Ok(())
}

#[cfg(test)]
pub(crate) mod testing;

#[cfg(test)]
#[path = "../../tests/identity_service.rs"]
mod tests;

#[cfg(test)]
#[path = "../../tests/browser_auth_service.rs"]
mod browser_tests;

#[cfg(test)]
#[path = "../../tests/accounts_service.rs"]
mod accounts_tests;
