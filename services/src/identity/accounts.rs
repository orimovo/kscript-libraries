//! The account record, what a person changes on it, and the powers over other
//! people's accounts that an operator can give to one application.
use super::{
    Identity, Life, NO_PASSWORD, Purpose, Reply, address, attempt_key, bcrypt_hash, bound, digest,
    guests, hash_password, is_token, mailer, other_profile, own_profile, passkeys,
    replace_password, revoke, sweep_browsers, token, tokens, validate_new_password, with_tokens,
};
use super::db::{self, Db, OptionalExtension, Row, params};
use rusqlite::{Connection, TransactionBehavior};
use serde::Deserialize;
use serde_json::{Map, Value};
use std::time::Duration;

const VERSION: i32 = 1;
/// The highest number that an import may keep, far above any old numbering.
const MAX_ID: i64 = 1_000_000_000_000;
/// How a session began, where it matters.
pub(super) const PASSKEY: &str = "passkey";
const FRESH_SECONDS: i64 = 600;
const MAX_NAME: usize = 200;
const MAX_FACTS: usize = 16;
const MAX_FACT: usize = 1024;
/// All facts of an account, so that a page of 100 accounts fits in one frame.
const MAX_FACTS_BYTES: usize = 8192;
const MAX_PAGE: i64 = 100;

/// Milliseconds, as the times that a library sees.
macro_rules! now {
    () => {
        "CAST(unixepoch('subsec')*1000 AS INTEGER)"
    };
}
macro_rules! columns {
    () => {
        "u.id,u.address,u.subject,u.name,u.facts,u.created_at,u.updated_at,u.verified_at"
    };
}
pub(super) use {columns, now};

pub(super) fn record(row: &Row, at: usize) -> db::Result<Vec<String>> {
    let time = |n: usize| -> db::Result<String> {
        Ok(row
            .get::<_, Option<i64>>(at + n)?
            .map_or(String::new(), |t| t.to_string()))
    };
    Ok(vec![
        row.get::<_, i64>(at)?.to_string(),
        row.get(at + 1)?,
        row.get(at + 2)?,
        row.get(at + 3)?,
        row.get(at + 4)?,
        time(5)?,
        time(6)?,
        time(7)?,
    ])
}

/// Adds what an older file lacks and drops nothing, so the older provider can
/// still open it. Each column is checked on its own, as in `oidc.rs`.
pub(super) fn migrate(db: &mut Connection) -> Result<(), &'static str> {
    let guest_key = token()?;
    let passkey_key = token()?;
    let run = |db: &mut Connection| -> rusqlite::Result<()> {
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        for (table, name, definition) in [
            ("users", "name", "TEXT NOT NULL DEFAULT ''"),
            ("users", "facts", "TEXT NOT NULL DEFAULT '{}'"),
            ("users", "created_at", "INTEGER"),
            ("users", "updated_at", "INTEGER"),
            ("users", "verified_at", "INTEGER"),
            ("browsers", "idle_seconds", "INTEGER"),
            ("browsers", "seen_at", "REAL"),
            ("browsers", "auth_at", "REAL"),
            ("browsers", "method", "TEXT NOT NULL DEFAULT 'password'"),
            ("browsers", "sid", "INTEGER"),
            ("browsers", "passkey_at", "REAL"),
            // Changed by what ends every session of an account. See `kept`.
            ("users", "session_mark", "TEXT NOT NULL DEFAULT ''"),
        ] {
            let found: bool = tx.query_row(
                "SELECT EXISTS(SELECT 1 FROM pragma_table_info(?1) WHERE name=?2)",
                [table, name],
                |row| row.get(0),
            )?;
            if !found {
                tx.execute_batch(&format!(
                    "ALTER TABLE {table} ADD COLUMN {name} {definition}"
                ))?;
            }
        }
        tx.execute_batch(
            "
            CREATE TABLE IF NOT EXISTS codes (
                digest TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                purpose TEXT NOT NULL,
                address TEXT NOT NULL,
                bound TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                UNIQUE(user_id,purpose,bound)
            ) STRICT;
            CREATE INDEX IF NOT EXISTS code_expiry ON codes(expires_at);
            CREATE TABLE IF NOT EXISTS settings (
                name TEXT PRIMARY KEY,
                value TEXT NOT NULL
            ) STRICT;
            CREATE UNIQUE INDEX IF NOT EXISTS browser_session ON browsers(sid);
            CREATE TABLE IF NOT EXISTS session_values (
                sid INTEGER NOT NULL REFERENCES browsers(sid) ON DELETE CASCADE,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                flash INTEGER NOT NULL,
                PRIMARY KEY(sid,key)
            ) STRICT;
            CREATE TABLE IF NOT EXISTS spent_guests (
                digest TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL
            ) STRICT;
            CREATE INDEX IF NOT EXISTS spent_expiry ON spent_guests(expires_at);
            CREATE TABLE IF NOT EXISTS tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                digest TEXT NOT NULL UNIQUE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                abilities TEXT NOT NULL DEFAULT '*',
                created_at INTEGER NOT NULL,
                last_used_at INTEGER,
                expires_at INTEGER
            ) STRICT;
            CREATE INDEX IF NOT EXISTS token_user ON tokens(user_id);
            CREATE TABLE IF NOT EXISTS deleted_accounts (
                position INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                deleted_at INTEGER NOT NULL
            ) STRICT;
        ",
        )?;
        // Which person of a provider is which account. See `outside`.
        tx.execute_batch(
            "CREATE TABLE IF NOT EXISTS outside_links (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                issuer TEXT NOT NULL,
                subject TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (issuer, subject),
                UNIQUE (user_id, issuer)
            ) STRICT;",
        )?;
        guests::migrate(&tx, &guest_key)?;
        passkeys::migrate(&tx, &passkey_key)?;
        feed(&tx)?;
        let version: i32 = tx.query_row("PRAGMA user_version", [], |row| row.get(0))?;
        if version < VERSION {
            tx.pragma_update(None, "user_version", VERSION)?;
        }
        tx.commit()
    };
    run(db).map_err(|_| "storage")
}

