//! OpenID Connect provider: other applications sign people in with the accounts
//! of the identity store. Authorization code flow with PKCE (S256), rotating
//! refresh tokens and ES256 ID tokens. Off unless the settings name it.
//!
//! Codes, tokens and client secrets are kept only as SHA-256 digests. Signing
//! out of the session a grant came from, a password change, account deletion
//! and disconnecting the application all end it.
use crate::client::address;
use crate::identity::db::{Db, OptionalExtension, params};
use crate::identity::{csrf, digest, token};
use base64::{
    Engine,
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
};
use reqwest::Url;
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    time::{Instant, UNIX_EPOCH},
};

pub(crate) mod apps;
pub(crate) mod keys;
#[cfg(test)]
mod tests;

type Reply = Result<Vec<String>, &'static str>;

const CODE_SECONDS: i64 = 60;
const ACCESS_SECONDS: i64 = 600;
const ID_SECONDS: i64 = 600;
const REQUEST_SECONDS: i64 = 600;
/// A grant ends with its consent, however often it is renewed.
const CONSENT_SECONDS: i64 = 365 * 86_400;
/// A refresh token nobody used for this long ends.
const UNUSED_SECONDS: i64 = 30 * 86_400;
/// A sign-in this recent answers `prompt=login`.
const FRESH_SECONDS: i64 = 60;
const MAX_INPUT: usize = 4096;
const MAX_CLIENTS: usize = 64;
/// Pending requests and codes of one person, and grants to one application.
const MAX_PENDING: i64 = 16;
/// Wrong client secrets of one application in a minute, before it waits.
const MAX_FAILURES: u32 = 20;
const SCOPES: [&str; 4] = ["openid", "profile", "email", "offline_access"];

/// The tables, in a file. `STEPS` of the identity schema has them for a server.
pub(crate) const FILE_TABLES: &str = "
    CREATE TABLE IF NOT EXISTS oidc_grants (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, client TEXT NOT NULL,
        scopes TEXT NOT NULL, granted_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
        asked INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (user_id, client)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS oidc_issued (
        digest TEXT PRIMARY KEY, kind TEXT NOT NULL, family TEXT NOT NULL,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, client TEXT NOT NULL,
        scopes TEXT NOT NULL, sid INTEGER NOT NULL, mark TEXT NOT NULL,
        redirect TEXT NOT NULL, state TEXT NOT NULL, nonce TEXT NOT NULL,
        challenge TEXT NOT NULL, auth_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
    ) STRICT;
    CREATE INDEX IF NOT EXISTS oidc_issued_family ON oidc_issued(family);
    CREATE INDEX IF NOT EXISTS oidc_issued_user ON oidc_issued(user_id, client);
    CREATE INDEX IF NOT EXISTS oidc_issued_expiry ON oidc_issued(expires_at);
    CREATE INDEX IF NOT EXISTS oidc_issued_session ON oidc_issued(sid);
    CREATE TABLE IF NOT EXISTS oidc_notices (
        client TEXT NOT NULL, subject TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0,
        due_at INTEGER NOT NULL, PRIMARY KEY (client, subject)
    ) STRICT;
    CREATE TRIGGER IF NOT EXISTS oidc_signed_out_drop AFTER DELETE ON browsers
        WHEN OLD.sid IS NOT NULL AND OLD.user_id IS NOT NULL AND OLD.expires_at > unixepoch('subsec')
        BEGIN DELETE FROM oidc_issued WHERE sid=OLD.sid; END;
    CREATE TRIGGER IF NOT EXISTS oidc_signed_out_leave AFTER UPDATE OF user_id ON browsers
        WHEN OLD.sid IS NOT NULL AND OLD.user_id IS NOT NULL AND NEW.user_id IS NOT OLD.user_id
        BEGIN DELETE FROM oidc_issued WHERE sid=OLD.sid; END;
";

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub(crate) struct Settings {
    issuer: String,
    key_file: String,
    #[serde(default)]
    previous_key_file: Option<String>,
    /// Where a person signs in: a path of this application.
    #[serde(default = "sign_in_path")]
    sign_in: String,
    clients: Vec<Client>,
}

fn sign_in_path() -> String {
    "/login".into()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub(crate) struct Client {
    pub(crate) id: String,
    pub(crate) name: String,
    /// The SHA-256 of the client secret, in hexadecimal. The secret is random
    /// and long, so a digest of it cannot be searched.
    secret_hash: String,
    redirect_uris: Vec<String>,
    #[serde(default)]
    post_logout_redirect_uris: Vec<String>,
    #[serde(default)]
    pub(crate) notice_uri: Option<String>,
    #[serde(default)]
    pub(crate) export_uri: Option<String>,
    #[serde(default)]
    pub(crate) subscriptions_uri: Option<String>,
    /// Skips the consent page.
    #[serde(default)]
    pub(crate) trusted: bool,
}

pub(crate) struct Provider {
    settings: Settings,
    keys: keys::Keys,
    failures: HashMap<String, (Instant, u32)>,
}

/// The person of a browser session.
struct Person {
    user: i64,
    sid: i64,
    auth_at: i64,
}

/// What a code or a token stands for.
struct Issued {
    kind: String,
    family: String,
    user: i64,
    client: String,
    scopes: String,
    sid: i64,
    mark: String,
    redirect: String,
    nonce: String,
    challenge: String,
    auth_at: i64,
    expires_at: i64,
}

fn now() -> Result<i64, &'static str> {
    crate::test_clock::now()
        .duration_since(UNIX_EPOCH)
        .ok()
        .and_then(|d| i64::try_from(d.as_secs()).ok())
        .ok_or("clock")
}

/// Compares without stopping at the first difference.
fn equal(a: &str, b: &str) -> bool {
    a.len() == b.len() && a.bytes().zip(b.bytes()).fold(0, |d, (x, y)| d | (x ^ y)) == 0
}

/// The values of a query or a form. A name given twice is refused.
fn pairs(raw: &str) -> Option<HashMap<String, String>> {
    if raw.len() > MAX_INPUT {
        return None;
    }
    let url = Url::parse(&format!(
        "http://form.invalid/?{}",
        raw.trim_start_matches('?')
    ))
    .ok()?;
    let mut found = HashMap::new();
    for (name, value) in url.query_pairs() {
        // A zero byte cannot be stored as text on a server.
        if value.contains('\0')
            || found
                .insert(name.into_owned(), value.into_owned())
                .is_some()
        {
            return None;
        }
    }
    Some(found)
}

fn with(address: &str, values: &[(&str, &str)]) -> Result<String, &'static str> {
    let mut url = Url::parse(address).map_err(|_| "configuration")?;
    for (name, value) in values {
        if !value.is_empty() {
            url.query_pairs_mut().append_pair(name, value);
        }
    }
    Ok(url.into())
}

