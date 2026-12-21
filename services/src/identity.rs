//! The service owns password verification, the clock and token generation.
//! No identity query, path or credential is taken from application SQL.
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier, password_hash::SaltString};
use hmac::{Hmac, KeyInit, Mac};
use rusqlite::{Connection, OpenFlags, OptionalExtension, TransactionBehavior, params};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    time::{Duration, Instant},
};

type Reply = Result<Vec<String>, &'static str>;

pub struct Identity {
    db: Connection,
    throttle: AuthThrottle,
    outbox: Option<PathBuf>,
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

const MAX_PENDING_ATTEMPTS: i64 = 16_384;
const GUEST_SECONDS: i64 = 900;
const RECOVERY_SECONDS: i64 = 900;
const RECOVERY_COOLDOWN: i64 = 60;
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
fn csrf(secret: &str) -> String {
    digest(&format!("kscript.auth.csrf.v1\0{secret}"))
}

fn proof(secret: &str, submitted: &str) -> Result<(), &'static str> {
    if is_token(secret) && is_token(submitted) && digest(&csrf(secret)) == digest(submitted) {
        Ok(())
    } else {
        Err("credentials")
    }
}

fn validate_new_password(password: &str) -> Result<(), &'static str> {
    if password.len() > 1024 || password.chars().count() < 15 {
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
    db.busy_timeout(Duration::from_secs(3))
        .map_err(|_| "storage")?;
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

pub(super) fn bound(text: &str, min: i64, max: i64) -> Result<i64, &'static str> {
    let value = text.parse::<i64>().map_err(|_| "input")?;
    if !(min..=max).contains(&value) || value.to_string() != text {
        return Err("input");
    }
    Ok(value)
}

pub(super) fn token() -> Result<String, &'static str> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|_| "random")?;
    let mut output = String::with_capacity(64);
    for byte in bytes {
        use std::fmt::Write;
        write!(output, "{byte:02x}").expect("writing to a String cannot fail");
    }
    Ok(output)
}

pub(super) fn digest(value: &str) -> String {
    format!("{:x}", Sha256::digest(value.as_bytes()))
}

fn hash_password(password: &str) -> Result<String, &'static str> {
    if password.is_empty() || password.len() > 1024 {
        return Err("input");
    }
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
    let Ok(hash) = PasswordHash::new(encoded) else {
        return false;
    };
    hash.algorithm.as_str() == "argon2id"
        && hash.version == Some(19)
        && hash.params.as_str() == "m=19456,t=2,p=1"
        && hash.salt.is_some_and(|salt| salt.as_str().len() == 22)
        && hash.hash.is_some_and(|output| output.len() == 32)
        && Argon2::default()
            .verify_password(password.as_bytes(), &hash)
            .is_ok()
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
    [0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00],
    [0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00],
    [0x26, 0xe8, 0x95, 0x8f, 0xc2, 0xb2, 0x27, 0xb0, 0x45, 0xc3, 0xf4, 0x89, 0xf2, 0xef, 0x98, 0xf0, 0xd5, 0xdf, 0xac, 0x05, 0xd3, 0xc6, 0x33, 0x39, 0xb1, 0x38, 0x02, 0x88, 0x6d, 0x53, 0xfc, 0x05],
    [0xc7, 0x17, 0x6a, 0x70, 0x3d, 0x4d, 0xd8, 0x4f, 0xba, 0x3c, 0x0b, 0x76, 0x0d, 0x10, 0x67, 0x0f, 0x2a, 0x20, 0x53, 0xfa, 0x2c, 0x39, 0xcc, 0xc6, 0x4e, 0xc7, 0xfd, 0x77, 0x92, 0xac, 0x03, 0x7a],
    [0xec, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f],
    [0xed, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f],
    [0xee, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x7f],
    [0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80],
    [0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80],
    [0x26, 0xe8, 0x95, 0x8f, 0xc2, 0xb2, 0x27, 0xb0, 0x45, 0xc3, 0xf4, 0x89, 0xf2, 0xef, 0x98, 0xf0, 0xd5, 0xdf, 0xac, 0x05, 0xd3, 0xc6, 0x33, 0x39, 0xb1, 0x38, 0x02, 0x88, 0x6d, 0x53, 0xfc, 0x85],
    [0xc7, 0x17, 0x6a, 0x70, 0x3d, 0x4d, 0xd8, 0x4f, 0xba, 0x3c, 0x0b, 0x76, 0x0d, 0x10, 0x67, 0x0f, 0x2a, 0x20, 0x53, 0xfa, 0x2c, 0x39, 0xcc, 0xc6, 0x4e, 0xc7, 0xfd, 0x77, 0x92, 0xac, 0x03, 0xfa],
    [0xec, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff],
    [0xed, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff],
    [0xee, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff],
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
        [op] if op == "crypto.randomToken" => token()?,
        [op, text] if op == "crypto.sha256" => digest(text),
        [op, key, message] if op == "crypto.hmacSha256" => {
            sign(key.as_bytes(), message.as_bytes())?
        }
        [op, key, message, mac] if op == "crypto.verifyHmacSha256" => {
            u8::from(verify_mac(key.as_bytes(), message.as_bytes(), mac)?).to_string()
        }
        _ => return Err("operation"),
    };
    Ok(vec![value])
}