/// Where each account stands in the feed of changes: the number of the last
/// change of what an application can copy, its passkeys too. A password or a
/// sign-in is no change. Triggers count, so that an older provider on the same
/// file does too.
fn feed(db: &Connection) -> rusqlite::Result<()> {
    let found: bool = db.query_row(
        "SELECT EXISTS(SELECT 1 FROM pragma_table_info('users') WHERE name='changed')",
        [],
        |row| row.get(0),
    )?;
    if found {
        return Ok(());
    }
    db.execute_batch(
        "ALTER TABLE users ADD COLUMN changed INTEGER NOT NULL DEFAULT 0;
         CREATE INDEX users_changed ON users(changed);
         UPDATE users SET changed=id;
         INSERT INTO settings(name,value)
             SELECT 'changes',coalesce(max(id),0) FROM users;
         CREATE TRIGGER account_added AFTER INSERT ON users BEGIN
             UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE name='changes';
             UPDATE users SET changed=(SELECT CAST(value AS INTEGER) FROM settings
                                       WHERE name='changes') WHERE id=NEW.id; END;
         CREATE TRIGGER account_changed AFTER UPDATE OF address,name,facts,verified_at ON users BEGIN
             UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE name='changes';
             UPDATE users SET changed=(SELECT CAST(value AS INTEGER) FROM settings
                                       WHERE name='changes') WHERE id=NEW.id; END;
         CREATE TRIGGER passkey_added AFTER INSERT ON passkeys BEGIN
             UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE name='changes';
             UPDATE users SET changed=(SELECT CAST(value AS INTEGER) FROM settings
                                       WHERE name='changes') WHERE id=NEW.user_id; END;
         CREATE TRIGGER passkey_renamed AFTER UPDATE OF name ON passkeys BEGIN
             UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE name='changes';
             UPDATE users SET changed=(SELECT CAST(value AS INTEGER) FROM settings
                                       WHERE name='changes') WHERE id=NEW.user_id; END;
         CREATE TRIGGER passkey_removed AFTER DELETE ON passkeys BEGIN
             UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE name='changes';
             UPDATE users SET changed=(SELECT CAST(value AS INTEGER) FROM settings
                                       WHERE name='changes') WHERE id=OLD.user_id; END;",
    )
}

/// What an application keeps with an account. The provider shows it and never
/// decides anything by it.
pub(super) struct Profile {
    name: String,
    facts: String,
}

impl Default for Profile {
    fn default() -> Self {
        Self {
            name: String::new(),
            facts: "{}".into(),
        }
    }
}

impl Profile {
    /// A name from elsewhere, such as a provider's claim, if it is one.
    pub(super) fn named(name: &str) -> Self {
        Self {
            name: checked_name(name).unwrap_or_default(),
            ..Self::default()
        }
    }
}

pub(super) fn profile(fields: &[String]) -> Result<Profile, &'static str> {
    match fields {
        [] => Ok(Profile::default()),
        [name, facts] => Ok(Profile {
            name: checked_name(name)?,
            facts: checked_facts(facts)?,
        }),
        _ => Err("operation"),
    }
}

fn checked_name(name: &str) -> Result<String, &'static str> {
    if name.chars().count() > MAX_NAME || name.chars().any(char::is_control) {
        return Err("input");
    }
    Ok(name.to_owned())
}

