//! Passkeys: a fingerprint, a face or a PIN on the person's own device in place
//! of a password. The provider makes each challenge, checks each answer and
//! keeps the public keys. A page only carries both back and forth.
use super::{
    Identity, Life, NO_PASSWORD, Purpose, Reply, accounts, address, attempt_key, bound, digest,
    is_token, keyed_mac, mailer, proof, sign, token,
};
use crate::client;
use base64::Engine;
use check::{Assertion, Known, New, Place, Registration, url};
use hmac::Mac;
use super::db::{self, Db, OptionalExtension, params};
use rusqlite::Connection;
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    io::Write,
    path::PathBuf,
    time::{SystemTime, UNIX_EPOCH},
};

mod cbor;
mod check;
mod recovery;

/// How long somebody has for the window of the browser.
const CHALLENGE_SECONDS: i64 = 300;
/// A spent challenge is remembered for longer than it lives, in case the clock
/// is set back a little.
const REMEMBERED: i64 = 3600;
const RANDOM: usize = 32;
const SIGNED: usize = RANDOM + 4;
const MAX_KEYS: i64 = 20;
const MAX_NAME: usize = 40;
const NAME: &str = "Passkey";

/// `passkeys` in the configuration.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    site: Option<String>,
    name: Option<String>,
    domain: Option<String>,
    recovery_hours: Option<i64>,
}

pub(super) struct Passkeys {
    place: Place,
    name: String,
    key: String,
    /// From the question for a lost passkey until its link works, in seconds.
    wait: i64,
}

/// What an answer is for. It is part of the challenge, so an answer for one
/// thing is worth nothing for another.
#[derive(Clone, Copy, PartialEq)]
enum Use {
    SignUp,
    SignIn,
    Add,
    Confirm,
    Recover,
}

impl Use {
    fn name(self) -> &'static str {
        match self {
            Self::SignUp => "signUp",
            Self::SignIn => "signIn",
            Self::Add => "add",
            Self::Confirm => "confirm",
            Self::Recover => "recover",
        }
    }

    fn parse(name: &str) -> Result<Self, &'static str> {
        [
            Self::SignUp,
            Self::SignIn,
            Self::Add,
            Self::Confirm,
            Self::Recover,
        ]
        .into_iter()
        .find(|each| each.name() == name)
        .ok_or("operation")
    }
}

pub(super) fn migrate(db: &Connection, key: &str) -> rusqlite::Result<()> {
    db.execute_batch(
        "
        CREATE TABLE IF NOT EXISTS passkeys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            credential TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            key BLOB NOT NULL,
            counter INTEGER NOT NULL,
            eligible INTEGER NOT NULL,
            backed_up INTEGER NOT NULL,
            name TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            last_used_at INTEGER
        ) STRICT;
        CREATE INDEX IF NOT EXISTS passkey_user ON passkeys(user_id);
        CREATE TABLE IF NOT EXISTS spent_challenges (
            digest TEXT PRIMARY KEY,
            expires_at INTEGER NOT NULL
        ) STRICT;
        CREATE INDEX IF NOT EXISTS challenge_expiry ON spent_challenges(expires_at);
        CREATE TABLE IF NOT EXISTS passkey_recoveries (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            digest TEXT NOT NULL UNIQUE,
            stop TEXT NOT NULL UNIQUE,
            bound TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            opens_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        ) STRICT;
        CREATE INDEX IF NOT EXISTS recovery_expiry ON passkey_recoveries(expires_at);
        ",
    )?;
    db.execute(
        "INSERT INTO settings(name,value) VALUES('passkey_key',?1) ON CONFLICT(name) DO NOTHING",
        [key],
    )
    .map(|_| ())
}

fn seconds() -> Result<i64, &'static str> {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| "clock")?;
    i64::try_from(now.as_secs()).map_err(|_| "clock")
}