fn reply(fields: &[&str]) -> Reply {
    Ok(fields.iter().map(|f| (*f).to_owned()).collect())
}

/// A JSON answer of the token, userinfo or revocation endpoint.
fn answer(status: &str, body: Value) -> Reply {
    Ok(vec![status.to_owned(), body.to_string()])
}

fn refused(error: &str) -> Reply {
    let status = match error {
        "invalid_client" => "401",
        "slow_down" => "429",
        _ => "400",
    };
    answer(status, json!({"error": error}))
}

fn scope_list(raw: &str) -> Vec<&str> {
    SCOPES
        .into_iter()
        .filter(|s| raw.split(' ').any(|given| given == *s))
        .collect()
}

fn covers(granted: &str, asked: &[&str]) -> bool {
    asked.iter().all(|s| granted.split(' ').any(|g| g == *s))
}

impl Settings {
    /// A line for each key file that others may read, naming the setting and
    /// never the content. Only Windows: elsewhere such a file is refused.
    pub(crate) fn exposed_keys(&self) -> Vec<String> {
        #[cfg(windows)]
        {
            let files = [
                ("keyFile", Some(&self.key_file)),
                ("previousKeyFile", self.previous_key_file.as_ref()),
            ];
            files
                .into_iter()
                .filter_map(|(name, file)| crate::acl::notice(name, crate::acl::shared(file?)))
                .collect()
        }
        #[cfg(not(windows))]
        Vec::new()
    }

    fn checked(&self) -> bool {
        let text = |s: &str, max: usize| !s.is_empty() && s.len() <= max;
        let plain =
            |raw: &str| address(raw).is_ok_and(|url| url.fragment().is_none()) && raw.len() <= 2048;
        let mut ids = std::collections::HashSet::new();
        address(&self.issuer).is_ok_and(|url| url.query().is_none() && url.fragment().is_none())
            && !self.issuer.ends_with('/')
            && self.sign_in.starts_with('/')
            && !self.sign_in.starts_with("//")
            && self.clients.len() <= MAX_CLIENTS
            && self.clients.iter().all(|c| {
                text(&c.id, 255)
                    && c.id
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
                    && ids.insert(&c.id)
                    && text(&c.name, 100)
                    && c.secret_hash.len() == 64
                    && c.secret_hash
                        .bytes()
                        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
                    && !c.redirect_uris.is_empty()
                    && c.redirect_uris.len() <= 16
                    && c.redirect_uris.iter().all(|u| plain(u))
                    && c.post_logout_redirect_uris.iter().all(|u| plain(u))
                    // One that could never be called is a mistake to say now.
                    && [&c.notice_uri, &c.export_uri, &c.subscriptions_uri]
                        .into_iter()
                        .flatten()
                        .all(|u| u.len() <= 2048 && apps::address(u).is_ok())
            })
    }
}