fn checked_facts(text: &str) -> Result<String, &'static str> {
    if text.len() > 8 * MAX_FACTS_BYTES {
        return Err("input");
    }
    let facts: Map<String, Value> = serde_json::from_str(text).map_err(|_| "input")?;
    let sound = facts.len() <= MAX_FACTS
        && facts.iter().all(|(key, value)| {
            (1..=32).contains(&key.len())
                && key
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
                && value.as_str().is_some_and(|value| value.len() <= MAX_FACT)
        });
    let text = Value::Object(facts).to_string();
    if !sound || text.len() > MAX_FACTS_BYTES {
        return Err("input");
    }
    Ok(text)
}

/// `name`, value, `facts`, value: each at most once, and what is left out stays.
fn changes(fields: &[String]) -> Result<(Option<String>, Option<String>), &'static str> {
    let (mut name, mut facts) = (None, None);
    for pair in fields.chunks(2) {
        match pair {
            [field, value] if field == "name" && name.is_none() => {
                name = Some(checked_name(value)?);
            }
            [field, value] if field == "facts" && facts.is_none() => {
                facts = Some(checked_facts(value)?);
            }
            _ => return Err("operation"),
        }
    }
    Ok((name, facts))
}

fn update(db: &Db, user: i64, fields: &[String]) -> Result<(), &'static str> {
    let (name, facts) = changes(fields)?;
    let changed = db
        .execute(
            concat!(
                "UPDATE users SET name=coalesce(?2,name),facts=coalesce(?3,facts),updated_at=",
                now!(),
                " WHERE id=?1"
            ),
            params![user, name, facts],
        )
        .map_err(|_| "storage")?;
    if changed == 0 { Err("missing") } else { Ok(()) }
}

pub(super) fn find(db: &Db, user: i64) -> Reply {
    db.query_row(
        concat!("SELECT ", columns!(), " FROM users u WHERE u.id=?1"),
        [user],
        |row| record(row, 0),
    )
    .optional()
    .map_err(|_| "storage")?
    .ok_or("missing")
}

/// Gives nothing when the address is taken.
pub(super) fn insert(
    db: &Db,
    address: &str,
    hash: &str,
    profile: &Profile,
) -> Result<Option<Vec<String>>, &'static str> {
    // An identity store may be replaced independently of application data.
    // Never recycle the public owner key, even when rowids start over. The
    // number of a deleted account is not used again either: an application
    // may have kept it with its own rows.
    insert_as(db, address, hash, profile, &token()?)
}

/// `insert` with a subject that nobody has had, from the provider's own key.
pub(super) fn insert_as(
    db: &Db,
    address: &str,
    hash: &str,
    profile: &Profile,
    subject: &str,
) -> Result<Option<Vec<String>>, &'static str> {
    let user: Option<i64> = db
        .query_row(
            concat!(
                "INSERT INTO users(id,address,password_hash,subject,name,facts,created_at,updated_at)
                 VALUES(1+greatest(coalesce((SELECT max(id) FROM users),0),
                              coalesce((SELECT CAST(value AS INTEGER) FROM settings
                                        WHERE name='last_deleted_user'),0)),
                        ?1,?2,?3,?4,?5,",
                now!(),
                ",",
                now!(),
                ") ON CONFLICT(address) DO NOTHING RETURNING id"
            ),
            params![address, hash, subject, profile.name, profile.facts],
            |row| row.get(0),
        )
        .optional()
        .map_err(|_| "storage")?;
    user.map(|user| find(db, user)).transpose()
}

pub(super) fn mark_verified(db: &Db, user: i64) -> Result<(), &'static str> {
    let changed = db
        .execute(
            concat!(
                "UPDATE users SET verified_at=coalesce(verified_at,",
                now!(),
                "),updated_at=",
                now!(),
                " WHERE id=?1"
            ),
            [user],
        )
        .map_err(|_| "storage")?;
    if changed == 0 { Err("missing") } else { Ok(()) }
}

/// A code or a link goes to an address, so a new address ends the open ones.
pub(super) fn set_address(
    db: &Db,
    user: i64,
    address: &str,
    verified: bool,
) -> Result<Vec<(Purpose, String)>, &'static str> {
    let taken: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM users WHERE address=?2 AND id<>?1)",
            params![user, address],
            |row| row.get(0),
        )
        .map_err(|_| "storage")?;
    if taken {
        return Err("duplicate");
    }
    let changed = db
        .execute(
            concat!(
                "UPDATE users SET updated_at=",
                now!(),
                ",verified_at=CASE WHEN ?3 THEN ",
                now!(),
                " WHEN address=?2 THEN verified_at END,address=?2 WHERE id=?1"
            ),
            params![user, address, verified],
        )
        .map_err(|_| "storage")?;
    if changed == 0 {
        return Err("missing");
    }
    super::codes::drop_all(db, user)
}