// Match KScript's ASCII email boundary, including when a direct service call
// bypasses the typed package. Keep the original local part for display.
fn address(text: &str) -> Result<String, &'static str> {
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
    pub fn open(path: &str, throttle: AuthThrottle) -> Result<Self, &'static str> {
        if !(1..=100).contains(&throttle.max_attempts)
            || !(1..=3600).contains(&throttle.window_seconds)
        {
            return Err("configuration");
        }
        let db = database(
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
        // Additive migration keeps existing accounts and bearer sessions.
        // A NULL user is a temporary, anonymous form session only.
        db.execute_batch(
            "
            CREATE INDEX IF NOT EXISTS session_user ON sessions(user_id);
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
        Ok(Self {
            db,
            throttle,
            outbox: None,
        })
    }

    // Reserve before Argon2 so separate provider processes cannot race past
    // the limit. A failed or interrupted attempt ages out on its own. Never
    // evict an active record to make space for another submitted address.
    fn reserve_attempt(
        &mut self,
        key: &str,
        guest: Option<&str>,
    ) -> Result<Option<i64>, &'static str> {
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        if let Some(secret) = guest {
            require_guest(&tx, secret)?;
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
                  WHERE digest=?1 AND expires_at>unixepoch('subsec')) < ?4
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
    pub(super) fn connection(&self) -> &Connection {
        &self.db
    }

    pub(super) fn connection_mut(&mut self) -> &mut Connection {
        &mut self.db
    }

    pub fn with_recovery_outbox(mut self, path: Option<&str>) -> Result<Self, &'static str> {
        if let Some(path) = path {
            let dir = Path::new(path);
            self.outbox = Some(dir.to_owned());
            self.cleanup_resets()?;
        }
        Ok(self)
    }

    pub fn call(&mut self, fields: &[String]) -> Reply {
        match fields {
            [op, email, password] if op == "auth.register" => self.register(email, password, None),
            [op, email, password, ttl] if op == "auth.login" => {
                self.login(email, password, bound(ttl, 1, 2_592_000)?, None)
            }
            [op, token] if op == "auth.user" => self.user(token),
            [op, token] if op == "auth.logout" => {
                let changed = self
                    .db
                    .execute(
                        "DELETE FROM sessions WHERE digest=?1 AND expires_at>unixepoch('subsec')",
                        [digest(token)],
                    )
                    .map_err(|_| "storage")?;
                Ok(vec![changed.to_string()])
            }
            [op] if op == "auth.beginBrowser" => self.begin_browser(),
            [op, secret] if op == "auth.browser" => self.browser(secret),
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
                ) =>
            {
                proof(secret, submitted)?;
                match (op.as_str(), args) {
                    ("auth.browserPost", []) => self.browser(secret),
                    ("auth.browserRegister", [email, password]) => {
                        match self.register(email, password, Some(secret)) {
                            Ok(_) | Err("duplicate") => Ok(vec![]),
                            other => other,
                        }
                    }
                    ("auth.browserLogin", [email, password, ttl]) => {
                        self.login(email, password, bound(ttl, 1, 2_592_000)?, Some(secret))
                    }
                    ("auth.browserRotate", []) => self.rotate(secret),
                    ("auth.browserLogout", []) => self.end_browser(secret),
                    ("auth.changePassword", [current, password]) => {
                        self.change_password(secret, current, password)
                    }
                    ("auth.requestRecovery", [email]) => self.request_recovery(secret, email),
                    ("auth.resetPassword", [code, password]) => {
                        self.reset_password(secret, code, password)
                    }
                    _ => Err("operation"),
                }
            }
            _ => Err("operation"),
        }
    }

    fn register(&mut self, email: &str, password: &str, guest: Option<&str>) -> Reply {
        let address = address(email)?;
        validate_new_password(password)?;
        self.reserve_attempt(&attempt_key("register", &address), guest)?
            .ok_or("duplicate")?;
        let hash = hash_password(password)?;
        // An identity store may be replaced independently of application data.
        // Never recycle the public owner key, even when rowids start over.
        let subject = token()?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        if let Some(secret) = guest {
            require_guest(&tx, secret)?;
        }
        let id: i64 = tx
            .query_row(
                "INSERT INTO users(address,password_hash,subject) VALUES(?1,?2,?3)
             ON CONFLICT(address) DO NOTHING RETURNING id",
                params![address, hash, subject],
                |row| row.get(0),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("duplicate")?;
        tx.commit().map_err(|_| "storage")?;
        Ok(vec![id.to_string(), address, subject])
    }

    fn login(&mut self, email: &str, password: &str, ttl: i64, guest: Option<&str>) -> Reply {
        if password.is_empty() || password.len() > 1024 {
            return Err("credentials");
        }
        let address = address(email).map_err(|_| "credentials")?;
        let key = attempt_key("verify", &address);
        let attempt = self.reserve_attempt(&key, guest)?.ok_or("credentials")?;
        let user: Option<(i64, String)> = self
            .db
            .query_row(
                "SELECT id,password_hash FROM users WHERE address=?1",
                [address],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .optional()
            .map_err(|_| "storage")?;
        let Some((id, hash)) = user else {
            // Avoid skipping the costly work just because no account matched.
            hash_password(password)?;
            return Err("credentials");
        };
        if !verify_password(password, &hash) {
            return Err("credentials");
        }

        let token = token()?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        // An overlapping password change must also fence off a login which
        // started before revocation. Never hold a write lock during Argon2.
        let current = tx
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM users WHERE id=?1 AND password_hash=?2)",
                params![id, hash],
                |row| row.get::<_, bool>(0),
            )
            .map_err(|_| "storage")?;
        if !current {
            return Err("credentials");
        }
        // AUTOINCREMENT keeps later guesses distinct even if another worker
        // already cleared all earlier records during password verification.
        tx.execute(
            "DELETE FROM auth_attempts WHERE digest=?1 AND id<=?2",
            params![key, attempt],
        )
        .map_err(|_| "storage")?;
        if let Some(secret) = guest {
            consume_guest(&tx, secret)?;
            tx.execute(
                "INSERT INTO browsers(digest,user_id,expires_at) VALUES(?1,?2,unixepoch('subsec')+?3)",
                params![digest(&token), id, ttl],
            ).map_err(|_| "storage")?;
            tx.commit().map_err(|_| "storage")?;
            return Ok(vec![token, ttl.to_string()]);
        }
        tx.execute(
            "DELETE FROM sessions WHERE rowid IN
             (SELECT rowid FROM sessions WHERE expires_at<=unixepoch('subsec') LIMIT 128)",
            [],
        )
        .map_err(|_| "storage")?;
        let expires: i64 = tx.query_row(
            "INSERT INTO sessions(digest,user_id,expires_at) VALUES(?1,?2,unixepoch('subsec')+?3)
             RETURNING CAST(round(expires_at*1000) AS INTEGER)",
            params![digest(&token), id, ttl], |row| row.get(0),
        ).map_err(|_| "storage")?;
        tx.commit().map_err(|_| "storage")?;
        Ok(vec![id.to_string(), token, expires.to_string()])
    }

    fn user(&self, token: &str) -> Reply {
        if token.len() != 64 {
            return Err("missing");
        }
        let mut statement = self.db.prepare_cached(
            "SELECT users.id,users.address,users.subject FROM sessions JOIN users ON users.id=sessions.user_id
             WHERE sessions.digest=?1 AND sessions.expires_at>unixepoch('subsec')",
        ).map_err(|_| "storage")?;
        statement
            .query_row([digest(token)], |row| {
                Ok(vec![
                    row.get::<_, i64>(0)?.to_string(),
                    row.get(1)?,
                    row.get(2)?,
                ])
            })
            .optional()
            .map_err(|_| "storage")?
            .ok_or("missing")
    }
}

