//! Sessions of an identity store in Redis or Valkey, when its settings name a
//! server: browser sessions, the values that guests and people keep in them,
//! and the bearer sessions of a sign-in. Accounts, codes, passkeys and named
//! tokens stay in the store.
//!
//! | Key | Holds |
//! | --- | --- |
//! | `meta` | The format |
//! | `b:DIGEST` | A browser: its account, if signed in, and its values |
//! | `t:DIGEST` | The account of a bearer session |
//! | `u:SUBJECT` | The keys of one account, by their end |
//! | `guests` | The guests that keep values, by their end |
//!
//! All are below `{kscript_sessions}:`, or `{kscript_sessions_NAME}:`, which
//! `kscript/redis` cannot open. Only digests of secrets are stored.
//!
//! **A session counts only while the store says so.** It carries the subject
//! and the session mark of its account, and each use reads the account and
//! compares. So what ends every session is one write to the store, which also
//! holds when the server cannot be reached then or brings an old session back.
use super::{Reply, db::Db, digest};
use crate::redis::{Place, Row, Tables};
use std::{
    cell::{Cell, RefCell},
    time::Duration,
};

const SCRIPT: &str = include_str!("kept.lua");
/// For a command while the write lock of the store is held, which others wait
/// 3 seconds for.
const HELD: Duration = Duration::from_millis(500);

pub(crate) struct Kept {
    tables: RefCell<Tables>,
    held: Cell<bool>,
    /// The session that this request read last. Under the write lock it is not
    /// read again: what ends every session is in the store.
    seen: RefCell<Option<(String, Option<Session>)>>,
}

/// A session that Redis holds. What the store says about it is not yet asked.
#[derive(Clone)]
pub(crate) struct Session {
    /// The account, unless it is a guest's.
    pub account: Option<Account>,
    pub expires_ms: i64,
    pub auth_ms: Option<i64>,
    pub passkey_ms: Option<i64>,
    /// The time of the server that holds it.
    pub now_ms: i64,
}

#[derive(Clone)]
pub(crate) struct Account {
    pub user: i64,
    subject: String,
    mark: String,
}

fn browser(secret: &str) -> String {
    format!("b:{}", digest(secret))
}

fn bearer(token: &str) -> String {
    format!("t:{}", digest(token))
}

fn optional(text: &str) -> Result<Option<i64>, &'static str> {
    match text {
        "" => Ok(None),
        text => text.parse().map(Some).map_err(|_| "storage"),
    }
}

/// What the store says about an account now: its subject and its session mark.
fn marked(db: &Db, user: i64) -> Result<(String, String), &'static str> {
    db.query_row(
        "SELECT subject,session_mark FROM users WHERE id=?1",
        [user],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
    .map_err(|_| "storage")
}

impl Kept {
    pub fn open(place: Place<'_>, name: Option<&str>) -> Result<Self, &'static str> {
        Tables::new(place, "sessions", name, SCRIPT)
            .map(|tables| Self {
                tables: RefCell::new(tables),
                held: Cell::new(false),
                seen: RefCell::new(None),
            })
            .map_err(|_| "configuration")
    }

    pub fn held(&self, held: bool) {
        self.held.set(held);
    }

    /// At the start of each request: nothing is remembered from the last.
    pub fn fresh(&self) {
        self.seen.take();
    }

    /// `keys` come after `meta`, and `args` after the operation.
    fn run(&self, keys: &[&str], args: &[&str]) -> Result<Row, &'static str> {
        let mut tables = self.tables.borrow_mut();
        match self.held.get() {
            true => tables.begin_within(HELD),
            false => tables.begin(),
        }
        let keys: Vec<String> = std::iter::once("meta")
            .chain(keys.iter().copied())
            .map(str::to_owned)
            .collect();
        let mut row = tables.run(&keys, args).map_err(|_| "storage")?;
        match row
            .code(&["full", "input", "missing", "credentials", "storage"])
            .map_err(|_| "storage")?
        {
            Some(code) => Err(code),
            None => Ok(row),
        }
    }

