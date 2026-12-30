//! A sign-in at an OpenID Connect provider that ends in the same session as any
//! other, with `"accounts": true` in the `oidc` settings. An account is found by
//! the provider and its subject, never by the address:
//!
//! - A signed-in person connects the provider, with the proof that a new passkey
//!   asks for.
//! - Somebody the store does not know gets an account only when the provider
//!   says that the address is verified, and no account has it.
//! - A provider's notice of a deleted account ends the sessions and the link and
//!   keeps the account. The last way into an account cannot be removed.
use super::{
    Identity, Life, NO_PASSWORD, Purpose, Reply, accounts, address,
    db::{Db, OptionalExtension, params},
    digest, is_token, proof, revoke,
};
use crate::oidc::{Callback, Oidc, Person};

/// The account that is connected to this person of the provider.
fn linked(db: &Db, issuer: &str, subject: &str) -> Result<Option<i64>, &'static str> {
    db.query_row(
        "SELECT user_id FROM outside_links WHERE issuer=?1 AND subject=?2",
        [issuer, subject],
        |row| row.get(0),
    )
    .optional()
    .map_err(|_| "storage")
}

fn link(db: &Db, user: i64, issuer: &str, subject: &str) -> Result<bool, &'static str> {
    let now: i64 = db
        .query_row(concat!("SELECT ", accounts::now!()), [], |row| row.get(0))
        .map_err(|_| "storage")?;
    // One per provider for each account, and one account for each of its people.
    db.execute(
        "INSERT INTO outside_links(user_id,issuer,subject,created_at) VALUES(?1,?2,?3,?4)
         ON CONFLICT DO NOTHING",
        params![user, issuer, subject, now],
    )
    .map_err(|_| "storage")?;
    Ok(linked(db, issuer, subject)? == Some(user))
}

/// Ends what the person of a provider has here: the sessions and named tokens of
/// the connected account, and with `unlink` the connection. The account stays.
pub(crate) fn ended(
    db: &Db,
    issuer: &str,
    subject: &str,
    unlink: bool,
) -> Result<(), &'static str> {
    let Some(user) = linked(db, issuer, subject)? else {
        return Ok(());
    };
    // Their messages are dead with their codes, and go by themselves.
    revoke(db, user, true)?;
    if unlink {
        db.execute(
            "DELETE FROM outside_links WHERE issuer=?1 AND subject=?2",
            [issuer, subject],
        )
        .map_err(|_| "storage")?;
    }
    Ok(())
}

fn words(words: &[&str]) -> Vec<String> {
    words.iter().map(|word| (*word).to_owned()).collect()
}