/// The refusals that a caller may see as they are. Any other word names a check
/// that failed. It goes to the log, and the caller learns nothing by it.
fn unnamed<T>(result: Result<T, &'static str>) -> Result<T, &'static str> {
    result.map_err(|word| match word {
        "storage" | "random" | "crypto" | "clock" | "input" | "full" | "missing" | "denied"
        | "operation" | "credentials" | "busy" => word,
        word => {
            let _ = writeln!(std::io::stderr(), "Passkey refused: {word}");
            "credentials"
        }
    })
}

/// The number that an authenticator keeps for an account. It says nothing.
fn handle(subject: &str) -> [u8; 32] {
    Sha256::digest(format!("kscript.auth.passkey-user.v1\0{subject}")).into()
}

fn checked_name(name: &str) -> Result<&str, &'static str> {
    let name = if name.is_empty() { NAME } else { name };
    // A direction mark can make a name read as something else.
    let hidden = |c: char| {
        c.is_control()
            || matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
    };
    if name.trim().is_empty() || name.chars().count() > MAX_NAME || name.chars().any(hidden) {
        return Err("input");
    }
    Ok(name)
}

/// Whether a passkey is the only way into an account.
fn only(db: &Db, user: i64) -> Result<bool, &'static str> {
    db.query_row(
        "SELECT EXISTS(SELECT 1 FROM users u JOIN passkeys p ON p.user_id=u.id
                       WHERE u.id=?1 AND u.password_hash=?2)",
        params![user, NO_PASSWORD],
        |row| row.get(0),
    )
    .map_err(|_| "storage")
}

/// Whether mailed links leave an account closed: only a passkey opens it, and
/// its address is confirmed. Before that the passkey may be of somebody who
/// took the address, so a link gives the account to whoever reads the mail.
pub(super) fn closed(db: &Db, user: i64) -> Result<bool, &'static str> {
    db.query_row(
        "SELECT EXISTS(SELECT 1 FROM users u JOIN passkeys p ON p.user_id=u.id
                       WHERE u.id=?1 AND u.password_hash=?2 AND u.verified_at IS NOT NULL)",
        params![user, NO_PASSWORD],
        |row| row.get(0),
    )
    .map_err(|_| "storage")
}

/// Whoever proves an address for the first time ends what somebody else may
/// have set up under it.
pub(super) fn drop_unproven(db: &Db, user: i64) -> Result<(), &'static str> {
    db.execute(
        "DELETE FROM outside_links WHERE user_id=
         (SELECT id FROM users WHERE id=?1 AND verified_at IS NULL)",
        [user],
    )
    .map_err(|_| "storage")?;
    db.execute(
        "DELETE FROM passkeys WHERE user_id=
         (SELECT id FROM users WHERE id=?1 AND verified_at IS NULL)",
        [user],
    )
    .map(|_| ())
    .map_err(|_| "storage")
}

/// `limited` is false only where a person has no other way back.
fn insert(
    db: &Db,
    user: i64,
    new: &New,
    name: &str,
    limited: bool,
) -> Result<(), &'static str> {
    let held: i64 = db
        .query_row(
            "SELECT count(*) FROM passkeys WHERE user_id=?1",
            [user],
            |row| row.get(0),
        )
        .map_err(|_| "storage")?;
    if limited && held >= MAX_KEYS {
        return Err("full");
    }
    let made = db
        .execute(
            concat!(
                "INSERT INTO passkeys(credential,user_id,key,counter,eligible,backed_up,name,created_at)
                 VALUES(?1,?2,?3,?4,?5,?6,?7,",
                accounts::now!(),
                ") ON CONFLICT(credential) DO NOTHING"
            ),
            params![new.id, user, new.key, new.counter, new.eligible, new.backed_up, name],
        )
        .map_err(|_| "storage")?;
    if made == 0 { Err("registered") } else { Ok(()) }
}

fn subject(db: &Db, user: i64) -> Result<String, &'static str> {
    db.query_row("SELECT subject FROM users WHERE id=?1", [user], |row| {
        row.get(0)
    })
    .optional()
    .map_err(|_| "storage")?
    .ok_or("credentials")
}