/// Opens a browser session with a secret that no request has carried before.
/// It takes the values of a guest that the caller has just spent.
pub(super) fn open_browser(
    db: &Db,
    guest: Option<&str>,
    user: i64,
    life: &Life,
    method: &str,
) -> Reply {
    let secret = token()?;
    if let Some(kept) = db.kept() {
        let passkey = method == PASSKEY;
        kept.open_browser(db, &secret, guest, user, life.ttl, life.idle, method, passkey)?;
        let mut values = vec![secret, life.ttl.to_string()];
        if life.full {
            values.extend(find(db, user)?);
        }
        return Ok(values);
    }
    sweep_browsers(db)?;
    let key = digest(&secret);
    let guest = guest.map(digest).unwrap_or_default();
    let run = || -> db::Result<usize> {
        // A guest with values has a row. It becomes the session, so they come along.
        let taken = db.execute(
            "UPDATE browsers SET digest=?1 WHERE digest=?2 AND user_id IS NULL",
            [&key, &guest],
        )?;
        if taken == 0 {
            db.execute(
                "INSERT INTO browsers(digest,expires_at) VALUES(?1,0)",
                [&key],
            )?;
        }
        db.execute(
            "UPDATE browsers SET user_id=?2,expires_at=unixepoch('subsec')+?3,idle_seconds=?4,
                seen_at=CASE WHEN CAST(?4 AS BIGINT) IS NULL THEN NULL ELSE unixepoch('subsec') END,auth_at=unixepoch('subsec'),
                method=?5,passkey_at=CASE WHEN ?5=?6 THEN unixepoch('subsec') END WHERE digest=?1",
            params![key, user, life.ttl, life.idle, method, PASSKEY],
        )
    };
    run().map_err(|_| "storage")?;
    let mut values = vec![secret, life.ttl.to_string()];
    if life.full {
        values.extend(find(db, user)?);
    }
    Ok(values)
}

/// Removes what a browser holds, whoever it is.
pub(super) fn drop_browser(db: &Db, secret: &str) -> Result<(), &'static str> {
    if db.kept().is_some() {
        let secret = secret.to_owned();
        return db.later(move |kept| kept.drop_browser(&secret).map(drop));
    }
    db.execute("DELETE FROM browsers WHERE digest=?1", [digest(secret)])
        .map(|_| ())
        .map_err(|_| "storage")
}

pub(crate) fn signed_in(db: &Db, secret: &str) -> Result<i64, &'static str> {
    if let Some(kept) = db.kept() {
        let session = kept.visit(db, secret)?;
        let account = session.and_then(|session| session.account);
        return account.map(|account| account.user).ok_or("credentials");
    }
    db.query_row(
        concat!(
            "SELECT user_id FROM browsers WHERE digest=?1 AND user_id IS NOT NULL AND ",
            live!()
        ),
        [digest(secret)],
        |row| row.get(0),
    )
    .optional()
    .map_err(|_| "storage")?
    .ok_or("credentials")
}

/// The signed-in person, and whether the way they signed in still counts as a
/// proof: a passkey for ten minutes, or any sign-in when there is neither a
/// password nor a passkey to ask for.
pub(super) struct Standing {
    pub user: i64,
    pub hash: String,
    pub recent: bool,
    address: String,
}

pub(super) fn standing(db: &Db, secret: &str) -> Result<Standing, &'static str> {
    if let Some(kept) = db.kept() {
        let session = kept.visit(db, secret)?.ok_or("credentials")?;
        let user = session.account.as_ref().ok_or("credentials")?.user;
        let (hash, address, passkey): (String, String, bool) = db
            .query_row(
                "SELECT password_hash,address,EXISTS(SELECT 1 FROM passkeys WHERE user_id=?1)
                 FROM users WHERE id=?1",
                [user],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("credentials")?;
        let proof = if hash == NO_PASSWORD && !passkey {
            session.auth_ms
        } else {
            session.passkey_ms
        };
        let recent = proof.is_some_and(|at| at.abs_diff(session.now_ms) < FRESH_SECONDS as u64 * 1000);
        return Ok(Standing {
            user,
            hash,
            recent,
            address,
        });
    }
    db.query_row(
        concat!(
            "SELECT u.id,u.password_hash,u.address,coalesce(abs(unixepoch('subsec')-CASE WHEN
                u.password_hash=?3 AND NOT EXISTS(SELECT 1 FROM passkeys WHERE user_id=u.id)
                THEN auth_at ELSE passkey_at END)<?2,FALSE)
             FROM users u JOIN browsers b ON b.user_id=u.id WHERE b.digest=?1 AND ",
            live!()
        ),
        params![digest(secret), FRESH_SECONDS, NO_PASSWORD],
        |row| {
            Ok(Standing {
                user: row.get(0)?,
                hash: row.get(1)?,
                address: row.get(2)?,
                recent: row.get(3)?,
            })
        },
    )
    .optional()
    .map_err(|_| "storage")?
    .ok_or("credentials")
}