/// A sweep of what ran out, a few rows at a time.
fn sweep(db: &Db, now: i64) -> Result<(), &'static str> {
    db.execute(
        "DELETE FROM oidc_issued WHERE digest IN
         (SELECT digest FROM oidc_issued WHERE expires_at<=?1 LIMIT 128)",
        params![now],
    )
    .map(drop)
    .map_err(|_| "storage")
}

fn end_family(db: &Db, family: &str) -> Result<(), &'static str> {
    db.execute("DELETE FROM oidc_issued WHERE family=?1", [family])
        .map(drop)
        .map_err(|_| "storage")
}

/// Ends what an application holds of an account: its consent, codes and tokens.
pub(crate) fn disconnect(db: &Db, user: i64, client: &str) -> Result<(), &'static str> {
    for sql in [
        "DELETE FROM oidc_issued WHERE user_id=?1 AND client=?2",
        "DELETE FROM oidc_grants WHERE user_id=?1 AND client=?2",
    ] {
        db.execute(sql, params![user, client])
            .map_err(|_| "storage")?;
    }
    Ok(())
}

/// The session's form token and the password, as the deletion itself asks.
pub(crate) fn before_deletion(
    identity: &mut crate::identity::Identity,
    secret: &str,
    proof: &str,
    password: &str,
) -> Result<(), &'static str> {
    crate::identity::proof(secret, proof)?;
    identity.proves(secret, password)
}

/// The applications an account let in: the client, its scopes and since when.
pub(crate) fn grants_of(db: &Db, user: i64) -> Result<Vec<(String, String, i64)>, &'static str> {
    let rows = db
        .query(
            "SELECT client,scopes,granted_at FROM oidc_grants
             WHERE user_id=?1 AND expires_at>?2 ORDER BY client",
            params![user, now()?],
        )
        .map_err(|_| "storage")?;
    rows.iter()
        .map(|row| {
            Ok((
                row.get(0).map_err(|_| "storage")?,
                row.get(1).map_err(|_| "storage")?,
                row.get(2).map_err(|_| "storage")?,
            ))
        })
        .collect()
}

/// Changes when the password or what ends every session of an account does.
fn mark(db: &Db, user: i64) -> Result<String, &'static str> {
    db.query_row(
        "SELECT password_hash,session_mark FROM users WHERE id=?1",
        [user],
        |row| {
            Ok(format!(
                "{}\0{}",
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?
            ))
        },
    )
    .optional()
    .map_err(|_| "storage")?
    .map(|found| digest(&found))
    .ok_or("credentials")
}

/// The signed-in person of a browser secret, with a number that stays the same
/// until the session ends.
fn person(db: &Db, secret: &str) -> Result<Option<Person>, &'static str> {
    if db.kept().is_some() {
        return Err("configuration");
    }
    let mut random = [0u8; 8];
    getrandom::fill(&mut random).map_err(|_| "random")?;
    db.query_row(
        "UPDATE browsers SET sid=coalesce(sid,?2)
         WHERE digest=?1 AND user_id IS NOT NULL AND expires_at>CAST(?3 AS BIGINT)
           AND (idle_seconds IS NULL OR CAST(?3 AS BIGINT)-seen_at<idle_seconds)
         RETURNING user_id,sid,CAST(auth_at AS BIGINT)",
        params![
            digest(secret),
            i64::from_le_bytes(random) & i64::MAX,
            now()?
        ],
        |row| {
            Ok(Person {
                user: row.get(0)?,
                sid: row.get(1)?,
                auth_at: row.get::<_, Option<i64>>(2)?.unwrap_or(0),
            })
        },
    )
    .optional()
    .map_err(|_| "storage")
}

/// Whether the session is still there. Asked inside the transaction that keeps
/// something for it, as signing out removes only what is kept by then.
fn remains(db: &Db, person: &Person) -> Result<bool, &'static str> {
    db.query_row(
        "SELECT EXISTS(SELECT 1 FROM browsers WHERE sid=?1 AND user_id=?2)",
        params![person.sid, person.user],
        |row| row.get(0),
    )
    .map_err(|_| "storage")
}

