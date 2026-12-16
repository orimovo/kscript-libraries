//! The service owns password verification, the clock and token generation.
//! No identity query, path or credential is taken from application SQL.
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier, password_hash::SaltString};
use rusqlite::{Connection, OpenFlags, OptionalExtension, TransactionBehavior, params};
use sha2::{Digest, Sha256};
use std::{path::Path, time::Duration};

type Reply = Result<Vec<String>, &'static str>;

pub struct Identity(Connection);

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

pub fn crypto(fields: &[String]) -> Reply {
    let value = match fields {
        [op, password] if op == "crypto.hashPassword" => hash_password(password)?,
        [op, password, encoded] if op == "crypto.verifyPassword" => {
            u8::from(verify_password(password, encoded)).to_string()
        }
        [op] if op == "crypto.randomToken" => token()?,
        [op, text] if op == "crypto.sha256" => digest(text),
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

impl Identity {
    pub fn open(path: &str) -> Result<Self, &'static str> {
        database(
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
        )
        .map(Self)
    }

    pub fn call(&mut self, fields: &[String]) -> Reply {
        match fields {
            [op, email, password] if op == "auth.register" => self.register(email, password),
            [op, email, password, ttl] if op == "auth.login" => {
                self.login(email, password, bound(ttl, 1, 2_592_000)?)
            }
            [op, token] if op == "auth.user" => self.user(token),
            [op, token] if op == "auth.logout" => {
                let changed = self
                    .0
                    .execute(
                        "DELETE FROM sessions WHERE digest=?1 AND expires_at>unixepoch('subsec')",
                        [digest(token)],
                    )
                    .map_err(|_| "storage")?;
                Ok(vec![changed.to_string()])
            }
            _ => Err("operation"),
        }
    }

    fn register(&mut self, email: &str, password: &str) -> Reply {
        let address = address(email)?;
        if password.len() > 1024 || password.chars().count() < 15 {
            return Err("input");
        }
        let hash = hash_password(password)?;
        // An identity store may be replaced independently of application data.
        // Never recycle the public owner key, even when rowids start over.
        let subject = token()?;
        let tx = self.0.transaction().map_err(|_| "storage")?;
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

    fn login(&mut self, email: &str, password: &str, ttl: i64) -> Reply {
        if password.is_empty() || password.len() > 1024 {
            return Err("credentials");
        }
        let user: Option<(i64, String)> = self
            .0
            .query_row(
                "SELECT id,password_hash FROM users WHERE address=?1",
                [address(email).map_err(|_| "credentials")?],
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
        let tx = self.0.transaction().map_err(|_| "storage")?;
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
        let mut statement = self.0.prepare_cached(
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

#[cfg(test)]
#[path = "../../tests/identity_service.rs"]
mod tests;