impl Identity {
    pub fn outside(&mut self, oidc: &mut Oidc, fields: &[String]) -> Reply {
        if !oidc.accounts() {
            return Err("denied");
        }
        self.fresh(match fields {
            [op, _, _, _, _, browser, ..] if op == "oidc.signIn" => Some(browser),
            [_, browser, ..] => Some(browser),
            _ => None,
        });
        match fields {
            [op, login, state, code, error, browser, ttl, idle] if op == "oidc.signIn" => {
                let life = [ttl.clone(), idle.clone(), "v2".to_owned()];
                let life = Life::read(&life, self.sessions)?;
                match oidc.callback(&self.db, login, state, code, error)? {
                    Callback::Done(reply) => Ok(reply),
                    Callback::Person(person) => match person.connect.clone() {
                        Some(asked) => self.connected(oidc, &asked, browser, person),
                        None => self.signed_in_outside(oidc, browser, &life, person),
                    },
                }
            }
            [op, browser, submitted, password, return_to] if op == "oidc.connect" => {
                proof(browser, submitted)?;
                let who = self.confirm(browser, password)?;
                self.change(|tx| {
                    who.check(tx, browser)?;
                    Ok((vec![], vec![]))
                })?;
                oidc.begin_connect(&self.db, return_to, (who.user, &digest(browser)))
            }
            [op, browser] if op == "oidc.links" => {
                let user = accounts::signed_in(&self.db, browser)?;
                let rows = self
                    .db
                    .query(
                        "SELECT issuer,created_at FROM outside_links WHERE user_id=?1
                         ORDER BY issuer",
                        [user],
                    )
                    .map_err(|_| "storage")?;
                let mut values = vec![];
                for row in &rows {
                    values.push(row.get(0).map_err(|_| "storage")?);
                    let at: i64 = row.get(1).map_err(|_| "storage")?;
                    values.push(at.to_string());
                }
                Ok(values)
            }
            [op, browser, submitted, password] if op == "oidc.disconnect" => {
                proof(browser, submitted)?;
                let who = self.confirm(browser, password)?;
                self.change(|tx| {
                    who.check(tx, browser)?;
                    // A password or a passkey has to be left to get in with.
                    let other: bool = tx
                        .query_row(
                            "SELECT EXISTS(SELECT 1 FROM users u WHERE u.id=?1 AND
                             (u.password_hash<>?2 OR
                              EXISTS(SELECT 1 FROM passkeys WHERE user_id=u.id)))",
                            params![who.user, NO_PASSWORD],
                            |row| row.get(0),
                        )
                        .map_err(|_| "storage")?;
                    if !other {
                        return Err("input");
                    }
                    tx.execute("DELETE FROM outside_links WHERE user_id=?1", [who.user])
                        .map_err(|_| "storage")?;
                    Ok((vec![], vec![]))
                })
            }
            _ => Err("operation"),
        }
    }

    /// The return of a person who asked to connect the provider. It counts only
    /// in the session that asked, while that one lasts.
    fn connected(
        &mut self,
        oidc: &Oidc,
        (user, session): &(i64, String),
        browser: &str,
        person: Person,
    ) -> Reply {
        let failed = words(&["failed", &person.return_to, "callback"]);
        if !is_token(browser) || &digest(browser) != session {
            return Ok(failed);
        }
        // The provider took a while to answer: a sign-out meanwhile is seen
        // only by asking Redis again, before the lock.
        self.fresh(Some(browser));
        let issuer = oidc.issuer().to_owned();
        let done = self.told(Purpose::OutsideAdded, *user, |tx| {
            if accounts::signed_in(tx, browser)? != *user {
                return Err("credentials");
            }
            if !link(tx, *user, &issuer, &person.subject)? {
                return Err("duplicate");
            }
            Ok(vec![])
        });
        match done {
            Ok(_) => Ok(words(&["connected", &person.return_to])),
            Err("credentials") => Ok(failed),
            Err("duplicate") => Ok(words(&["taken", &person.return_to])),
            Err(error) => Err(error),
        }
    }

    fn signed_in_outside(
        &mut self,
        oidc: &Oidc,
        browser: &str,
        life: &Life,
        person: Person,
    ) -> Reply {
        let issuer = oidc.issuer().to_owned();
        let guests = self.guests.clone();
        self.change(|tx| {
            let refused = |word: &str| Ok((words(&[word, &person.return_to]), vec![]));
            // The account may have been deleted while the code was exchanged.
            if oidc.purged(tx, &person.subject)? {
                return Ok((words(&["failed", &person.return_to, "removed"]), vec![]));
            }
            let user = match linked(tx, &issuer, &person.subject)? {
                Some(user) => user,
                None => {
                    // An address that the provider does not vouch for says
                    // nothing, also not whether an account has it.
                    if !person.verified {
                        return refused("refused");
                    }
                    let Ok(email) = address(&person.email) else {
                        return refused("refused");
                    };
                    let profile = accounts::Profile::named(&person.name);
                    let Some(made) = accounts::insert(tx, &email, NO_PASSWORD, &profile)? else {
                        return refused("exists");
                    };
                    let user: i64 = made[0].parse().map_err(|_| "storage")?;
                    accounts::mark_verified(tx, user)?;
                    link(tx, user, &issuer, &person.subject)?;
                    user
                }
            };
            // Whatever this browser held before ends with it. What a guest kept
            // comes along.
            let guest = guests.live(tx, browser)?;
            if guest {
                guests.spend(tx, browser)?;
            } else {
                accounts::drop_browser(tx, browser)?;
            }
            let guest = guest.then_some(browser);
            let opened = accounts::open_browser(tx, guest, user, life, "outside")?;
            let mut reply = words(&["signed_in", &person.return_to]);
            reply.extend(opened);
            Ok((reply, vec![]))
        })
    }
}