impl Identity {
    fn begin_browser(&mut self) -> Reply {
        let secret = token()?;
        let tx = self.db.transaction().map_err(|_| "storage")?;
        tx.execute(
            "DELETE FROM browsers WHERE rowid IN
             (SELECT rowid FROM browsers WHERE expires_at<=unixepoch('subsec') LIMIT 128)",
            [],
        )
        .map_err(|_| "storage")?;
        tx.execute(
            "INSERT INTO browsers(digest,expires_at) VALUES(?1,unixepoch('subsec')+?2)",
            params![digest(&secret), GUEST_SECONDS],
        )
        .map_err(|_| "storage")?;
        tx.commit().map_err(|_| "storage")?;
        Ok(vec![
            secret.clone(),
            GUEST_SECONDS.to_string(),
            csrf(&secret),
        ])
    }

    fn browser(&self, secret: &str) -> Reply {
        if !is_token(secret) {
            return Err("credentials");
        }
        self.db
            .query_row(
                "SELECT b.user_id,u.address,u.subject FROM browsers b
             LEFT JOIN users u ON u.id=b.user_id
             WHERE b.digest=?1 AND b.expires_at>unixepoch('subsec')",
                [digest(secret)],
                |row| {
                    let mut values = vec![csrf(secret)];
                    if let Some(id) = row.get::<_, Option<i64>>(0)? {
                        values.extend([id.to_string(), row.get(1)?, row.get(2)?]);
                    }
                    Ok(values)
                },
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("credentials")
    }

    fn rotate(&mut self, secret: &str) -> Reply {
        // Rotate atomically without extending the absolute session lifetime.
        let next = token()?;
        let remaining: i64 = self
            .db
            .query_row(
                "UPDATE browsers SET digest=?1 WHERE digest=?2 AND user_id IS NOT NULL
             AND expires_at>unixepoch('subsec')
             RETURNING max(1,CAST(expires_at-unixepoch('subsec') AS INTEGER))",
                params![digest(&next), digest(secret)],
                |row| row.get(0),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("credentials")?;
        Ok(vec![next, remaining.to_string()])
    }

    fn end_browser(&mut self, secret: &str) -> Reply {
        let changed = self.db.execute(
            "DELETE FROM browsers WHERE digest=?1 AND user_id IS NOT NULL AND expires_at>unixepoch('subsec')",
            [digest(secret)]
        ).map_err(|_| "storage")?;
        if changed == 0 {
            return Err("credentials");
        }
        Ok(vec![])
    }

    fn change_password(&mut self, secret: &str, current: &str, password: &str) -> Reply {
        if current.is_empty() || current.len() > 1024 {
            return Err("credentials");
        }
        let (user, hash, address): (i64, String, String) = self
            .db
            .query_row(
                "SELECT u.id,u.password_hash,u.address FROM users u JOIN browsers b ON b.user_id=u.id
             WHERE b.digest=?1 AND b.expires_at>unixepoch('subsec')",
                [digest(secret)],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("credentials")?;
        validate_new_password(password)?;
        self.reserve_attempt(&attempt_key("verify", &address), None)?
            .ok_or("credentials")?;
        if !verify_password(current, &hash) {
            return Err("credentials");
        }
        let next = hash_password(password)?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        // Check again after password hashing in case another worker revoked
        // this session, changed the password or rotated its key.
        let active: bool = tx
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM browsers WHERE digest=?1 AND user_id=?2
             AND expires_at>unixepoch('subsec'))",
                params![digest(secret), user],
                |row| row.get(0),
            )
            .map_err(|_| "storage")?;
        if !active {
            return Err("credentials");
        }
        let revoked = replace_password(&tx, user, &next)?;
        tx.commit().map_err(|_| "storage")?;
        remove_message(self.outbox.as_deref(), revoked.as_deref());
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
        require_guest(&self.db, secret)?;
        reset_user(&self.db, &key)?;
        validate_new_password(password)?;
        let next = hash_password(password)?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        consume_guest(&tx, secret)?;
        let user = reset_user(&tx, &key)?;
        replace_password(&tx, user, &next)?;
        tx.commit().map_err(|_| "storage")?;
        remove_message(self.outbox.as_deref(), Some(&key));
        Ok(vec![])
    }

    fn cleanup_resets(&mut self) -> Result<(), &'static str> {
        let dir = self.outbox.as_deref().ok_or("denied")?;
        private_directory(dir)?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        {
            let mut statement = tx
                .prepare(
                    "DELETE FROM password_resets WHERE user_id IN
                 (SELECT user_id FROM password_resets WHERE expires_at<=unixepoch() LIMIT 128)
                 RETURNING digest",
                )
                .map_err(|_| "storage")?;
            let mut rows = statement.query([]).map_err(|_| "storage")?;
            while let Some(row) = rows.next().map_err(|_| "storage")? {
                let key: String = row.get(0).map_err(|_| "storage")?;
                remove_message(Some(dir), Some(&key));
            }
        }
        tx.commit().map_err(|_| "storage")
    }

