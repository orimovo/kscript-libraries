//! One-time codes that the provider mails: to sign in, to confirm an address
//! and to change it. Only a digest is stored, and no reply carries a code.
use super::{
    Identity, Life, NO_PASSWORD, QUEUED, RECOVERY_COOLDOWN, Reply, accounts, address, digest,
    is_token, mailer, pad, passkeys, private_directory, revoke, token,
};
use rusqlite::{Connection, OptionalExtension, Transaction, TransactionBehavior, params};
use serde::Deserialize;
use std::{
    path::Path,
    time::{Duration, Instant},
};

/// Codes of one account for one purpose that have not ended, so also the most
/// messages that one mailbox gets in that time.
const MAX_LIVE: i64 = 5;
const NOTICE_SECONDS: i64 = 86_400;
/// How often to look for what a crash left in the outbox.
const TIDY: Duration = Duration::from_secs(600);

/// What a message in the outbox is for. A reset code keeps its own table, so
/// that codes from before an upgrade still work.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(super) enum Purpose {
    Reset,
    SignIn,
    Verify,
    Address,
    /// Tells the old address of a change. It carries no code.
    Notice,
    /// The two links for a lost passkey. They have a table of their own.
    Recover,
    /// Says that only a passkey opens the account. Its code opens nothing.
    PasskeyHint,
    PasskeyAdded,
    PasskeyRemoved,
    PasskeyRecovered,
}

impl Purpose {
    const ALL: [Self; 10] = [
        Self::Reset,
        Self::SignIn,
        Self::Verify,
        Self::Address,
        Self::Notice,
        Self::Recover,
        Self::PasskeyHint,
        Self::PasskeyAdded,
        Self::PasskeyRemoved,
        Self::PasskeyRecovered,
    ];
    /// Messages about an account that carry no link.
    pub const NOTICES: [Self; 4] = [
        Self::Notice,
        Self::PasskeyAdded,
        Self::PasskeyRemoved,
        Self::PasskeyRecovered,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Self::Reset => "reset",
            Self::SignIn => "sign-in",
            Self::Verify => "verify",
            Self::Address => "address",
            Self::Notice => "notice",
            Self::Recover => "recover",
            Self::PasskeyHint => "passkey-hint",
            Self::PasskeyAdded => "passkey-added",
            Self::PasskeyRemoved => "passkey-removed",
            Self::PasskeyRecovered => "passkey-recovered",
        }
    }

    pub fn parse(name: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|purpose| purpose.name() == name)
    }
}

/// `codes` in the configuration: how long each code works, in seconds.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields, default)]
pub struct Lifetimes {
    pub(super) reset: i64,
    sign_in: i64,
    verify: i64,
    address: i64,
}

impl Default for Lifetimes {
    fn default() -> Self {
        Self {
            reset: 900,
            sign_in: 900,
            verify: 3600,
            address: 3600,
        }
    }
}

impl Lifetimes {
    pub(super) fn checked(self) -> Result<Self, &'static str> {
        if [self.reset, self.sign_in, self.verify, self.address]
            .iter()
            .all(|seconds| (300..=3600).contains(seconds))
        {
            Ok(self)
        } else {
            Err("configuration")
        }
    }

    fn of(&self, purpose: Purpose) -> i64 {
        match purpose {
            Purpose::Reset => self.reset,
            Purpose::SignIn => self.sign_in,
            Purpose::Verify => self.verify,
            Purpose::Address => self.address,
            Purpose::PasskeyHint => self.verify,
            _ => NOTICE_SECONDS,
        }
    }
}

/// Removes the unused codes of an account. Gives their messages.
pub(super) fn drop_all(db: &Connection, user: i64) -> Result<Vec<(Purpose, String)>, &'static str> {
    removed(
        db,
        &[
            "DELETE FROM password_resets WHERE user_id=?1 RETURNING 'reset',digest",
            "DELETE FROM codes WHERE user_id=?1 RETURNING purpose,digest",
            "DELETE FROM passkey_recoveries WHERE user_id=?1 RETURNING 'recover',digest",
        ],
        user,
    )
}

/// Runs each deletion with one value. Gives the messages of the codes that went.
pub(super) fn removed(
    db: &Connection,
    deletions: &[&str],
    value: i64,
) -> Result<Vec<(Purpose, String)>, &'static str> {
    let run = || -> rusqlite::Result<Vec<(Purpose, String)>> {
        let mut messages = vec![];
        for sql in deletions {
            let mut statement = db.prepare(sql)?;
            let mut rows = statement.query([value])?;
            while let Some(row) = rows.next()? {
                let key: String = row.get(1)?;
                let purpose = Purpose::parse(&row.get::<_, String>(0)?);
                messages.extend(purpose.map(|purpose| (purpose, key)));
            }
        }
        Ok(messages)
    };
    run().map_err(|_| "storage")
}