/// Someone who proved again that the account is theirs. A cookie alone must
/// not move an account to another address or delete it.
pub(super) struct Confirmed {
    pub user: i64,
    pub address: String,
    hash: String,
    attempt: Option<i64>,
}

impl Confirmed {
    /// Call it under the write lock: another worker may have ended the session
    /// or changed the password while this one was hashing.
    pub fn check(&self, db: &Db, secret: &str) -> Result<(), &'static str> {
        let unchanged: bool = db
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM users WHERE id=?1 AND password_hash=?2)",
                params![self.user, self.hash],
                |row| row.get(0),
            )
            .map_err(|_| "storage")?;
        if !unchanged || signed_in(db, secret)? != self.user {
            return Err("credentials");
        }
        if let Some(attempt) = self.attempt {
            db.execute(
                "DELETE FROM auth_attempts WHERE digest=?1 AND id<=?2",
                params![attempt_key("verify", &self.address), attempt],
            )
            .map_err(|_| "storage")?;
        }
        Ok(())
    }
}

/// What removing an account leaves to do: names, and the messages to send.
type Removed = (Vec<String>, Vec<(Purpose, String)>);

/// Removes everything the store has of an account. Gives its last record.
fn remove(db: &Db, user: i64) -> Result<Removed, &'static str> {
    let account = find(db, user)?;
    let mut messages = revoke(db, user, true)?;
    let notice = mailer::notice_key(&account[2]);
    messages.extend(Purpose::NOTICES.map(|purpose| (purpose, notice.clone())));
    for scope in ["verify", "register"] {
        db.execute(
            "DELETE FROM auth_attempts WHERE digest=?1",
            [attempt_key(scope, &account[1])],
        )
        .map_err(|_| "storage")?;
    }
    // Before the row goes: the apps to tell, and the end of what they hold.
    crate::idp::apps::gone(db, user)?;
    // What an application keeps about the person is its own to remove.
    db.execute(
        concat!(
            "INSERT INTO deleted_accounts(subject,deleted_at) VALUES(?1,",
            now!(),
            ")"
        ),
        [&account[2]],
    )
    .map_err(|_| "storage")?;
    db.execute("DELETE FROM users WHERE id=?1", [user])
        .and_then(|_| {
            db.execute(
                "INSERT INTO settings(name,value) VALUES('last_deleted_user',?1)
                 ON CONFLICT(name) DO UPDATE
                 SET value=greatest(CAST(settings.value AS INTEGER),CAST(excluded.value AS INTEGER))",
                [user.to_string()],
            )
        })
        .map_err(|_| "storage")?;
    Ok((account, messages))
}

impl Identity {
    pub(super) fn confirm(
        &mut self,
        secret: &str,
        password: &str,
    ) -> Result<Confirmed, &'static str> {
        let Standing {
            user,
            hash,
            address,
            recent,
        } = standing(&self.db, secret)?;
        let mut attempt = None;
        if !recent {
            if hash == NO_PASSWORD {
                return Err("credentials");
            }
            let (counted, verified) = self.verify_counted(&address, password, &hash)?;
            if !verified {
                return Err("credentials");
            }
            attempt = Some(counted);
        }
        // A password takes a while to check. What follows takes the write
        // lock, under which Redis is not asked again.
        self.fresh(Some(secret));
        Ok(Confirmed {
            user,
            address,
            hash,
            attempt,
        })
    }

    /// The proof that a deletion asks for, before anything is done for it. It
    /// is counted as an attempt, and given back when it holds.
    pub(crate) fn proves(&mut self, secret: &str, password: &str) -> Result<(), &'static str> {
        let who = self.confirm(secret, password)?;
        self.change(|tx| {
            who.check(tx, secret)?;
            Ok((vec![], vec![]))
        })
        .map(drop)
    }

    pub(super) fn update_own(&mut self, secret: &str, fields: &[String]) -> Reply {
        self.change(|tx| {
            let user = signed_in(tx, secret)?;
            update(tx, user, fields)?;
            Ok((vec![], vec![]))
        })
    }

    pub(super) fn delete_own(&mut self, secret: &str, password: &str) -> Reply {
        let who = self.confirm(secret, password)?;
        self.change(|tx| {
            who.check(tx, secret)?;
            Ok((vec![], remove(tx, who.user)?.1))
        })?;
        self.empty_journal();
        Ok(vec![])
    }

    /// The journal still shows what a deletion removed. If another worker is
    /// busy with it, a later write overwrites it.
    /// A server has a journal of its own, which only its operator clears.
    fn empty_journal(&self) {
        let Some(file) = self.db.file() else { return };
        self.db.busy_timeout(Duration::from_millis(200));
        let _ = file.execute_batch("PRAGMA wal_checkpoint(TRUNCATE)");
        self.db.busy_timeout(super::BUSY);
    }

    /// One transaction, then the messages that it made useless.
    pub(super) fn change(
        &mut self,
        work: impl FnOnce(&Db) -> Result<Removed, &'static str>,
    ) -> Reply {
        let tx = self
            .db
            .write()
            .map_err(|_| "storage")?;
        let (values, messages) = work(&tx)?;
        tx.commit().map_err(|_| "storage")?;
        mailer::remove(self.outbox.as_deref(), &messages);
        Ok(values)
    }
}