    fn request_recovery(&mut self, secret: &str, email: &str) -> Reply {
        let email = address(email)?;
        self.cleanup_resets()?;
        let start = Instant::now();
        let result = self.queue_recovery(secret, &email);
        // Avoid a fast miss for unknown and throttled addresses. Do not hold
        // a DB lock while padding. The caller must also rate-limit requests.
        std::thread::sleep(Duration::from_millis(50).saturating_sub(start.elapsed()));
        result
    }

    fn queue_recovery(&mut self, secret: &str, email: &str) -> Reply {
        let dir = self.outbox.as_deref().ok_or("denied")?;
        let code = token()?;
        let key = digest(&code);
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        require_guest(&tx, secret)?;
        let candidate: Option<(i64, String, i64, Option<String>)> = tx
            .query_row(
                "SELECT u.id,u.address,unixepoch()+?2,r.digest FROM users u
             LEFT JOIN password_resets r ON r.user_id=u.id
             WHERE u.address=?1 AND (r.user_id IS NULL OR r.expires_at<=unixepoch()+?2-?3)",
                params![email, RECOVERY_SECONDS, RECOVERY_COOLDOWN],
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
        let message = serde_json::json!({
            "kind":"password-reset-v1", "address":recipient, "code":code, "expiresAt":expires*1000
        });
        if publish(dir, &key, &message.to_string()).is_err() {
            // Roll back the new digest while keeping a previous valid code.
            // The public response must not reveal that this account exists.
            return Ok(vec![]);
        }
        if tx.commit().is_err() {
            remove_message(Some(dir), Some(&key));
            return Err("storage");
        }
        remove_message(Some(dir), previous.as_deref());
        Ok(vec![])
    }
}

fn require_guest(db: &Connection, secret: &str) -> Result<(), &'static str> {
    let guest: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM browsers WHERE digest=?1 AND user_id IS NULL
         AND expires_at>unixepoch('subsec'))",
            [digest(secret)],
            |row| row.get(0),
        )
        .map_err(|_| "storage")?;
    if !guest {
        return Err("credentials");
    }
    Ok(())
}