/// Number, subject and address of an account.
pub(super) struct Owner(i64, String, String);

struct Issue<'a> {
    user: i64,
    subject: &'a str,
    purpose: Purpose,
    /// Where the code goes. It works only while this is right.
    to: &'a str,
    /// The browser that may redeem it, or empty for any.
    bound: &'a str,
    /// Another account has the new address: do everything but send the code.
    taken: bool,
    /// The address to tell about the change.
    tell: Option<&'a str>,
}

/// Every reason not to send anything ends in the same empty answer.
fn issue(
    tx: Transaction<'_>,
    dir: &Path,
    mail: Option<&mailer::Mail>,
    lifetimes: &Lifetimes,
    request: &Issue<'_>,
) -> Reply {
    let name = request.purpose.name();
    // A browser waits a minute between its codes. Another browser gets its
    // own, so nobody can cancel a link by asking for the same address. A code
    // that was replaced still counts, because its message went out.
    let allowed: bool = tx
        .query_row(
            "SELECT NOT EXISTS(SELECT 1 FROM codes WHERE user_id=?1 AND purpose=?2 AND bound=?3
                               AND created_at>unixepoch()-?4 AND created_at<=unixepoch())
             AND (SELECT count(*) FROM codes WHERE user_id=?1 AND purpose=?2
                  AND expires_at>unixepoch() AND created_at<=unixepoch())<?5",
            params![
                request.user,
                name,
                request.bound,
                RECOVERY_COOLDOWN,
                MAX_LIVE
            ],
            |row| row.get(0),
        )
        .map_err(|_| "storage")?;
    if !allowed {
        return Ok(vec![]);
    }
    // No browser is bound to this mark, so nobody can redeem the old code.
    let previous: Option<String> = tx
        .query_row(
            "UPDATE codes SET bound='replaced '||digest
             WHERE user_id=?1 AND purpose=?2 AND bound=?3 RETURNING digest",
            params![request.user, name, request.bound],
            |row| row.get(0),
        )
        .optional()
        .map_err(|_| "storage")?;
    let code = token()?;
    let key = digest(&code);
    let now: i64 = tx
        .query_row(
            "INSERT INTO codes(digest,user_id,purpose,address,bound,created_at,expires_at)
             VALUES(?1,?2,?3,?4,?5,unixepoch(),unixepoch()+?6)
             RETURNING created_at",
            params![
                key,
                request.user,
                name,
                request.to,
                request.bound,
                lifetimes.of(request.purpose)
            ],
            |row| row.get(0),
        )
        .map_err(|_| "storage")?;
    let compose = |purpose, to, carries| {
        let seconds = lifetimes.of(purpose);
        mailer::compose(mail, purpose, to, carries, now, seconds)
    };
    let mut messages = vec![];
    if let Some(old) = request.tell {
        // One notice at a time for each account. It names the account, not a code.
        let notice = mailer::notice_key(request.subject);
        mailer::remove(Some(dir), &[(Purpose::Notice, notice.clone())]);
        messages.push((
            (Purpose::Notice, notice),
            compose(Purpose::Notice, old, request.subject),
        ));
    }
    if !request.taken {
        messages.push((
            (request.purpose, key),
            compose(request.purpose, request.to, code.as_str()),
        ));
    }
    let sent = messages
        .iter()
        .all(|((purpose, key), text)| mailer::publish(dir, *purpose, key, text).is_ok());
    let written: Vec<_> = messages.into_iter().map(|(file, _)| file).collect();
    if !sent {
        // Keep a previous code. The answer must not say that the account exists.
        mailer::remove(Some(dir), &written);
        return Ok(vec![]);
    }
    if tx.commit().is_err() {
        mailer::remove(Some(dir), &written);
        return Err("storage");
    }
    let previous: Vec<_> = previous
        .map(|key| (request.purpose, key))
        .into_iter()
        .collect();
    mailer::remove(Some(dir), &previous);
    mailer::wake(mail);
    Ok(vec![])
}

/// Spends a code. Gives its account and the address it was mailed to. The
/// caller's transaction keeps the code when a later check fails.
fn take(
    db: &Connection,
    purpose: Purpose,
    code: &str,
    bound: &str,
) -> Result<(i64, String), &'static str> {
    db.query_row(
        "DELETE FROM codes WHERE digest=?1 AND purpose=?2 AND bound=?3
         AND expires_at>unixepoch() AND created_at<=unixepoch() RETURNING user_id,address",
        params![digest(code), purpose.name(), bound],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
    .optional()
    .map_err(|_| "storage")?
    .ok_or("credentials")
}