/// `accounts` in the configuration. The host cannot say which package sent a
/// frame, so an application proves itself with a key that only it can read.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Access {
    key_digest: String,
    allow: Vec<Power>,
    /// The account fields that the application sees. None unless named; the
    /// number and the subject are always given.
    #[serde(default)]
    fields: Vec<Field>,
}

#[derive(Deserialize, Clone, Copy, PartialEq)]
#[serde(rename_all = "camelCase")]
enum Field {
    Email,
    Name,
    Facts,
    CreatedAt,
    UpdatedAt,
    VerifiedAt,
    /// The names and times of the passkeys. No part of the record.
    Passkeys,
}

/// The fields in the order of `record`, after its number. The subject has none.
const COLUMNS: [(usize, Field, &str); 6] = [
    (1, Field::Email, "email"),
    (3, Field::Name, "name"),
    (4, Field::Facts, "facts"),
    (5, Field::CreatedAt, "createdAt"),
    (6, Field::UpdatedAt, "updatedAt"),
    (7, Field::VerifiedAt, "verifiedAt"),
];

#[derive(Deserialize, Clone, Copy, PartialEq)]
#[serde(rename_all = "camelCase")]
enum Power {
    Read,
    SignIn,
    Manage,
    Import,
}

impl Access {
    pub(super) fn check(&self) -> Result<(), &'static str> {
        if is_token(&self.key_digest) {
            Ok(())
        } else {
            Err("configuration")
        }
    }

    fn allows(&self, key: &str, power: Power) -> bool {
        is_token(key) && digest(key) == self.key_digest && self.allow.contains(&power)
    }

    /// One record as the application may see it: what it did not name is
    /// left empty, and a last value says what was given.
    fn seen(&self, mut account: Vec<String>) -> Vec<String> {
        let mut given = vec![];
        for (at, field, name) in COLUMNS {
            if self.fields.contains(&field) {
                given.push(name);
            } else {
                account[at].clear();
            }
        }
        account.push(given.join(","));
        account
    }
}

fn identifier(text: &str) -> Result<i64, &'static str> {
    bound(text, 1, i64::MAX)
}

/// A time in the past, in milliseconds. Empty means unknown.
fn past(db: &Db, text: &str) -> Result<Option<i64>, &'static str> {
    if text.is_empty() {
        return Ok(None);
    }
    let now: i64 = db
        .query_row(concat!("SELECT ", now!()), [], |row| row.get(0))
        .map_err(|_| "storage")?;
    bound(text, 0, now).map(Some)
}

impl Identity {
    pub(super) fn accounts(&mut self, op: &str, key: &str, args: &[String]) -> Reply {
        let op = op.strip_prefix("auth.accounts.").ok_or("operation")?;
        let power = match op {
            "find" | "findAddress" | "findSubject" | "findSubjects" | "count" | "list"
            | "deleted" | "changes" | "passkeys" => Power::Read,
            "login" => Power::SignIn,
            "create" | "update" | "setAddress" | "setPassword" | "markVerified" | "signOut"
            | "delete" | "tokens" | "revokeToken" => Power::Manage,
            "import" => Power::Import,
            _ => return Err("operation"),
        };
        let Some(access) = self.access.as_ref().filter(|a| a.allows(key, power)) else {
            return Err("denied");
        };
        // Finding a person by the address tells that it has an account.
        if op == "findAddress" && !access.fields.contains(&Field::Email) {
            return Err("field");
        }
        if op == "passkeys" && !access.fields.contains(&Field::Passkeys) {
            return Err("field");
        }
        let mut reply = self.account_call(op, args)?;
        let Some(access) = self.access.as_ref() else {
            return Err("denied");
        };
        match op {
            "find" | "findAddress" | "findSubject" | "create" | "delete" => {
                reply = access.seen(reply);
            }
            // The last value of an import says whether a password was kept.
            "import" => {
                let kept = reply.pop().ok_or("storage")?;
                reply = access.seen(reply);
                reply.push(kept);
            }
            // Each is a record and then where it stands.
            "changes" => {
                reply = reply
                    .chunks(9)
                    .flat_map(|change| {
                        let mut seen = access.seen(change[..8].to_vec());
                        seen.push(change[8].clone());
                        seen
                    })
                    .collect();
            }
            "list" | "findSubjects" => {
                reply = reply
                    .chunks(8)
                    .flat_map(|account| access.seen(account.to_vec()))
                    .collect();
            }
            _ => {}
        }
        Ok(reply)
    }

