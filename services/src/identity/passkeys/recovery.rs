//! The way back into an account whose only passkey is lost: a mailed link that
//! works after a wait. A stolen mailbox alone does not open the account at
//! once, and the owner stops it with a click or by signing in.
use super::{
    Identity, NAME, Purpose, Reply, Use, address, checked_name, digest, insert, is_token, mailer,
    seconds, token,
};
use crate::identity::{NO_PASSWORD, accounts, codes, revoke};
use crate::identity::db::{Db, OptionalExtension, params};

/// How long the link works once the wait is over.
const OPEN_SECONDS: i64 = 86_400;
/// What the cookie of the browser gets on top, so that it outlives the link.
const SPARE_SECONDS: i64 = 3600;

/// A question that somebody stopped keeps its row, so that the next one has to
/// wait. Only the browser that stopped it can ask at once: it had the mail, and
/// a stranger who always asks first could keep the owner out for ever otherwise.
/// Nothing matches this mark.
const STOPPED: &str = "stopped ";

macro_rules! waiting {
    () => {
        "expires_at>unixepoch() AND created_at<=unixepoch()"
    };
}

/// Ends a question that waits. Gives its mail, which may not be sent yet.
pub(super) fn cancel(db: &Db, user: i64) -> Result<Vec<(Purpose, String)>, &'static str> {
    codes::removed(
        db,
        &[
            "DELETE FROM passkey_recoveries WHERE user_id=?1 AND digest NOT LIKE 'stopped %'
           RETURNING 'recover',digest",
        ],
        user,
    )
}

/// The account of a link and the seconds until it works, in the browser that
/// asked and for an account that is still the same.
fn find(db: &Db, secret: &str, code: &str) -> Result<(i64, i64), &'static str> {
    if !is_token(code) {
        return Err("missing");
    }
    db.query_row(
        concat!(
            "SELECT r.user_id,greatest(0,r.opens_at-unixepoch()) FROM passkey_recoveries r
             JOIN users u ON u.id=r.user_id
             WHERE r.digest=?1 AND r.bound=?2 AND u.password_hash=?3 AND u.verified_at IS NOT NULL
             AND r.",
            "expires_at>unixepoch() AND r.created_at<=unixepoch()"
        ),
        params![digest(code), digest(secret), NO_PASSWORD],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )
    .optional()
    .map_err(|_| "storage")?
    .ok_or("missing")
}

/// The account of a link that works now.
pub(super) fn open(db: &Db, secret: &str, code: &str) -> Result<i64, &'static str> {
    match find(db, secret, code) {
        Ok((user, 0)) => Ok(user),
        Ok(_) | Err("missing") => Err("credentials"),
        Err(other) => Err(other),
    }
}

impl Identity {
    pub(super) fn recovery_wait(&self, secret: &str, code: &str) -> Reply {
        self.guests.require(&self.db, secret)?;
        Ok(vec![find(&self.db, secret, code)?.1.to_string()])
    }

    /// The answer is the same for every address: a guest's session that lasts
    /// until the link has ended. The one that asked usually lasts for minutes.
    pub(super) fn ask_recovery(&mut self, secret: &str, email: &str) -> Reply {
        let wait = self.passkeys()?.wait;
        if self.mail.is_none() {
            return Err("denied");
        }
        let email = address(email)?;
        self.sweep()?;
        self.guests.require(&self.db, secret)?;
        let life = wait + OPEN_SECONDS + SPARE_SECONDS;
        let (next, life) = self.guests.begin(&[life.to_string()])?;
        // What the guest kept comes along.
        match self.db.kept() {
            Some(kept) => kept.move_guest(secret, &next, life)?,
            None => {
                self.db
                    .execute(
                        "UPDATE browsers SET digest=?1,expires_at=unixepoch('subsec')+?3
                         WHERE digest=?2 AND user_id IS NULL",
                        params![digest(&next), digest(secret), life],
                    )
                    .map_err(|_| "storage")?;
            }
        }
        self.padded(|auth| codes::unseen(auth.start_recovery(secret, &next, &email, wait)))?;
        Ok(vec![next, life.to_string()])
    }