/// A write fails only for an address with an account, for example on a full
/// disk. Nobody must see that.
pub(super) fn unseen(reply: Reply) -> Reply {
    match reply {
        Err("storage") => Ok(vec![]),
        other => other,
    }
}

/// The code proves an address only while the account still has it.
fn unchanged(db: &Connection, user: i64, address: &str) -> Result<(), &'static str> {
    let same: bool = db
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM users WHERE id=?1 AND address=?2)",
            params![user, address],
            |row| row.get(0),
        )
        .map_err(|_| "storage")?;
    if same { Ok(()) } else { Err("credentials") }
}

impl Identity {
    pub(super) fn sweep(&mut self) -> Result<(), &'static str> {
        let dir = self.outbox.as_deref().ok_or("denied")?;
        private_directory(dir)?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        let expired = removed(
            &tx,
            &[
                "DELETE FROM password_resets WHERE user_id IN
                 (SELECT user_id FROM password_resets WHERE expires_at<=unixepoch() LIMIT ?1)
                 RETURNING 'reset',digest",
                "DELETE FROM codes WHERE digest IN
                 (SELECT digest FROM codes WHERE expires_at<=unixepoch() LIMIT ?1)
                 RETURNING purpose,digest",
                "DELETE FROM passkey_recoveries WHERE user_id IN
                 (SELECT user_id FROM passkey_recoveries WHERE expires_at<=unixepoch() LIMIT ?1)
                 RETURNING 'recover',digest",
            ],
            128,
        )?;
        mailer::remove(Some(dir), &expired);
        tx.commit().map_err(|_| "storage")?;
        if self.tidied.is_none_or(|at| at.elapsed() > TIDY) {
            mailer::tidy(dir);
            self.tidied = Some(Instant::now());
        }
        Ok(())
    }

    pub(super) fn request_code(&mut self, secret: &str, purpose: &str, args: &[String]) -> Reply {
        // The link in the message comes from the configuration alone.
        if self.mail.is_none() {
            return Err("denied");
        }
        match (purpose, args) {
            ("signIn", [email]) => {
                let email = address(email)?;
                self.sweep()?;
                self.padded(|auth| unseen(auth.mail_sign_in(secret, &email)))
            }
            ("verify", []) => {
                self.sweep()?;
                self.padded(|auth| auth.mail_verification(secret))
            }
            ("address", [email, password]) => {
                let email = address(email)?;
                let who = self.confirm(secret, password)?;
                self.sweep()?;
                self.padded(|auth| auth.mail_new_address(secret, &who, &email))
            }
            _ => Err("operation"),
        }
    }

    /// Unknown, throttled and taken addresses take as long as the others.
    pub(super) fn padded(&mut self, work: impl FnOnce(&mut Self) -> Reply) -> Reply {
        let start = Instant::now();
        let result = work(self);
        pad(start, QUEUED);
        result
    }

    /// The owner of an account that only a passkey opens. Without an address if
    /// it is not confirmed, because a stranger's mailbox gets no mail about it.
    pub(super) fn passkey_owner(&self, email: &str) -> Result<Option<Owner>, &'static str> {
        let found: Option<(Owner, bool)> = self
            .db
            .query_row(
                "SELECT id,subject,address,verified_at IS NOT NULL FROM users WHERE address=?1",
                [email],
                |row| Ok((Owner(row.get(0)?, row.get(1)?, row.get(2)?), row.get(3)?)),
            )
            .optional()
            .map_err(|_| "storage")?;
        let Some((mut owner, confirmed)) = found else {
            return Ok(None);
        };
        if !passkeys::only(&self.db, owner.0)? {
            return Ok(None);
        }
        if !confirmed {
            owner.2.clear();
        }
        Ok(Some(owner))
    }

    /// In place of a link that signs in: where to go with a lost passkey.
    pub(super) fn mail_hint(&mut self, secret: &str, owner: &Owner) -> Reply {
        let Owner(user, subject, to) = owner;
        let dir = self.outbox.as_deref().ok_or("denied")?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        self.guests.require(&tx, secret)?;
        if to.is_empty() || self.mail.is_none() || self.passkeys.is_none() {
            return Ok(vec![]);
        }
        let request = Issue {
            user: *user,
            subject,
            purpose: Purpose::PasskeyHint,
            to,
            bound: &digest(secret),
            taken: false,
            tell: None,
        };
        issue(tx, dir, self.mail.as_ref(), &self.codes, &request)
    }

    fn mail_sign_in(&mut self, secret: &str, email: &str) -> Reply {
        if let Some(owner) = self.passkey_owner(email)? {
            return self.mail_hint(secret, &owner);
        }
        let dir = self.outbox.as_deref().ok_or("denied")?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        self.guests.require(&tx, secret)?;
        let account: Option<(i64, String, String)> = tx
            .query_row(
                "SELECT id,subject,address FROM users WHERE address=?1",
                [email],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .optional()
            .map_err(|_| "storage")?;
        let Some((user, subject, stored)) = account else {
            return Ok(vec![]);
        };
        let request = Issue {
            user,
            subject: &subject,
            purpose: Purpose::SignIn,
            to: &stored,
            bound: &digest(secret),
            taken: false,
            tell: None,
        };
        issue(tx, dir, self.mail.as_ref(), &self.codes, &request)
    }

    fn mail_verification(&mut self, secret: &str) -> Reply {
        let dir = self.outbox.as_deref().ok_or("denied")?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        let user = accounts::signed_in(&tx, secret)?;
        let (subject, stored, done): (String, String, bool) = tx
            .query_row(
                "SELECT subject,address,verified_at IS NOT NULL FROM users WHERE id=?1",
                [user],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .map_err(|_| "storage")?;
        if done {
            return Ok(vec![]);
        }
        let request = Issue {
            user,
            subject: &subject,
            purpose: Purpose::Verify,
            to: &stored,
            bound: "",
            taken: false,
            tell: None,
        };
        issue(tx, dir, self.mail.as_ref(), &self.codes, &request)
    }

    fn mail_new_address(&mut self, secret: &str, who: &accounts::Confirmed, email: &str) -> Reply {
        let dir = self.outbox.as_deref().ok_or("denied")?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        who.check(&tx, secret)?;
        let (subject, taken): (String, bool) = tx
            .query_row(
                "SELECT subject,EXISTS(SELECT 1 FROM users WHERE address=?2 AND id<>?1)
                 FROM users WHERE id=?1",
                params![who.user, email],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .map_err(|_| "storage")?;
        let request = Issue {
            user: who.user,
            subject: &subject,
            purpose: Purpose::Address,
            to: email,
            bound: "",
            taken,
            tell: Some(&who.address),
        };
        issue(tx, dir, self.mail.as_ref(), &self.codes, &request)
    }

    pub(super) fn redeem_code(
        &mut self,
        secret: &str,
        purpose: &str,
        code: &str,
        args: &[String],
    ) -> Reply {
        if !is_token(code) {
            return Err("credentials");
        }
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| "storage")?;
        let (values, messages) = match (purpose, args) {
            ("signIn", life) => {
                let life = Life::read(life)?;
                self.guests.spend(&tx, secret)?;
                let (user, address) = take(&tx, Purpose::SignIn, code, &digest(secret))?;
                unchanged(&tx, user, &address)?;
                if passkeys::only(&tx, user)? {
                    return Err("credentials");
                }
                let messages = first_proof(&tx, user)?;
                accounts::mark_verified(&tx, user)?;
                (
                    accounts::open_browser(&tx, Some(secret), user, &life, "code")?,
                    messages,
                )
            }
            ("verify", []) => {
                // Somebody may have signed up with the address of a stranger.
                // That person's click elsewhere must not vouch for the account.
                let user = accounts::signed_in(&tx, secret)?;
                let (owner, address) = take(&tx, Purpose::Verify, code, "")?;
                if owner != user {
                    return Err("credentials");
                }
                unchanged(&tx, user, &address)?;
                accounts::mark_verified(&tx, user)?;
                (vec![], vec![])
            }
            ("address", []) => {
                let user = accounts::signed_in(&tx, secret)?;
                let (owner, address) = take(&tx, Purpose::Address, code, "")?;
                if owner != user {
                    return Err("credentials");
                }
                (vec![], accounts::set_address(&tx, user, &address, true)?)
            }
            _ => return Err("operation"),
        };
        tx.commit().map_err(|_| "storage")?;
        mailer::remove(self.outbox.as_deref(), &messages);
        Ok(values)
    }
}

/// Anyone can make an account with somebody else's address and wait for the
/// owner to sign in by mail. So the first mailed code of an address that was
/// never confirmed ends every other way in: sessions, tokens, codes, passkeys
/// and the password.
fn first_proof(db: &Connection, user: i64) -> Result<Vec<(Purpose, String)>, &'static str> {
    passkeys::drop_unproven(db, user)?;
    let changed = db
        .execute(
            "UPDATE users SET password_hash=?2 WHERE id=?1 AND verified_at IS NULL",
            params![user, NO_PASSWORD],
        )
        .map_err(|_| "storage")?;
    if changed == 1 {
        return revoke(db, user, true);
    }
    removed(
        db,
        &["DELETE FROM codes WHERE user_id=?1 AND purpose='sign-in' RETURNING purpose,digest"],
        user,
    )
}