    fn account_call(&mut self, op: &str, args: &[String]) -> Reply {
        match (op, args) {
            ("find", [id]) => find(&self.db, identifier(id)?),
            ("findAddress", [email]) => self.look_up("u.address", &address(email)?),
            ("findSubject", [subject]) => self.look_up("u.subject", subject),
            ("findSubjects", subjects) if subjects.len() <= MAX_PAGE as usize => {
                let mut found = vec![];
                for subject in subjects {
                    match self.look_up("u.subject", subject) {
                        Ok(account) => found.extend(account),
                        Err("missing") => {}
                        Err(error) => return Err(error),
                    }
                }
                Ok(found)
            }
            ("findSubjects", _) => Err("input"),
            ("deleted", [after, limit]) => {
                self.deleted(bound(after, 0, i64::MAX)?, bound(limit, 1, MAX_PAGE)?)
            }
            ("changes", [after, limit]) => {
                self.changes(bound(after, 0, i64::MAX)?, bound(limit, 1, MAX_PAGE)?)
            }
            ("passkeys", [id]) => {
                let id = identifier(id)?;
                find(&self.db, id)?;
                self.passkeys_of(id)
            }
            ("count", []) => self
                .db
                .query_row("SELECT count(*) FROM users", [], |row| row.get::<_, i64>(0))
                .map(|n| vec![n.to_string()])
                .map_err(|_| "storage"),
            ("list", [after, limit]) => {
                self.page(bound(after, 0, i64::MAX)?, bound(limit, 1, MAX_PAGE)?)
            }
            ("login", [secret, id, life @ ..]) => {
                let id = identifier(id)?;
                let life = Life::read(life, self.sessions)?;
                if !secret.is_empty() && !is_token(secret) {
                    return Err("input");
                }
                let guests = self.guests.clone();
                self.change(|tx| {
                    find(tx, id)?;
                    // Whatever this browser held before ends with it. Only what
                    // a guest kept goes along, never the values of an account.
                    let guest = guests.live(tx, secret)?;
                    if guest {
                        guests.spend(tx, secret)?;
                    } else {
                        drop_browser(tx, secret)?;
                    }
                    let opened = open_browser(tx, guest.then_some(secret), id, &life, "app")?;
                    Ok((opened, vec![]))
                })
            }
            ("create", [email, password, name, facts, verified]) => {
                let hash = if password.is_empty() {
                    NO_PASSWORD.to_owned()
                } else {
                    validate_new_password(password, self.password_minimum)?;
                    hash_password(password)?
                };
                let verified = match verified.as_str() {
                    "1" => true,
                    "0" => false,
                    _ => return Err("input"),
                };
                let profile = profile(&[name.clone(), facts.clone()])?;
                self.add(email, &hash, &profile, |tx, user| {
                    if verified {
                        mark_verified(tx, user)
                    } else {
                        Ok(())
                    }
                })
            }
            ("import", [email, encoded, name, facts, created, verified, more @ ..]) => {
                let (keep_old, wanted) = match more {
                    [] => (false, None),
                    [keep, id] if keep == "0" || keep == "1" => {
                        let id = (!id.is_empty()).then(|| bound(id, 1, MAX_ID)).transpose()?;
                        (keep == "1", id)
                    }
                    _ => return Err("input"),
                };
                let created = past(&self.db, created)?;
                let verified = past(&self.db, verified)?;
                // The verifier must never take its memory use from imported
                // data: only the provider's own settings are kept, and on request
                // those of another system within fixed bounds.
                let kept = own_profile(encoded).is_some()
                    || (keep_old && (other_profile(encoded).is_some() || bcrypt_hash(encoded)));
                let hash = if kept { encoded } else { NO_PASSWORD };
                let profile = profile(&[name.clone(), facts.clone()])?;
                let email = address(email)?;
                let mut account = self.change(|tx| {
                    let made = insert(tx, &email, hash, &profile)?.ok_or("duplicate")?;
                    let mut user = identifier(&made[0])?;
                    if let Some(wanted) = wanted {
                        // The next number is one that nobody has had. A lower one
                        // may be the number of a deleted account.
                        if wanted < user {
                            return Err("input");
                        }
                        tx.execute("UPDATE users SET id=?2 WHERE id=?1", params![user, wanted])
                            .map_err(|_| "storage")?;
                        user = wanted;
                    }
                    tx.execute(
                        "UPDATE users SET created_at=?2,verified_at=?3 WHERE id=?1",
                        params![user, created, verified],
                    )
                    .map_err(|_| "storage")?;
                    Ok((find(tx, user)?, vec![]))
                })?;
                account.push(u8::from(kept).to_string());
                Ok(account)
            }
            ("update", [id, fields @ ..]) => {
                let id = identifier(id)?;
                self.change(|tx| update(tx, id, fields).map(|()| (vec![], vec![])))
            }
            ("setAddress", [id, email]) => {
                let (id, email) = (identifier(id)?, address(email)?);
                self.change(|tx| Ok((vec![], set_address(tx, id, &email, false)?)))
            }
            ("setPassword", [id, password]) => {
                let id = identifier(id)?;
                validate_new_password(password, self.password_minimum)?;
                let hash = hash_password(password)?;
                self.change(|tx| {
                    find(tx, id)?;
                    Ok((vec![], replace_password(tx, id, &hash)?))
                })
            }
            ("markVerified", [id]) => {
                let id = identifier(id)?;
                self.change(|tx| mark_verified(tx, id).map(|()| (vec![], vec![])))
            }
            ("signOut", [id, ends @ ..]) => {
                let id = identifier(id)?;
                let ends = with_tokens(ends)?;
                self.change(|tx| {
                    find(tx, id)?;
                    Ok((vec![], revoke(tx, id, ends)?))
                })
            }
            ("tokens", [id]) => tokens::list(&self.db, identifier(id)?),
            ("revokeToken", [id, which]) => {
                let id = identifier(id)?;
                self.change(|tx| tokens::revoke(tx, id, which).map(|()| (vec![], vec![])))
            }
            ("delete", [id]) => {
                let id = identifier(id)?;
                let account = self.change(|tx| remove(tx, id))?;
                self.empty_journal();
                Ok(account)
            }
            _ => Err("operation"),
        }
    }