    /// `before` is the session that the browser asked with, `secret` its new one.
    fn start_recovery(&mut self, before: &str, secret: &str, email: &str, wait: i64) -> Reply {
        let dir = self.outbox.clone().ok_or("denied")?;
        let tx = self
            .db
            .write()
            .map_err(|_| "storage")?;
        let found: Option<(i64, String, bool, bool, bool)> = tx
            .query_row(
                concat!(
                    "SELECT u.id,u.address,u.password_hash=?2,
                        u.verified_at IS NOT NULL AND EXISTS(SELECT 1 FROM passkeys WHERE user_id=u.id),
                        NOT EXISTS(SELECT 1 FROM passkey_recoveries WHERE user_id=u.id AND ",
                    waiting!(),
                    " AND NOT (digest LIKE 'stopped %' AND bound=?3)) FROM users u WHERE u.address=?1"
                ),
                params![email, NO_PASSWORD, digest(before)],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)),
            )
            .optional()
            .map_err(|_| "storage")?;
        let (user, to) = match found {
            // This one has a password, so the way back is the usual one.
            Some((_, _, false, ..)) => {
                drop(tx);
                return self.mail_reset(Some(secret), email);
            }
            // A mailed link opens this one at once: nobody confirmed its
            // address, or it has no passkey either.
            Some((_, _, true, false, _)) => {
                drop(tx);
                return self.mail_sign_in(secret, email);
            }
            Some((user, to, true, true, true)) => (user, to),
            _ => return Ok(vec![]),
        };
        let (code, stop) = (token()?, token()?);
        let key = digest(&code);
        tx.execute(
            "INSERT INTO passkey_recoveries(user_id,digest,stop,bound,created_at,opens_at,expires_at)
             VALUES(?1,?2,?3,?4,unixepoch(),unixepoch()+?5,unixepoch()+?6)
             ON CONFLICT(user_id) DO UPDATE SET digest=excluded.digest,stop=excluded.stop,
                bound=excluded.bound,created_at=excluded.created_at,opens_at=excluded.opens_at,
                expires_at=excluded.expires_at",
            params![user, key, digest(&stop), digest(secret), wait, wait + OPEN_SECONDS],
        )
        .map_err(|_| "storage")?;
        let text = mailer::compose_recovery(
            self.mail.as_ref(),
            &to,
            (&code, &stop),
            seconds()?,
            wait + OPEN_SECONDS,
        );
        let file = [(Purpose::Recover, key)];
        if mailer::publish(&dir, Purpose::Recover, &file[0].1, &text).is_err() {
            return Ok(vec![]);
        }
        if tx.commit().is_err() {
            mailer::remove(Some(&dir), &file);
            return Err("storage");
        }
        mailer::wake(self.mail.as_ref());
        Ok(vec![])
    }

    /// "This was not me", from any browser. No other one can ask again until the
    /// stopped one would have ended.
    pub(super) fn stop_recovery(&mut self, secret: &str, code: &str) -> Reply {
        self.visit(secret)?;
        if !is_token(code) {
            return Err("credentials");
        }
        self.change(|tx| {
            let stopped: Option<String> = tx
                .query_row(
                    concat!(
                        "SELECT digest FROM passkey_recoveries WHERE stop=?1 AND ",
                        waiting!()
                    ),
                    [digest(code)],
                    |row| row.get(0),
                )
                .optional()
                .map_err(|_| "storage")?;
            let key = stopped.ok_or("credentials")?;
            tx.execute(
                "UPDATE passkey_recoveries SET digest=?2||digest,stop=?2||stop,bound=?3
                 WHERE digest=?1",
                [key.as_str(), STOPPED, &digest(secret)],
            )
            .map_err(|_| "storage")?;
            Ok((vec![], vec![(Purpose::Recover, key)]))
        })
    }

    /// A new passkey through the link. Everybody who was signed in is out, and
    /// the person signs in with the new one.
    pub(super) fn recover(&mut self, secret: &str, code: &str, answer: &str, name: &str) -> Reply {
        let name = if name.is_empty() {
            NAME
        } else {
            checked_name(name)?
        };
        self.guests.require(&self.db, secret)?;
        let user = open(&self.db, secret, code)?;
        let account = super::subject(&self.db, user)?;
        let (new, _) = self.made(Use::Recover, secret, &account, answer)?;
        let guests = self.guests.clone();
        self.told(Purpose::PasskeyRecovered, user, |tx| {
            // Another worker may have ended it since.
            if open(tx, secret, code)? != user {
                return Err("owner");
            }
            guests.spend(tx, secret)?;
            accounts::drop_browser(tx, secret)?;
            insert(tx, user, &new, name, false)?;
            revoke(tx, user, true)
        })
    }
}