/// Checks an answer against the store and writes down that it was used. Gives
/// the account. `owner` is the signed-in one, or nobody at a sign-in.
fn present(
    db: &Db,
    place: &Place,
    answer: &Assertion,
    owner: Option<i64>,
) -> Result<i64, &'static str> {
    let found: Option<(i64, i64, String, Known)> = db
        .query_row(
            "SELECT p.id,u.id,u.subject,p.key,p.counter,p.eligible
             FROM passkeys p JOIN users u ON u.id=p.user_id WHERE p.credential=?1",
            [&answer.id],
            |row| {
                let known = Known {
                    key: row.get(3)?,
                    counter: row.get(4)?,
                    eligible: row.get(5)?,
                };
                Ok((row.get(0)?, row.get(1)?, row.get(2)?, known))
            },
        )
        .optional()
        .map_err(|_| "storage")?;
    let (id, user, subject, known) = found.ok_or("unknown")?;
    if owner.is_some_and(|owner| owner != user) {
        return Err("owner");
    }
    match &answer.handle {
        Some(given) if given[..] != handle(&subject) => return Err("handle"),
        None if owner.is_none() => return Err("handle"),
        _ => {}
    }
    let seen = answer.check(place, &known)?;
    db.execute(
        concat!(
            "UPDATE passkeys SET counter=?2,backed_up=?3,last_used_at=",
            accounts::now!(),
            " WHERE id=?1"
        ),
        params![id, seen.counter, seen.backed_up],
    )
    .map_err(|_| "storage")?;
    Ok(user)
}

fn descriptors(db: &Db, user: i64) -> Result<Vec<Value>, &'static str> {
    let run = || -> db::Result<Vec<Value>> {
        db.query(
            "SELECT credential FROM passkeys WHERE user_id=?1 ORDER BY id",
            [user],
        )?
        .iter()
        .map(|row| Ok(json!({"type": "public-key", "id": row.get::<_, String>(0)?})))
        .collect()
    };
    run().map_err(|_| "storage")
}

/// A message to the owner about a change that nobody else should have made.
struct Notice {
    dir: PathBuf,
    file: (Purpose, String),
    text: String,
}

impl Notice {
    fn publish(&self) -> Result<(), &'static str> {
        let (purpose, key) = &self.file;
        // The newer one stands for both.
        mailer::remove(Some(&self.dir), std::slice::from_ref(&self.file));
        mailer::publish(&self.dir, *purpose, key, &self.text).map_err(|_| "storage")
    }
}

impl Passkeys {
    fn open(
        settings: Settings,
        mail: Option<&mailer::Mail>,
        key: String,
    ) -> Result<Self, &'static str> {
        const BAD: &str = "configuration";
        let mailed = mail.map(mailer::Mail::site);
        let site = settings.site.as_deref().or(mailed).ok_or(BAD)?;
        // A person who gets the link of one site cannot use a passkey of another.
        if mailed.is_some_and(|mailed| mailed != site) || !is_token(&key) {
            return Err(BAD);
        }
        // A developer has no certificate and mails nobody.
        let local = site.starts_with("http://localhost")
            && mailer::on_this_computer(site)
            && !mail.is_some_and(mailer::Mail::sends);
        let address = if local {
            None
        } else {
            Some(client::address(site).map_err(|_| BAD)?)
        };
        let public = address.as_ref().is_some_and(|address| {
            // The id of a passkey is a name with a dot, never a number.
            site.starts_with("https://")
                && address.origin().ascii_serialization() == site
                && address
                    .domain()
                    .is_some_and(|name| name.contains('.') && !name.ends_with('.'))
        });
        let host = match &address {
            None => "localhost",
            Some(address) => address.host_str().ok_or(BAD)?,
        };
        let domain = settings.domain.as_deref().unwrap_or(host);
        let parent = domain.contains('.') && host.ends_with(&format!(".{domain}"));
        let name = settings.name.as_deref().unwrap_or(host);
        let hours = settings.recovery_hours.unwrap_or(24);
        let least = if local { 0 } else { 1 };
        if !(local || public)
            || !(domain == host || parent)
            || !(1..=64).contains(&name.chars().count())
            || name.chars().any(char::is_control)
            || !(least..=168).contains(&hours)
        {
            return Err(BAD);
        }
        Ok(Self {
            place: Place {
                site: site.to_owned(),
                domain: domain.to_owned(),
            },
            name: name.to_owned(),
            key,
            wait: hours * 3600,
        })
    }

    /// Everything that an answer is bound to. Each part but the last has one
    /// alphabet and an end, so two different ones never give the same bytes.
    fn mac(
        &self,
        what: Use,
        secret: &str,
        account: &str,
        signed: &[u8],
    ) -> Result<impl Mac + use<>, &'static str> {
        let bound = format!(
            "kscript.auth.passkey.v1\0{}\0{}\0{account}\0",
            what.name(),
            digest(secret)
        );
        keyed_mac(self.key.as_bytes(), &[bound.as_bytes(), signed].concat())
    }

    /// 32 random bytes, the end in seconds, and an HMAC over both. It proves
    /// itself, so a visitor who only looks leaves nothing in the store.
    fn challenge(&self, what: Use, secret: &str, account: &str) -> Result<Vec<u8>, &'static str> {
        let mut challenge = vec![0; RANDOM];
        getrandom::fill(&mut challenge).map_err(|_| "random")?;
        let end = u32::try_from(seconds()? + CHALLENGE_SECONDS).map_err(|_| "clock")?;
        challenge.extend(end.to_be_bytes());
        let tag = self
            .mac(what, secret, account, &challenge)?
            .finalize()
            .into_bytes();
        challenge.extend(tag);
        Ok(challenge)
    }

    /// The end of a challenge that this provider made for exactly this.
    fn end(
        &self,
        what: Use,
        secret: &str,
        account: &str,
        challenge: &[u8],
    ) -> Result<i64, &'static str> {
        let (signed, tag) = challenge.split_at_checked(SIGNED).ok_or("challenge")?;
        self.mac(what, secret, account, signed)?
            .verify_slice(tag)
            .map_err(|_| "challenge")?;
        let end = [signed[32], signed[33], signed[34], signed[35]];
        Ok(u32::from_be_bytes(end).into())
    }

    /// The subject of an account that a challenge for a sign-up can make. The
    /// device needs it before there is an account.
    fn newcomer(&self, challenge: &[u8]) -> Result<String, &'static str> {
        let message = [b"kscript.auth.passkey-subject.v1\0".as_slice(), challenge].concat();
        sign(self.key.as_bytes(), &message)
    }
}