fn find(db: &Db, secret: &str) -> Result<Option<Issued>, &'static str> {
    db.query_row(
        "SELECT kind,family,user_id,client,scopes,sid,mark,redirect,nonce,challenge,auth_at,expires_at
         FROM oidc_issued WHERE digest=?1",
        [digest(secret)],
        |row| {
            Ok(Issued {
                kind: row.get(0)?,
                family: row.get(1)?,
                user: row.get(2)?,
                client: row.get(3)?,
                scopes: row.get(4)?,
                sid: row.get(5)?,
                mark: row.get(6)?,
                redirect: row.get(7)?,
                nonce: row.get(8)?,
                challenge: row.get(9)?,
                auth_at: row.get(10)?,
                expires_at: row.get(11)?,
            })
        },
    )
    .optional()
    .map_err(|_| "storage")
}

/// Whether the password is as it was and the consent still covers it. Signing
/// out removes what a session gave, by a trigger on `browsers`. A session that
/// only ran out leaves its grants.
fn stands(db: &Db, found: &Issued, trusted: bool, now: i64) -> Result<bool, &'static str> {
    let granted: Option<String> = db
        .query_row(
            "SELECT scopes FROM oidc_grants WHERE user_id=?1 AND client=?2 AND expires_at>?3
             AND asked>=?4",
            params![found.user, found.client, now, i64::from(!trusted)],
            |row| row.get(0),
        )
        .optional()
        .map_err(|_| "storage")?;
    Ok(mark(db, found.user).is_ok_and(|mark| mark == found.mark)
        && granted.is_some_and(|g| covers(&g, &scope_list(&found.scopes))))
}

#[allow(clippy::too_many_arguments)]
fn keep(
    db: &Db,
    secret: &str,
    kind: &str,
    found: &Issued,
    state: &str,
    expires_at: i64,
) -> Result<(), &'static str> {
    db.execute(
        "INSERT INTO oidc_issued(digest,kind,family,user_id,client,scopes,sid,mark,redirect,state,
             nonce,challenge,auth_at,expires_at)
         VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14)",
        params![
            digest(secret),
            kind,
            found.family,
            found.user,
            found.client,
            found.scopes,
            found.sid,
            found.mark,
            found.redirect,
            state,
            found.nonce,
            found.challenge,
            found.auth_at,
            expires_at
        ],
    )
    .map(drop)
    .map_err(|_| "storage")
}

/// Keeps at most `MAX_PENDING` of one kind for a person and an application,
/// the oldest going first.
fn bound(db: &Db, kind: &str, user: i64, client: &str) -> Result<(), &'static str> {
    db.execute(
        "DELETE FROM oidc_issued WHERE kind=?1 AND user_id=?2 AND client=?3 AND digest NOT IN
         (SELECT digest FROM oidc_issued WHERE kind=?1 AND user_id=?2 AND client=?3
          ORDER BY expires_at DESC, digest LIMIT ?4)",
        params![kind, user, client, MAX_PENDING],
    )
    .map(drop)
    .map_err(|_| "storage")
}

/// Takes a request, a code or a refresh token out. Of two that try at once
/// only one wins, and nothing spent is kept.
fn spend(db: &Db, secret: &str) -> Result<bool, &'static str> {
    db.execute("DELETE FROM oidc_issued WHERE digest=?1", [digest(secret)])
        .map(|rows| rows == 1)
        .map_err(|_| "storage")
}

/// The grant that a code or a refresh token names, spent or not: a code by its
/// digest, a refresh token by what stands before its dot.
fn family_of(kind: &str, secret: &str) -> String {
    match secret.split_once('.') {
        Some((family, _)) if kind == "refresh" => family.to_owned(),
        _ => digest(secret),
    }
}

