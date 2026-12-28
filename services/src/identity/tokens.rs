//! Named tokens for programs. A person makes them, sees when each was used
//! last, and takes one back without touching the others.
use super::db::{self, Db, OptionalExtension, params};
use super::{Identity, Reply, accounts, bound, digest, is_token, token};
use serde::Deserialize;

const MAX_LIVE: i64 = 50;
const MAX_NAME: usize = 64;
/// Ten years. Leave the time out for a token without an end.
const MAX_SECONDS: i64 = 315_360_000;
/// How long the list shows a token that ended by itself.
const SHOWN_MS: i64 = 7 * 86_400_000;
/// How often the last use is written down.
const USED_MS: i64 = 60_000;

/// `tokens` in the configuration.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct TokenLimits {
    max_seconds: i64,
}

impl TokenLimits {
    pub(super) fn check(&self) -> Result<(), &'static str> {
        if (1..=MAX_SECONDS).contains(&self.max_seconds) {
            Ok(())
        } else {
            Err("configuration")
        }
    }
}

macro_rules! unended {
    () => {
        concat!("(expires_at IS NULL OR expires_at>", accounts::now!(), ")")
    };
}

struct Wanted {
    name: String,
    seconds: Option<i64>,
}

fn insert(db: &Db, user: i64, wanted: &Wanted) -> Reply {
    // Only a few that ended stay, however many somebody makes and lets end.
    db.execute(
        concat!(
            "DELETE FROM tokens WHERE user_id=?1 AND NOT ",
            unended!(),
            " AND (expires_at<=",
            accounts::now!(),
            "-?2 OR id NOT IN (SELECT id FROM tokens WHERE user_id=?1 AND NOT ",
            unended!(),
            " ORDER BY expires_at DESC,id DESC LIMIT ?3))"
        ),
        params![user, SHOWN_MS, MAX_LIVE],
    )
    .map_err(|_| "storage")?;
    let secret = token()?;
    let made: Option<(i64, Option<i64>)> = db
        .query_row(
            concat!(
                "INSERT INTO tokens(digest,user_id,name,created_at,expires_at)
                 SELECT ?1,?2,?3,",
                accounts::now!(),
                ",",
                accounts::now!(),
                "+?4*1000 WHERE (SELECT count(*) FROM tokens WHERE user_id=?2 AND ",
                unended!(),
                ")<?5 RETURNING id,expires_at"
            ),
            params![digest(&secret), user, wanted.name, wanted.seconds, MAX_LIVE],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
        .map_err(|_| "storage")?;
    let (id, end) = made.ok_or("full")?;
    Ok(vec![id.to_string(), secret, text(end)])
}

fn text(value: Option<i64>) -> String {
    value.map_or(String::new(), |n| n.to_string())
}

/// Six fields for each token. Never the token or its digest.
pub(super) fn list(db: &Db, user: i64) -> Reply {
    let run = || -> db::Result<Vec<String>> {
        let rows = db.query(
            concat!(
                "SELECT id,name,created_at,last_used_at,expires_at,NOT ",
                unended!(),
                " FROM tokens WHERE user_id=?1 AND (expires_at IS NULL OR expires_at>",
                accounts::now!(),
                "-?2) ORDER BY id"
            ),
            [user, SHOWN_MS],
        )?;
        let mut values = vec![];
        for row in &rows {
            values.extend([
                row.get::<_, i64>(0)?.to_string(),
                row.get(1)?,
                row.get::<_, i64>(2)?.to_string(),
                text(row.get(3)?),
                text(row.get(4)?),
                row.get::<_, u8>(5)?.to_string(),
            ]);
        }
        Ok(values)
    };
    run().map_err(|_| "storage")
}

/// A token of someone else gives the same answer as one that never was.
pub(super) fn revoke(db: &Db, user: i64, id: &str) -> Result<(), &'static str> {
    let changed = db
        .execute(
            "DELETE FROM tokens WHERE id=?1 AND user_id=?2",
            [bound(id, 1, i64::MAX)?, user],
        )
        .map_err(|_| "storage")?;
    if changed == 0 { Err("missing") } else { Ok(()) }
}