fn consume_guest(db: &Connection, secret: &str) -> Result<(), &'static str> {
    let changed = db.execute(
        "DELETE FROM browsers WHERE digest=?1 AND user_id IS NULL AND expires_at>unixepoch('subsec')",
        [digest(secret)]
    ).map_err(|_| "storage")?;
    if changed == 0 {
        return Err("credentials");
    }
    Ok(())
}

fn reset_user(db: &Connection, key: &str) -> Result<i64, &'static str> {
    db.query_row(
        "SELECT user_id FROM password_resets WHERE digest=?1 AND expires_at>unixepoch()",
        [key],
        |row| row.get(0),
    )
    .optional()
    .map_err(|_| "storage")?
    .ok_or("credentials")
}

fn replace_password(
    tx: &rusqlite::Transaction<'_>,
    user: i64,
    hash: &str,
) -> Result<Option<String>, &'static str> {
    let address: String = tx
        .query_row(
            "UPDATE users SET password_hash=?1 WHERE id=?2 RETURNING address",
            params![hash, user],
            |row| row.get(0),
        )
        .map_err(|_| "storage")?;
    tx.execute(
        "DELETE FROM auth_attempts WHERE digest=?1",
        [attempt_key("verify", &address)],
    )
    .map_err(|_| "storage")?;
    tx.execute("DELETE FROM sessions WHERE user_id=?1", [user])
        .map_err(|_| "storage")?;
    tx.execute("DELETE FROM browsers WHERE user_id=?1", [user])
        .map_err(|_| "storage")?;
    tx.query_row(
        "DELETE FROM password_resets WHERE user_id=?1 RETURNING digest",
        [user],
        |row| row.get(0),
    )
    .optional()
    .map_err(|_| "storage")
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

fn publish(dir: &Path, key: &str, message: &str) -> std::io::Result<()> {
    // The operator owns a dedicated directory outside all application file
    // grants. Publish the complete, synced file without overwriting a name.
    let pending = dir.join(format!("ks-reset-{key}.pending"));
    let mut options = fs::OpenOptions::new();
    options.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options.open(&pending)?;
    let result = file
        .write_all(message.as_bytes())
        .and_then(|_| file.sync_all());
    drop(file);
    let result =
        result.and_then(|_| fs::hard_link(&pending, dir.join(format!("ks-reset-{key}.json"))));
    let _ = fs::remove_file(pending);
    result
}

fn remove_message(dir: Option<&Path>, key: Option<&str>) {
    if let (Some(dir), Some(key)) = (dir, key)
        && is_token(key)
        && private_directory(dir).is_ok()
    {
        let _ = fs::remove_file(dir.join(format!("ks-reset-{key}.json")));
    }
}

#[cfg(test)]
#[path = "../../tests/identity_service.rs"]
mod tests;

#[cfg(test)]
#[path = "../../tests/browser_auth_service.rs"]
mod browser_tests;