    /// The session under `key`, if it has not ended.
    fn read(&self, key: &str, note_after: i64) -> Result<Option<Session>, &'static str> {
        if self.held.get()
            && let Some((seen, session)) = &*self.seen.borrow()
            && seen == key
        {
            return Ok(session.clone());
        }
        let session = self.ask(key, note_after)?;
        self.seen.replace(Some((key.to_owned(), session.clone())));
        Ok(session)
    }

    fn ask(&self, key: &str, note_after: i64) -> Result<Option<Session>, &'static str> {
        let mut row = self.run(&[key], &["visit", &note_after.to_string()])?;
        let Ok(user) = row.text() else {
            return Ok(None);
        };
        let (subject, mark) = (row.text()?, row.text()?);
        let expires_ms = row.text()?.parse().map_err(|_| "storage")?;
        let (auth, passkey, _method, now) = (row.text()?, row.text()?, row.text()?, row.text()?);
        Ok(Some(Session {
            account: optional(&user)?.map(|user| Account {
                user,
                subject,
                mark,
            }),
            expires_ms,
            auth_ms: optional(&auth)?,
            passkey_ms: optional(&passkey)?,
            now_ms: now.parse().map_err(|_| "storage")?,
        }))
    }

    /// One whose account, if it has one, still counts it. Another is removed.
    fn live(&self, db: &Db, key: &str, note_after: i64) -> Result<Option<Session>, &'static str> {
        let Some(session) = self.read(key, note_after)? else {
            return Ok(None);
        };
        if let Some(account) = &session.account {
            let same = db
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM users WHERE id=?1 AND subject=?2 AND session_mark=?3)",
                    super::db::params![account.user, account.subject, account.mark],
                    |row| row.get::<_, bool>(0),
                )
                .map_err(|_| "storage")?;
            if !same {
                let key = key.to_owned();
                db.later(move |kept| kept.run(&[&key, "guests"], &["drop"]).map(drop))?;
                return Err("credentials");
            }
        }
        Ok(Some(session))
    }

    /// The browser session of `secret`: a guest's with values, or a person's.
    /// An ended one of a person is `credentials`.
    pub fn visit(&self, db: &Db, secret: &str) -> Result<Option<Session>, &'static str> {
        self.live(db, &browser(secret), super::SEEN_SECONDS)
    }

    /// The account of a bearer session, and when it ends.
    pub fn bearer(&self, db: &Db, token: &str) -> Result<Option<(i64, i64, i64)>, &'static str> {
        // A token that is not one of these is a named one, or nothing.
        let session = match self.live(db, &bearer(token), 0) {
            Err("credentials") => None,
            other => other?,
        };
        Ok(session.and_then(|session| {
            let user = session.account?.user;
            Some((user, session.expires_ms, session.now_ms))
        }))
    }

    /// Gives the end in milliseconds, by the clock of the store. Call it under
    /// the write lock, so that the mark is the one that the sign-in was checked
    /// against. The session is made once the lock is free: an end of every
    /// session in between changes the mark, so this one never counts.
    pub fn open_bearer(
        &self,
        db: &Db,
        token: &str,
        user: i64,
        seconds: i64,
    ) -> Result<i64, &'static str> {
        let (subject, mark) = marked(db, user)?;
        let now: i64 = db
            .query_row(concat!("SELECT ", super::accounts::now!()), [], |row| {
                row.get(0)
            })
            .map_err(|_| "storage")?;
        let ends = now + seconds * 1000;
        let (key, user, seconds) = (bearer(token), user.to_string(), seconds.to_string());
        db.later(move |kept| {
            let args = ["bearer", &user, &subject, &mark, &seconds];
            kept.run(&[&key], &args).map(drop)
        })?;
        Ok(ends)
    }

    /// As `open_bearer`, for a browser. A guest's values come along.
    #[allow(clippy::too_many_arguments)]
    pub fn open_browser(
        &self,
        db: &Db,
        secret: &str,
        guest: Option<&str>,
        user: i64,
        seconds: i64,
        idle: Option<i64>,
        method: &str,
        passkey: bool,
    ) -> Result<(), &'static str> {
        let (subject, mark) = marked(db, user)?;
        // A key that no secret has stands for no guest.
        let guest = browser(guest.unwrap_or_default());
        let key = browser(secret);
        let args = [
            "open".to_owned(),
            user.to_string(),
            subject,
            mark,
            seconds.to_string(),
            idle.unwrap_or(0).to_string(),
            method.to_owned(),
            if passkey { "1" } else { "0" }.to_owned(),
        ];
        db.later(move |kept| {
            let args: Vec<&str> = args.iter().map(String::as_str).collect();
            kept.run(&[&key, &guest, "guests"], &args).map(drop)
        })
    }

    fn changes(&self, keys: &[&str], args: &[&str]) -> Result<Row, &'static str> {
        self.seen.take();
        self.run(keys, args)
    }

    /// Moves a person's session to a new secret. Gives the seconds it has
    /// left, or nothing when there is none.
    pub fn rotate(
        &self,
        secret: &str,
        next: &str,
        passkey: bool,
    ) -> Result<Option<i64>, &'static str> {
        let mut row = self.changes(
            &[&browser(secret), &browser(next)],
            &["rotate", if passkey { "1" } else { "0" }],
        )?;
        let left: i64 = row.text()?.parse().map_err(|_| "storage")?;
        Ok((left > 0).then_some(left))
    }

    /// A guest's row for a new secret.
    pub fn move_guest(&self, secret: &str, next: &str, seconds: i64) -> Result<(), &'static str> {
        self.run(
            &[&browser(secret), &browser(next), "guests"],
            &["move", &seconds.to_string()],
        )?;
        Ok(())
    }

    /// Whether there was one to remove.
    pub fn drop_browser(&self, secret: &str) -> Result<bool, &'static str> {
        let mut row = self.changes(&[&browser(secret), "guests"], &["drop"])?;
        Ok(row.text()? != "0")
    }

    pub fn drop_bearer(&self, token: &str) -> Result<bool, &'static str> {
        let mut row = self.changes(&[&bearer(token), "guests"], &["drop"])?;
        Ok(row.text()? != "0")
    }

    /// Frees what the sessions of an account hold. They count no more without
    /// this: the mark of the account has changed.
    pub fn forget_user(&self, subject: &str) -> Result<(), &'static str> {
        self.changes(&[&format!("u:{subject}")], &["forgetUser"])?;
        Ok(())
    }

    /// Gives a guest the row that its values hang on, until `end` in seconds.
    pub fn hold(&self, secret: &str, end: i64, most: i64) -> Result<(), &'static str> {
        self.run(
            &[&browser(secret), "guests"],
            &[
                "hold",
                &end.saturating_mul(1000).to_string(),
                &most.to_string(),
            ],
        )?;
        Ok(())
    }

    /// An operation on the values of one browser.
    pub fn values(&self, secret: &str, args: &[&str]) -> Reply {
        let row = self.run(&[&browser(secret)], args)?;
        row.texts()
    }
}
