//! Visitors without an account. The secret of their form session proves itself,
//! so a crowd that only looks leaves nothing in the identity file.
//!
//! 16 random bytes, the end in seconds (4 bytes), and 12 bytes of an HMAC over
//! both. A forged one would give no more than any visitor gets.
use super::db::{Db, params};
use super::{MAX_SESSION, digest, is_token, keyed_mac, token};
use hmac::Mac;
use rusqlite::Connection;
use std::time::{SystemTime, UNIX_EPOCH};

const SECONDS: i64 = 900;
const MINIMUM: i64 = 60;
/// Guests that keep values. A full table refuses the next one. It never takes
/// the values of another guest.
const MAX_HOLDERS: i64 = 65_536;
const SIGNED: usize = 20;

/// Once for each identity file, so all its workers agree.
pub(super) fn migrate(db: &Connection, key: &str) -> rusqlite::Result<()> {
    db.execute(
        "INSERT INTO settings(name,value) VALUES('guest_key',?1) ON CONFLICT(name) DO NOTHING",
        [key],
    )
    .map(|_| ())
}

#[derive(Clone)]
pub(super) struct Guests {
    key: String,
}

impl Guests {
    pub fn open(db: &Db) -> Result<Self, &'static str> {
        let key: String = db
            .query_row(
                "SELECT value FROM settings WHERE name='guest_key'",
                [],
                |r| r.get(0),
            )
            .map_err(|_| "storage")?;
        if !is_token(&key) {
            return Err("storage");
        }
        Ok(Self { key })
    }

    fn mac(&self, signed: &[u8]) -> Result<impl Mac, &'static str> {
        keyed_mac(
            self.key.as_bytes(),
            &[b"kscript.auth.guest.v1\0".as_slice(), signed].concat(),
        )
    }

    /// A new secret, and how long it lives.
    pub fn begin(&self, seconds: &[String]) -> Result<(String, i64), &'static str> {
        let seconds = match seconds {
            [] => SECONDS,
            [seconds] => super::bound(seconds, MINIMUM, MAX_SESSION)?,
            _ => return Err("operation"),
        };
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|_| "clock")?
            .as_secs();
        let end = i64::try_from(now).map_err(|_| "clock")? + seconds;
        Ok((self.issue(end)?, seconds))
    }

    pub fn issue(&self, end: i64) -> Result<String, &'static str> {
        use std::fmt::Write;
        let mut value = token()?[..32].to_owned();
        write!(value, "{:08x}", u32::try_from(end).map_err(|_| "clock")?)
            .expect("writing to a String cannot fail");
        let tag = self.mac(&bytes(&value))?.finalize().into_bytes();
        for byte in &tag[..32 - SIGNED] {
            write!(value, "{byte:02x}").expect("writing to a String cannot fail");
        }
        Ok(value)
    }

    /// The end of a secret that this provider made for a guest.
    fn end(&self, secret: &str) -> Option<i64> {
        if !is_token(secret) {
            return None;
        }
        let value = bytes(secret);
        let (signed, tag) = value.split_at(SIGNED);
        self.mac(signed).ok()?.verify_truncated_left(tag).ok()?;
        Some(u32::from_be_bytes(signed[16..].try_into().ok()?).into())
    }

    /// A guest from before 0.1.0-rc.18 has a row instead, until it ends.
    pub fn live(&self, db: &Db, secret: &str) -> Result<bool, &'static str> {
        db.query_row(
            "SELECT CASE WHEN CAST(?2 AS BIGINT) IS NULL
                THEN EXISTS(SELECT 1 FROM browsers WHERE digest=?1 AND user_id IS NULL
                            AND expires_at>unixepoch('subsec'))
                ELSE ?2>unixepoch('subsec')
                     AND NOT EXISTS(SELECT 1 FROM spent_guests WHERE digest=?1) END",
            params![digest(secret), self.end(secret)],
            |row| row.get(0),
        )
        .map_err(|_| "storage")
    }

    pub fn require(&self, db: &Db, secret: &str) -> Result<(), &'static str> {
        if self.live(db, secret)? {
            Ok(())
        } else {
            Err("credentials")
        }
    }

    /// Nobody can use the secret after this. A row with values stays for the
    /// session that takes it over.
    pub fn spend(&self, db: &Db, secret: &str) -> Result<(), &'static str> {
        self.require(db, secret)?;
        if let Some(end) = self.end(secret) {
            db.execute(
                "DELETE FROM spent_guests WHERE rowid IN
                 (SELECT rowid FROM spent_guests WHERE expires_at<=unixepoch() LIMIT 128)",
                [],
            )
            .and_then(|_| {
                db.execute(
                    "INSERT INTO spent_guests(digest,expires_at) VALUES(?1,?2)",
                    params![digest(secret), end],
                )
            })
            .map_err(|_| "storage")?;
        }
        Ok(())
    }

    /// Gives a guest the row that its values hang on.
    pub fn hold(&self, db: &Db, secret: &str) -> Result<(), &'static str> {
        self.require(db, secret)?;
        if let Some(kept) = db.kept() {
            let end = self.end(secret).ok_or("credentials")?;
            return kept.hold(secret, end, MAX_HOLDERS);
        }
        super::sweep_browsers(db)?;
        let held = db
            .execute(
                "INSERT INTO browsers(digest,expires_at)
                 SELECT ?1,CAST(?2 AS BIGINT) WHERE (SELECT count(*) FROM browsers WHERE user_id IS NULL)<?3",
                params![digest(secret), self.end(secret), MAX_HOLDERS],
            )
            .map_err(|_| "storage")?;
        if held == 0 { Err("full") } else { Ok(()) }
    }
}

/// `text` is hex of an even length.
fn bytes(text: &str) -> Vec<u8> {
    text.as_bytes()
        .chunks(2)
        .map(|pair| {
            pair.iter().fold(0, |n, b| {
                n * 16 + (*b as char).to_digit(16).unwrap_or(0) as u8
            })
        })
        .collect()
}

/// The lasting id of a browser: a digest of a secret in its own cookie. The
/// application may keep the id with rows, because nobody can go back from it.
pub(super) fn lasting(held: &[String]) -> super::Reply {
    let id = |secret: &str| digest(&format!("kscript.auth.guest-id.v1\0{secret}"));
    match held {
        [] => {
            let secret = token()?;
            Ok(vec![id(&secret), secret])
        }
        [secret] if is_token(secret) => Ok(vec![id(secret)]),
        [_] => Err("input"),
        _ => Err("operation"),
    }
}