impl Provider {
    pub(crate) fn open(settings: Settings, db: &Db) -> Result<Self, &'static str> {
        // Sessions that another server keeps are not followed here.
        if !settings.checked() || db.kept().is_some() {
            return Err("configuration");
        }
        if let Some(file) = db.file() {
            file.execute_batch(FILE_TABLES).map_err(|_| "storage")?;
        }
        let keys = keys::Keys::open(&settings.key_file, settings.previous_key_file.as_deref())?;
        Ok(Self {
            settings,
            keys,
            failures: HashMap::new(),
        })
    }

    pub(crate) fn call(&mut self, fields: &[String], db: &Db) -> Reply {
        let fields: Vec<&str> = fields.iter().map(String::as_str).collect();
        match fields.as_slice() {
            ["idp.discovery"] => reply(&[&self.discovery().to_string()]),
            ["idp.jwks"] => reply(&[&self.keys.jwks().to_string()]),
            ["idp.authorize", query, session] => self.authorize(db, query, session),
            ["idp.decide", request, session, proof, allow] => {
                self.decide(db, request, session, proof, *allow == "allow")
            }
            ["idp.token", authorization, form] => self.token(db, authorization, form),
            ["idp.userinfo", authorization] => self.userinfo(db, authorization),
            ["idp.revoke", authorization, form] => self.revoke(db, authorization, form),
            ["idp.endSession", query] => self.end_session(query),
            ["idp.apps", session] => apps::listed(db, session, &self.apps()),
            ["idp.apps.disconnect", session, proof, client] => {
                apps::disconnect_own(db, session, proof, client)
            }
            ["idp.apps.ask", session, proof, client, kind] => {
                let out = apps::Outbound::new()?;
                let wire = apps::Wire {
                    issuer: &self.settings.issuer,
                    sign: &|typ, claims| self.keys.sign(typ, claims),
                    post: &|url, content, body| out.post(url, content, body),
                };
                apps::ask(db, session, proof, &self.apps(), client, kind, wire)
            }
            ["idp.apps.notify"] => {
                let out = apps::Outbound::new()?;
                let wire = apps::Wire {
                    issuer: &self.settings.issuer,
                    sign: &|typ, claims| self.keys.sign(typ, claims),
                    post: &|url, content, body| out.post(url, content, body),
                };
                apps::notify(db, &self.apps(), wire)
            }
            _ => Err("operation"),
        }
    }

    /// Whether the signed-in person may delete their account now: no app that
    /// they let in reports an active subscription.
    pub(crate) fn may_delete(
        &self,
        db: &Db,
        secret: &str,
        proof: &str,
    ) -> Result<(), &'static str> {
        crate::identity::proof(secret, proof)?;
        let out = apps::Outbound::new()?;
        let wire = apps::Wire {
            issuer: &self.settings.issuer,
            sign: &|typ, claims| self.keys.sign(typ, claims),
            post: &|url, content, body| out.post(url, content, body),
        };
        apps::unsubscribed(db, secret, &self.apps(), wire)
    }

    fn apps(&self) -> Vec<apps::App<'_>> {
        self.settings
            .clients
            .iter()
            .map(|c| apps::App {
                id: &c.id,
                name: &c.name,
                notice: c.notice_uri.as_deref(),
                export: c.export_uri.as_deref(),
                subscriptions: c.subscriptions_uri.as_deref(),
                trusted: c.trusted,
            })
            .collect()
    }

    /// Every address comes from the settings, never from a request.
    fn discovery(&self) -> Value {
        let at = |path: &str| format!("{}{path}", self.settings.issuer);
        json!({
            "issuer": self.settings.issuer,
            "authorization_endpoint": at("/oidc/authorize"),
            "token_endpoint": at("/oidc/token"),
            "userinfo_endpoint": at("/oidc/userinfo"),
            "revocation_endpoint": at("/oidc/revoke"),
            "end_session_endpoint": at("/oidc/logout"),
            "jwks_uri": at("/oidc/jwks"),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["ES256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": SCOPES,
        })
    }

    fn trusted(&self, id: &str) -> bool {
        self.client(id).is_some_and(|c| c.trusted)
    }

    fn client(&self, id: &str) -> Option<&Client> {
        self.settings.clients.iter().find(|c| c.id == id)
    }

    /// `["error", why]` is a page of this provider: nothing is sent anywhere.
    /// `["redirect", address]`, `["login", path]` or
    /// `["consent", request, application, scopes]`.
    fn authorize(&mut self, db: &Db, query: &str, session: &str) -> Reply {
        let Some(asked) = pairs(query) else {
            return reply(&["error", "invalid_request"]);
        };
        let value = |name: &str| asked.get(name).map(String::as_str).unwrap_or_default();
        let Some(client) = self.client(value("client_id")) else {
            return reply(&["error", "unknown_client"]);
        };
        let redirect = value("redirect_uri");
        if !client.redirect_uris.iter().any(|known| known == redirect) {
            return reply(&["error", "unknown_redirect"]);
        }
        let state = value("state");
        if state.len() > 512 {
            return reply(&["error", "invalid_request"]);
        }
        let back = |error: &str| {
            let address = with(
                redirect,
                &[
                    ("error", error),
                    ("state", state),
                    ("iss", &self.settings.issuer),
                ],
            )?;
            reply(&["redirect", &address])
        };
        let scopes = scope_list(value("scope"));
        let (nonce, challenge) = (value("nonce"), value("code_challenge"));
        if value("response_type") != "code" {
            return back("unsupported_response_type");
        }
        if !scopes.contains(&"openid") {
            return back("invalid_scope");
        }
        let encoded = |s: &str| {
            s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_".contains(&b))
        };
        if value("code_challenge_method") != "S256"
            || challenge.len() != 43
            || !encoded(challenge)
            || nonce.len() > 256
        {
            return back("invalid_request");
        }
        let prompt = value("prompt");
        let max_age = match value("max_age") {
            "" => None,
            age => match age.parse::<i64>() {
                Ok(age) if age >= 0 => Some(age),
                _ => return back("invalid_request"),
            },
        };
        if !matches!(prompt, "" | "none" | "login" | "consent") {
            return back("invalid_request");
        }
        let now = now()?;
        sweep(db, now)?;
        let person = person(db, session)?;
        let recent = |p: &Person| {
            (prompt != "login" || now - p.auth_at <= FRESH_SECONDS)
                && max_age.is_none_or(|age| now - p.auth_at <= age.max(FRESH_SECONDS))
        };
        let Some(person) = person.filter(recent) else {
            if prompt == "none" {
                return back("login_required");
            }
            return reply(&["login", &self.settings.sign_in]);
        };
        let verified: bool = db
            .query_row(
                "SELECT verified_at IS NOT NULL FROM users WHERE id=?1",
                [person.user],
                |row| row.get(0),
            )
            .map_err(|_| "storage")?;
        if !verified {
            return back("access_denied");
        }
        let granted: Option<String> = db
            .query_row(
                "SELECT scopes FROM oidc_grants WHERE user_id=?1 AND client=?2 AND expires_at>?3",
                params![person.user, client.id, now],
                |row| row.get(0),
            )
            .optional()
            .map_err(|_| "storage")?;
        // What a trusted application was given is not the person's consent.
        let asked_before: bool = db
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM oidc_grants WHERE user_id=?1 AND client=?2 AND asked=1)",
                params![person.user, client.id],
                |row| row.get(0),
            )
            .map_err(|_| "storage")?;
        let covered = granted.as_deref().is_some_and(|g| covers(g, &scopes));
        let needed = prompt == "consent" || !(client.trusted || asked_before && covered);
        if needed && prompt == "none" {
            return back("consent_required");
        }
        let secret = token()?;
        let found = Issued {
            kind: String::new(),
            family: digest(&secret),
            user: person.user,
            client: client.id.clone(),
            scopes: scopes.join(" "),
            sid: person.sid,
            mark: mark(db, person.user)?,
            redirect: redirect.to_owned(),
            nonce: nonce.to_owned(),
            challenge: challenge.to_owned(),
            auth_at: person.auth_at,
            expires_at: 0,
        };
        let tx = db.write().map_err(|_| "storage")?;
        // A sign-out since the read above removed nothing of this.
        if !remains(&tx, &person)? {
            if prompt == "none" {
                return back("login_required");
            }
            return reply(&["login", &self.settings.sign_in]);
        }
        if needed {
            keep(
                &tx,
                &secret,
                "request",
                &found,
                state,
                now + REQUEST_SECONDS,
            )?;
            bound(&tx, "request", found.user, &found.client)?;
            tx.commit().map_err(|_| "storage")?;
            return reply(&["consent", &secret, &client.name, &found.scopes]);
        }
        // A trusted application is recorded without being asked, also for a
        // scope it asks for later.
        if !covered {
            grant(&tx, &found, now, false)?;
        }
        let address = self.code(&tx, found, state, now)?;
        tx.commit().map_err(|_| "storage")?;
        reply(&["redirect", &address])
    }

    fn code(&self, db: &Db, found: Issued, state: &str, now: i64) -> Result<String, &'static str> {
        let code = token()?;
        let found = Issued {
            family: digest(&code),
            ..found
        };
        keep(db, &code, "code", &found, state, now + CODE_SECONDS)?;
        bound(db, "code", found.user, &found.client)?;
        with(
            &found.redirect,
            &[
                ("code", &code),
                ("state", state),
                ("iss", &self.settings.issuer),
            ],
        )
    }

    /// The answer to a consent page. It takes the request once, from the same
    /// session, with the proof that only a page of this application holds.
    fn decide(&mut self, db: &Db, request: &str, session: &str, proof: &str, allow: bool) -> Reply {
        if !equal(&csrf(session), proof) {
            return Err("credentials");
        }
        let now = now()?;
        let Some(person) = person(db, session)? else {
            return Err("credentials");
        };
        let tx = db.write().map_err(|_| "storage")?;
        if !remains(&tx, &person)? {
            return Err("credentials");
        }
        let found = find(&tx, request)?.filter(|f| {
            f.kind == "request"
                && f.user == person.user
                && f.sid == person.sid
                && f.expires_at > now
        });
        let Some(found) = found else {
            return reply(&["error", "expired"]);
        };
        let state: String = tx
            .query_row(
                "SELECT state FROM oidc_issued WHERE digest=?1",
                [digest(request)],
                |row| row.get(0),
            )
            .map_err(|_| "storage")?;
        if !spend(&tx, request)? || self.client(&found.client).is_none() {
            return reply(&["error", "expired"]);
        }
        let address = if allow {
            grant(&tx, &found, now, true)?;
            self.code(&tx, found, &state, now)?
        } else {
            with(
                &found.redirect,
                &[
                    ("error", "access_denied"),
                    ("state", &state),
                    ("iss", &self.settings.issuer),
                ],
            )?
        };
        tx.commit().map_err(|_| "storage")?;
        reply(&["redirect", &address])
    }

    /// The application of a `Basic` authorization header.
    fn authenticated(&mut self, authorization: &str) -> Result<String, &'static str> {
        let unknown = "invalid_client";
        let encoded = authorization.strip_prefix("Basic ").ok_or(unknown)?;
        let text = STANDARD.decode(encoded.trim()).map_err(|_| unknown)?;
        let text = String::from_utf8(text).map_err(|_| unknown)?;
        let (id, secret) = text.split_once(':').ok_or(unknown)?;
        let form = |part: &str| pairs(&format!("v={part}"))?.remove("v");
        let (id, secret) = (form(id).ok_or(unknown)?, form(secret).ok_or(unknown)?);
        let hash = self
            .client(&id)
            .ok_or("invalid_client")?
            .secret_hash
            .clone();
        if equal(&digest(&secret), &hash) {
            return Ok(id);
        }
        let entry = self.failures.entry(id).or_insert((Instant::now(), 0));
        if entry.0.elapsed().as_secs() >= 60 {
            *entry = (Instant::now(), 0);
        }
        entry.1 = entry.1.saturating_add(1);
        Err(if entry.1 > MAX_FAILURES {
            "slow_down"
        } else {
            "invalid_client"
        })
    }

    fn token(&mut self, db: &Db, authorization: &str, form: &str) -> Reply {
        let client = match self.authenticated(authorization) {
            Ok(client) => client,
            Err(error) => return refused(error),
        };
        let Some(asked) = pairs(form) else {
            return refused("invalid_request");
        };
        let value = |name: &str| asked.get(name).map(String::as_str).unwrap_or_default();
        let (kind, secret) = match value("grant_type") {
            "authorization_code" => ("code", value("code")),
            "refresh_token" => ("refresh", value("refresh_token")),
            _ => return refused("unsupported_grant_type"),
        };
        let now = now()?;
        sweep(db, now)?;
        let tx = db.write().map_err(|_| "storage")?;
        // Another application's code or token is left as it is.
        let found = find(&tx, secret)?.filter(|f| f.kind == kind && f.client == client);
        let taken = found.is_some() && spend(&tx, secret)?;
        let Some(found) = found.filter(|_| taken) else {
            // Spent already, or made up around a grant: somebody else may have
            // a copy, so everything from it ends. Only for its own application.
            tx.execute(
                "DELETE FROM oidc_issued WHERE family=?1 AND client=?2",
                params![family_of(kind, secret), client],
            )
            .map_err(|_| "storage")?;
            tx.commit().map_err(|_| "storage")?;
            return refused("invalid_grant");
        };
        let proof = URL_SAFE_NO_PAD.encode(Sha256::digest(value("code_verifier").as_bytes()));
        let proven = kind != "code"
            || found.redirect == value("redirect_uri")
                && (43..=128).contains(&value("code_verifier").len())
                && equal(&proof, &found.challenge);
        let narrowed = match asked.get("scope") {
            None => Some(found.scopes.clone()),
            Some(scope) => {
                let asked = scope_list(scope);
                (asked.contains(&"openid") && covers(&found.scopes, &asked))
                    .then(|| asked.join(" "))
            }
        };
        if !proven || found.expires_at <= now || !stands(&tx, &found, self.trusted(&client), now)? {
            end_family(&tx, &found.family)?;
            tx.commit().map_err(|_| "storage")?;
            return refused("invalid_grant");
        }
        let Some(scopes) = narrowed else {
            return refused("invalid_scope");
        };
        let ends: i64 = tx
            .query_row(
                "SELECT expires_at FROM oidc_grants WHERE user_id=?1 AND client=?2",
                params![found.user, found.client],
                |row| row.get(0),
            )
            .map_err(|_| "storage")?;
        let found = Issued { scopes, ..found };
        let access = token()?;
        keep(
            &tx,
            &access,
            "access",
            &found,
            "",
            (now + ACCESS_SECONDS).min(ends),
        )?;
        bound(&tx, "access", found.user, &found.client)?;
        let claims = self.claims(&tx, found.user, &found.scopes)?;
        let mut id = claims;
        let fixed = json!({
            "iss": self.settings.issuer, "aud": found.client, "iat": now,
            "exp": now + ID_SECONDS, "auth_time": found.auth_at,
        });
        if let (Some(id), Some(fixed)) = (id.as_object_mut(), fixed.as_object()) {
            id.extend(fixed.clone());
            if !found.nonce.is_empty() {
                id.insert("nonce".into(), json!(found.nonce));
            }
        }
        let mut body = json!({
            "access_token": access, "token_type": "Bearer", "expires_in": ACCESS_SECONDS,
            "id_token": self.keys.sign("JWT", &id)?, "scope": found.scopes,
        });
        if found.scopes.split(' ').any(|s| s == "offline_access") {
            let refresh = format!("{}.{}", found.family, token()?);
            keep(
                &tx,
                &refresh,
                "refresh",
                &found,
                "",
                (now + UNUSED_SECONDS).min(ends),
            )?;
            bound(&tx, "refresh", found.user, &found.client)?;
            body["refresh_token"] = json!(refresh);
        }
        tx.commit().map_err(|_| "storage")?;
        answer("200", body)
    }

    /// `sub` and what the scopes allow. The address only when it is verified.
    fn claims(&self, db: &Db, user: i64, scopes: &str) -> Result<Value, &'static str> {
        let (subject, name, email, verified): (String, String, String, bool) = db
            .query_row(
                "SELECT subject,name,address,verified_at IS NOT NULL FROM users WHERE id=?1",
                [user],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
            )
            .map_err(|_| "storage")?;
        let mut claims = json!({"sub": subject});
        if scopes.split(' ').any(|s| s == "profile") && !name.is_empty() {
            claims["name"] = json!(name);
        }
        if scopes.split(' ').any(|s| s == "email") && verified {
            claims["email"] = json!(email);
            claims["email_verified"] = json!(true);
        }
        Ok(claims)
    }

    /// An access token only: an ID token or a refresh token is not one.
    fn userinfo(&mut self, db: &Db, authorization: &str) -> Reply {
        let denied = || answer("401", json!({"error": "invalid_token"}));
        let Some(secret) = authorization.strip_prefix("Bearer ") else {
            return denied();
        };
        let now = now()?;
        let Some(found) = find(db, secret)?.filter(|f| f.kind == "access" && f.expires_at > now)
        else {
            return denied();
        };
        if self.client(&found.client).is_none()
            || !stands(db, &found, self.trusted(&found.client), now)?
        {
            end_family(db, &found.family)?;
            return denied();
        }
        answer("200", self.claims(db, found.user, &found.scopes)?)
    }

    fn revoke(&mut self, db: &Db, authorization: &str, form: &str) -> Reply {
        let client = match self.authenticated(authorization) {
            Ok(client) => client,
            Err(error) => return refused(error),
        };
        let Some(asked) = pairs(form) else {
            return refused("invalid_request");
        };
        let secret = asked.get("token").map(String::as_str).unwrap_or_default();
        // A spent refresh token still names its grant.
        let family = find(db, secret)?.map_or_else(|| family_of("refresh", secret), |f| f.family);
        db.execute(
            "DELETE FROM oidc_issued WHERE family=?1 AND client=?2",
            params![family, client],
        )
        .map_err(|_| "storage")?;
        answer("200", json!({}))
    }

    /// Where to send a person after signing out: only a registered address.
    /// Empty otherwise. Signing out is the application's own form.
    fn end_session(&mut self, query: &str) -> Reply {
        let asked = pairs(query).unwrap_or_default();
        let value = |name: &str| asked.get(name).map(String::as_str).unwrap_or_default();
        let target = value("post_logout_redirect_uri");
        let known = self
            .client(value("client_id"))
            .is_some_and(|c| c.post_logout_redirect_uris.iter().any(|u| u == target));
        if !known || value("state").len() > 512 {
            return reply(&[""]);
        }
        reply(&[&with(target, &[("state", value("state"))])?])
    }
}

/// Records what a person allowed, for a year at most.
fn grant(db: &Db, found: &Issued, now: i64, asked: bool) -> Result<(), &'static str> {
    db.execute(
        "INSERT INTO oidc_grants(user_id,client,scopes,granted_at,expires_at,asked)
         VALUES(?1,?2,?3,?4,?5,?6)
         ON CONFLICT(user_id,client) DO UPDATE SET scopes=excluded.scopes,
             granted_at=excluded.granted_at,expires_at=excluded.expires_at,asked=excluded.asked",
        params![
            found.user,
            found.client,
            found.scopes,
            now,
            now + CONSENT_SECONDS,
            i64::from(asked)
        ],
    )
    .map(drop)
    .map_err(|_| "storage")
}