impl Identity {
    /// The name and the end of a new token, within the operator's limit.
    fn wanted(&self, name: &str, seconds: &str) -> Result<Wanted, &'static str> {
        if name.trim().is_empty()
            || name.chars().count() > MAX_NAME
            || name.chars().any(char::is_control)
        {
            return Err("input");
        }
        let seconds = match seconds {
            "" => None,
            seconds => Some(bound(seconds, 1, MAX_SECONDS)?),
        };
        let most = self.tokens.as_ref().map(|limits| limits.max_seconds);
        Ok(Wanted {
            name: name.to_owned(),
            seconds: seconds.into_iter().chain(most).min(),
        })
    }

    pub(super) fn token_call(&mut self, op: &str, args: &[String]) -> Reply {
        match (op, args) {
            ("auth.token.login", [email, password, name, seconds]) => {
                let wanted = self.wanted(name, seconds)?;
                self.by_password(email, password, None, |tx, user| insert(tx, user, &wanted))
            }
            ("auth.token.list", [secret]) => list(&self.db, accounts::signed_in(&self.db, secret)?),
            ("auth.lifetime", [token]) => self.token_life(token),
            _ => Err("operation"),
        }
    }

    /// A cookie alone must not become a token that outlives it.
    pub(super) fn create_token(&mut self, secret: &str, args: &[String]) -> Reply {
        let [name, password, seconds] = args else {
            return Err("operation");
        };
        let wanted = self.wanted(name, seconds)?;
        let who = self.confirm(secret, password)?;
        self.change(|tx| {
            who.check(tx, secret)?;
            Ok((insert(tx, who.user, &wanted)?, vec![]))
        })
    }

    pub(super) fn revoke_token(&mut self, secret: &str, id: &str) -> Reply {
        self.change(|tx| {
            revoke(tx, accounts::signed_in(tx, secret)?, id)?;
            Ok((vec![], vec![]))
        })
    }

    /// The account of a bearer credential: a login, or a named token.
    pub(super) fn user(&self, token: &str) -> Reply {
        if !is_token(token) {
            return Err("missing");
        }
        if let Some(kept) = self.db.kept()
            && let Some((user, _, _)) = kept.bearer(&self.db, token)?
        {
            return accounts::find(&self.db, user);
        }
        const OF_TOKEN: &str = concat!(
            "SELECT ",
            accounts::columns!(),
            ",s.token,s.stale FROM (
                    SELECT user_id,NULL AS token,FALSE AS stale FROM sessions
                    WHERE digest=?1 AND expires_at>unixepoch('subsec')
                    UNION ALL
                    SELECT user_id,id,coalesce(last_used_at<=",
            accounts::now!(),
            "-?2,TRUE) FROM tokens WHERE digest=?1 AND ",
            unended!(),
            ") s JOIN users u ON u.id=s.user_id"
        );
        let (values, used): (Vec<String>, Option<i64>) = self
            .db
            .query_row(OF_TOKEN, params![digest(token), USED_MS], |row| {
                let stale: bool = row.get(9)?;
                Ok((
                    accounts::record(row, 0)?,
                    row.get::<_, Option<i64>>(8)?.filter(|_| stale),
                ))
            })
            .optional()
            .map_err(|_| "storage")?
            .ok_or("missing")?;
        if let Some(id) = used {
            // The list can be a little behind. A request must not fail for it.
            let _ = self.db.execute(
                concat!(
                    "UPDATE tokens SET last_used_at=",
                    accounts::now!(),
                    " WHERE id=?1"
                ),
                [id],
            );
        }
        Ok(values)
    }

    /// Ends the credential that is presented, whichever kind it is.
    pub(super) fn logout(&self, token: &str) -> Reply {
        let mut changed = 0;
        if let Some(kept) = self.db.kept() {
            changed += usize::from(kept.drop_bearer(token)?);
        }
        for sql in [
            "DELETE FROM sessions WHERE digest=?1 AND expires_at>unixepoch('subsec')",
            concat!("DELETE FROM tokens WHERE digest=?1 AND ", unended!()),
        ] {
            changed += self
                .db
                .execute(sql, [digest(token)])
                .map_err(|_| "storage")?;
        }
        Ok(vec![changed.to_string()])
    }

    /// The end in milliseconds and the whole seconds until then. The provider
    /// has the clock, so a script needs none.
    fn token_life(&self, token: &str) -> Reply {
        if !is_token(token) {
            return Err("missing");
        }
        if let Some(kept) = self.db.kept()
            && let Some((_, ends, now)) = kept.bearer(&self.db, token)?
        {
            return Ok(vec![
                ends.to_string(),
                ((ends - now) / 1000).max(1).to_string(),
            ]);
        }
        self.db
            .query_row(
                concat!(
                    "SELECT ends,CASE WHEN ends IS NOT NULL THEN greatest(1,(ends-",
                    accounts::now!(),
                    ")/1000) END FROM (
                        SELECT CAST(round(expires_at*1000) AS INTEGER) AS ends FROM sessions
                        WHERE digest=?1 AND expires_at>unixepoch('subsec')
                        UNION ALL
                        SELECT expires_at FROM tokens WHERE digest=?1 AND ",
                    unended!(),
                    ")"
                ),
                [digest(token)],
                |row| Ok(vec![text(row.get(0)?), text(row.get(1)?)]),
            )
            .optional()
            .map_err(|_| "storage")?
            .ok_or("missing")
    }
}