    /// The accounts that changed after the position `after`, each with where it
    /// stands now. Deleted ones are in `deleted`.
    fn changes(&self, after: i64, limit: i64) -> Reply {
        // A position that the store has not reached comes from another store,
        // or from before a backup was put back: what it read may be gone.
        let reached: bool = self
            .db
            .query_row(
                "SELECT CAST(value AS INTEGER)>=?1 FROM settings WHERE name='changes'",
                [after],
                |row| row.get(0),
            )
            .map_err(|_| "storage")?;
        if !reached {
            return Err("resync");
        }
        let run = || -> db::Result<Vec<String>> {
            let rows = self.db.query(
                concat!(
                    "SELECT ",
                    columns!(),
                    ",u.changed FROM users u WHERE u.changed>?1 ORDER BY u.changed LIMIT ?2"
                ),
                [after, limit],
            )?;
            let mut values = vec![];
            for row in &rows {
                values.extend(record(row, 0)?);
                values.push(row.get::<_, i64>(8)?.to_string());
            }
            Ok(values)
        };
        run().map_err(|_| "storage")
    }

    /// Who was deleted after the position `after`: position, subject, time.
    fn deleted(&self, after: i64, limit: i64) -> Reply {
        let run = || -> db::Result<Vec<String>> {
            let rows = self.db.query(
                "SELECT position,subject,deleted_at FROM deleted_accounts
                 WHERE position>?1 ORDER BY position LIMIT ?2",
                [after, limit],
            )?;
            let mut values = vec![];
            for row in &rows {
                values.push(row.get::<_, i64>(0)?.to_string());
                values.push(row.get(1)?);
                values.push(row.get::<_, i64>(2)?.to_string());
            }
            Ok(values)
        };
        run().map_err(|_| "storage")
    }

    fn look_up(&self, column: &'static str, value: &str) -> Reply {
        let sql = format!(
            concat!("SELECT ", columns!(), " FROM users u WHERE {}=?1"),
            column
        );
        self.db
            .query_row(&sql, [value], |row| record(row, 0))
            .optional()
            .map_err(|_| "storage")?
            .ok_or("missing")
    }

    fn page(&self, after: i64, limit: i64) -> Reply {
        let run = || -> db::Result<Vec<String>> {
            let rows = self.db.query(
                concat!(
                    "SELECT ",
                    columns!(),
                    " FROM users u WHERE u.id>?1 ORDER BY u.id LIMIT ?2"
                ),
                [after, limit],
            )?;
            let mut values = vec![];
            for row in &rows {
                values.extend(record(row, 0)?);
            }
            Ok(values)
        };
        run().map_err(|_| "storage")
    }

    /// A new account from the application itself, outside the sign-up limit.
    fn add(
        &mut self,
        email: &str,
        hash: &str,
        profile: &Profile,
        then: impl FnOnce(&Db, i64) -> Result<(), &'static str>,
    ) -> Reply {
        let email = address(email)?;
        self.change(|tx| {
            let created = insert(tx, &email, hash, profile)?.ok_or("duplicate")?;
            let user = identifier(&created[0])?;
            then(tx, user)?;
            Ok((find(tx, user)?, vec![]))
        })
    }
}