impl Identity {
    /// The operator's settings for passkeys. Without them all of it stays off.
    pub fn with_passkeys(mut self, settings: Option<Settings>) -> Result<Self, &'static str> {
        if let Some(settings) = settings {
            let key: String = self
                .db
                .query_row(
                    "SELECT value FROM settings WHERE name='passkey_key'",
                    [],
                    |row| row.get(0),
                )
                .map_err(|_| "storage")?;
            let passkeys = Passkeys::open(settings, self.mail.as_ref(), key)?;
            if let Some(mail) = &mut self.mail {
                mail.recovery_hours = passkeys.wait / 3600;
            }
            self.passkeys = Some(passkeys);
        }
        Ok(self)
    }

    fn passkeys(&self) -> Result<&Passkeys, &'static str> {
        self.passkeys.as_ref().ok_or("denied")
    }

    pub(super) fn passkey_call(&mut self, op: &str, secret: &str, args: &[String]) -> Reply {
        let op = op.strip_prefix("auth.passkey.").ok_or("operation")?;
        match (op, args) {
            ("proof", []) => return Ok(vec![self.proof_needed(secret)?.into()]),
            ("options", [what, code @ ..]) => {
                return self.options(secret, Use::parse(what)?, code);
            }
            ("list", []) => return self.passkey_list(secret),
            ("wait", [code]) => return self.recovery_wait(secret, code),
            _ => {}
        }
        // Everything below comes from a form.
        let [submitted, args @ ..] = args else {
            return Err("operation");
        };
        proof(secret, submitted)?;
        self.passkeys()?;
        unnamed(match (op, args) {
            ("register", [email, answer, name, facts, life @ ..]) => {
                let profile = accounts::profile(&[name.clone(), facts.clone()])?;
                self.sign_up(
                    secret,
                    &address(email)?,
                    answer,
                    &profile,
                    &Life::read(life, self.sessions)?,
                )
            }
            ("login", [answer, life @ ..]) => {
                self.sign_in(secret, answer, &Life::read(life, self.sessions)?)
            }
            ("confirm", [answer]) => self.confirm_passkey(secret, answer),
            ("add", [answer, name, password]) => self.add_passkey(secret, answer, name, password),
            ("rename", [id, name, password]) => self.rename_passkey(secret, id, name, password),
            ("remove", [id, password]) => self.remove_passkey(secret, id, password),
            ("ask", [email]) => self.ask_recovery(secret, email),
            ("recover", [code, answer, name]) => self.recover(secret, code, answer, name),
            ("stop", [code]) => self.stop_recovery(secret, code),
            _ => Err("operation"),
        })
    }

    /// What the script of the page hands to the browser, and the site it is for.
    fn options(&self, secret: &str, what: Use, code: &[String]) -> Reply {
        let passkeys = self.passkeys()?;
        let mut account = String::new();
        let mut user = None;
        match (what, code) {
            (Use::SignUp | Use::SignIn, []) => self.guests.require(&self.db, secret)?,
            (Use::Add, []) => {
                let who = accounts::standing(&self.db, secret)?;
                // Nothing could be typed next to the button, so ask for the
                // check first. The device would keep a passkey nobody knows.
                if who.hash == NO_PASSWORD && !who.recent {
                    return Err("credentials");
                }
                user = Some(who.user);
            }
            (Use::Confirm, []) => user = Some(accounts::signed_in(&self.db, secret)?),
            (Use::Recover, [code]) => {
                user = Some(recovery::open(&self.db, secret, code)?);
            }
            _ => return Err("operation"),
        }
        let mut held = vec![];
        if let Some(user) = user {
            account = subject(&self.db, user)?;
            held = descriptors(&self.db, user)?;
        }
        let challenge = passkeys.challenge(what, secret, &account)?;
        let text = url().encode(&challenge);
        let place = &passkeys.place;
        let options = if matches!(what, Use::SignIn | Use::Confirm) {
            if what == Use::Confirm && held.is_empty() {
                return Err("credentials");
            }
            json!({"get": {
                "challenge": text, "rpId": place.domain, "userVerification": "required",
                "timeout": CHALLENGE_SECONDS * 1000, "allowCredentials": held
            }})
        } else {
            // The page fills in the names of a newcomer from its own form.
            let (address, name) = match user {
                Some(user) => self
                    .db
                    .query_row(
                        "SELECT address,name FROM users WHERE id=?1",
                        [user],
                        |row| Ok((row.get(0)?, row.get(1)?)),
                    )
                    .map_err(|_| "storage")?,
                None => {
                    account = passkeys.newcomer(&challenge)?;
                    (String::new(), String::new())
                }
            };
            json!({"create": {
                "challenge": text,
                "rp": {"id": place.domain, "name": passkeys.name},
                "user": {"id": url().encode(handle(&account)), "name": address, "displayName": name},
                "pubKeyCredParams": [{"type": "public-key", "alg": -7}, {"type": "public-key", "alg": -257}],
                "authenticatorSelection": {
                    "residentKey": "required", "requireResidentKey": true, "userVerification": "required"
                },
                "attestation": "none",
                "timeout": CHALLENGE_SECONDS * 1000, "excludeCredentials": held
            }})
        };
        Ok(vec![options.to_string(), place.site.clone()])
    }

    /// The first answer uses a challenge up, a wrong one too. This is saved
    /// before anybody looks at the rest of the answer.
    fn spend(
        &self,
        what: Use,
        secret: &str,
        account: &str,
        challenge: &[u8],
    ) -> Result<(), &'static str> {
        let end = self.passkeys()?.end(what, secret, account, challenge)?;
        let now = seconds()?;
        // An end that is further away comes from a clock that was ahead.
        if end <= now || end > now + CHALLENGE_SECONDS {
            return Err("expired");
        }
        let run = || -> db::Result<usize> {
            self.db.execute(
                "DELETE FROM spent_challenges WHERE rowid IN
                 (SELECT rowid FROM spent_challenges WHERE expires_at<=?1 LIMIT 128)",
                [now - REMEMBERED],
            )?;
            self.db.execute(
                "INSERT INTO spent_challenges(digest,expires_at) VALUES(?1,?2)
                 ON CONFLICT(digest) DO NOTHING",
                params![format!("{:x}", Sha256::digest(challenge)), end],
            )
        };
        if run().map_err(|_| "storage")? == 0 {
            return Err("spent");
        }
        Ok(())
    }

    /// A new passkey for `account`, which is empty before there is one.
    fn made(
        &self,
        what: Use,
        secret: &str,
        account: &str,
        answer: &str,
    ) -> Result<(New, Vec<u8>), &'static str> {
        let made = Registration::read(answer)?;
        let challenge = made.challenge()?;
        self.spend(what, secret, account, &challenge)?;
        Ok((made.check(&self.passkeys()?.place)?, challenge))
    }

    fn sign_up(
        &mut self,
        secret: &str,
        address: &str,
        answer: &str,
        profile: &accounts::Profile,
        life: &Life,
    ) -> Reply {
        self.guests.require(&self.db, secret)?;
        let (new, challenge) = self.made(Use::SignUp, secret, "", answer)?;
        self.reserve_attempt(&attempt_key("register", address), Some(secret))?
            .ok_or("throttled")?;
        let subject = self.passkeys()?.newcomer(&challenge)?;
        let guests = self.guests.clone();
        self.change(|tx| {
            guests.spend(tx, secret)?;
            let made = accounts::insert_as(tx, address, NO_PASSWORD, profile, &subject)?;
            let user = bound(&made.ok_or("taken")?[0], 1, i64::MAX)?;
            insert(tx, user, &new, NAME, true)?;
            Ok((
                accounts::open_browser(tx, Some(secret), user, life, accounts::PASSKEY)?,
                vec![],
            ))
        })
    }

    fn sign_in(&mut self, secret: &str, answer: &str, life: &Life) -> Reply {
        self.guests.require(&self.db, secret)?;
        let answer = Assertion::read(answer)?;
        self.spend(Use::SignIn, secret, "", &answer.challenge()?)?;
        let guests = self.guests.clone();
        let place = self.passkeys()?.place.clone();
        self.change(|tx| {
            let user = present(tx, &place, &answer, None)?;
            guests.spend(tx, secret)?;
            Ok((
                accounts::open_browser(tx, Some(secret), user, life, accounts::PASSKEY)?,
                recovery::cancel(tx, user)?,
            ))
        })
    }

    /// The person at a signed-in page shows the passkey again. The cookie from
    /// before is worth nothing after it.
    fn confirm_passkey(&mut self, secret: &str, answer: &str) -> Reply {
        let owner = accounts::signed_in(&self.db, secret)?;
        let answer = Assertion::read(answer)?;
        let account = subject(&self.db, owner)?;
        self.spend(Use::Confirm, secret, &account, &answer.challenge()?)?;
        let place = self.passkeys()?.place.clone();
        if self.db.kept().is_some() {
            self.change(|tx| {
                let user = accounts::signed_in(tx, secret)?;
                present(tx, &place, &answer, Some(user))?;
                Ok((vec![], recovery::cancel(tx, user)?))
            })?;
            // The new secret is made once the write lock is free.
            let next = token()?;
            let kept = self.db.kept().ok_or("storage")?;
            let left = kept.rotate(secret, &next, true)?.ok_or("credentials")?;
            return Ok(vec![next, left.to_string()]);
        }
        self.change(|tx| {
            let user = accounts::signed_in(tx, secret)?;
            present(tx, &place, &answer, Some(user))?;
            let next = token()?;
            let left: i64 = tx
                .query_row(
                    "UPDATE browsers SET digest=?1,passkey_at=unixepoch('subsec') WHERE digest=?2
                     RETURNING greatest(1,CAST(expires_at-unixepoch('subsec') AS INTEGER))",
                    params![digest(&next), digest(secret)],
                    |row| row.get(0),
                )
                .map_err(|_| "storage")?;
            Ok((vec![next, left.to_string()], recovery::cancel(tx, user)?))
        })
    }

    fn add_passkey(&mut self, secret: &str, answer: &str, name: &str, password: &str) -> Reply {
        let name = checked_name(name)?;
        let owner = accounts::signed_in(&self.db, secret)?;
        let account = subject(&self.db, owner)?;
        let (new, _) = self.made(Use::Add, secret, &account, answer)?;
        let who = self.confirm(secret, password)?;
        self.told(Purpose::PasskeyAdded, who.user, |tx| {
            who.check(tx, secret)?;
            if who.user != owner {
                return Err("owner");
            }
            insert(tx, who.user, &new, name, true)?;
            Ok(vec![])
        })
    }

    fn rename_passkey(&mut self, secret: &str, id: &str, name: &str, password: &str) -> Reply {
        let (id, name) = (bound(id, 1, i64::MAX)?, checked_name(name)?);
        let who = self.confirm(secret, password)?;
        self.change(|tx| {
            who.check(tx, secret)?;
            let changed = tx
                .execute(
                    "UPDATE passkeys SET name=?3 WHERE id=?1 AND user_id=?2",
                    params![id, who.user, name],
                )
                .map_err(|_| "storage")?;
            if changed == 0 {
                return Err("missing");
            }
            Ok((vec![], vec![]))
        })
    }

    fn remove_passkey(&mut self, secret: &str, id: &str, password: &str) -> Reply {
        let id = bound(id, 1, i64::MAX)?;
        let who = self.confirm(secret, password)?;
        self.told(Purpose::PasskeyRemoved, who.user, |tx| {
            who.check(tx, secret)?;
            let only = only(tx, who.user)?;
            let changed = tx
                .execute(
                    "DELETE FROM passkeys WHERE id=?1 AND user_id=?2",
                    [id, who.user],
                )
                .map_err(|_| "storage")?;
            if changed == 0 {
                return Err("missing");
            }
            // The change is taken back: it would lock the person out.
            let left: bool = tx
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM passkeys WHERE user_id=?1)",
                    [who.user],
                    |row| row.get(0),
                )
                .map_err(|_| "storage")?;
            if only && !left {
                return Err("input");
            }
            Ok(vec![])
        })
    }

    /// One change of the passkeys of an account, with a message to its owner.
    /// Only to a confirmed address: anybody can sign up with one of a stranger.
    pub(super) fn told(
        &mut self,
        purpose: Purpose,
        user: i64,
        work: impl FnOnce(&Db) -> Result<Vec<(Purpose, String)>, &'static str>,
    ) -> Reply {
        let notice = match (&self.mail, &self.outbox) {
            (Some(mail), Some(dir)) => self
                .db
                .query_row(
                    "SELECT subject,address FROM users WHERE id=?1 AND verified_at IS NOT NULL",
                    [user],
                    |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
                )
                .optional()
                .map_err(|_| "storage")?
                .map(|(subject, to)| -> Result<Notice, &'static str> {
                    let day = 86_400;
                    let text = mailer::compose(Some(mail), purpose, &to, &subject, seconds()?, day);
                    Ok(Notice {
                        dir: dir.clone(),
                        file: (purpose, mailer::notice_key(&subject)),
                        text,
                    })
                })
                .transpose()?,
            _ => None,
        };
        let done = self.change(|tx| {
            let useless = work(tx)?;
            if let Some(notice) = &notice {
                notice.publish()?;
            }
            Ok((vec![], useless))
        });
        // A refused change leaves the message about an earlier one alone. If
        // the store fails at the very end, one too many is the safe mistake.
        if done.is_ok() && notice.is_some() {
            mailer::wake(self.mail.as_ref());
        }
        done
    }

    /// What the signed-in person has to show before a change like this one.
    fn proof_needed(&self, secret: &str) -> Result<&'static str, &'static str> {
        let who = accounts::standing(&self.db, secret)?;
        Ok(if who.recent {
            "none"
        } else if who.hash != NO_PASSWORD {
            "password"
        } else if only(&self.db, who.user)? {
            "passkey"
        } else {
            "signIn"
        })
    }

    /// Five fields for each passkey. Never the key or its number.
    fn passkey_list(&self, secret: &str) -> Reply {
        self.passkeys_of(accounts::signed_in(&self.db, secret)?)
    }

    pub(super) fn passkeys_of(&self, user: i64) -> Reply {
        let run = || -> db::Result<Vec<String>> {
            let rows = self.db.query(
                "SELECT id,name,created_at,last_used_at,backed_up FROM passkeys
                 WHERE user_id=?1 ORDER BY id",
                [user],
            )?;
            let mut values = vec![];
            for row in &rows {
                values.extend([
                    row.get::<_, i64>(0)?.to_string(),
                    row.get(1)?,
                    row.get::<_, i64>(2)?.to_string(),
                    row.get::<_, Option<i64>>(3)?
                        .map_or(String::new(), |at| at.to_string()),
                    row.get::<_, u8>(4)?.to_string(),
                ]);
            }
            Ok(values)
        };
        run().map_err(|_| "storage")
    }
}

#[cfg(test)]
#[path = "../../../tests/passkeys_service.rs"]
mod tests;
