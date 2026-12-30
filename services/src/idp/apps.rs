//! What the provider does with the apps that a person has let in: it shows and
//! disconnects them (08-066), asks them for a person's data, and tells them
//! when an account is gone (08-067).
//!
//! The only addresses that are ever called are those of the settings.

use super::{disconnect, grants_of};
use crate::{
    client::web,
    identity::{
        accounts,
        db::{Db, params},
    },
};
use reqwest::Url;
use serde_json::{Value, json};
use std::{
    net::IpAddr,
    sync::Arc,
    time::{Duration, Instant},
};

const PURGED: &str = "https://schemas.openid.net/secevent/risc/event-type/account-purged";
/// The most that one call of an app may take, and the most that it may answer.
const WAIT: Duration = Duration::from_millis(1500);
const ANSWER: usize = 64 * 1024;
/// All the questions of one deletion together. Past it, the answer is no.
const ASKING: Duration = Duration::from_secs(5);
/// A minute, then twice as long each time up to a day: the last try comes more
/// than seven days after the first.
const TRIES: i64 = 18;
/// How long a notice that is being sent is left to its sender.
const CLAIM: i64 = 60;

/// One app of `oidcProvider.clients`.
#[derive(Clone, Copy)]
pub(crate) struct App<'a> {
    pub id: &'a str,
    pub name: &'a str,
    pub notice: Option<&'a str>,
    pub export: Option<&'a str>,
    pub subscriptions: Option<&'a str>,
    /// An app that signs people in without asking them.
    pub trusted: bool,
}

/// Signs `claims` with the provider's key, for a header of type `typ`.
pub(crate) type Sign<'a> = &'a dyn Fn(&str, &Value) -> Result<String, &'static str>;
/// Posts a body of a content type, and gives the status and the answer.
pub(crate) type Post<'a> = &'a dyn Fn(Url, &str, String) -> Result<(u16, Vec<u8>), &'static str>;

/// Who speaks to an app, and how.
#[derive(Clone, Copy)]
pub(crate) struct Wire<'a> {
    pub issuer: &'a str,
    pub sign: Sign<'a>,
    pub post: Post<'a>,
}

/// An address of the settings that may be called: HTTPS, with nothing but a
/// host, a port, a path and a query, and never an address of this machine or of
/// a private network. A name is judged when it is looked up.
pub(crate) fn address(uri: &str) -> Result<Url, &'static str> {
    let url = Url::parse(uri).map_err(|_| "configuration")?;
    let host = url.host_str().ok_or("configuration")?;
    let host = host.trim_start_matches('[').trim_end_matches(']');
    let near = host.parse::<IpAddr>().is_ok_and(|ip| !web::reachable(ip));
    if url.scheme() != "https"
        || near
        || !url.username().is_empty()
        || url.password().is_some()
        || url.fragment().is_some()
    {
        return Err("configuration");
    }
    Ok(url)
}

/// The requests to apps: HTTPS alone, public addresses alone, no redirect, no
/// proxy, a time limit and a size limit.
pub(crate) struct Outbound {
    runtime: tokio::runtime::Runtime,
    client: reqwest::Client,
}

impl Outbound {
    pub(crate) fn new() -> Result<Self, &'static str> {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| "unavailable")?;
        let client = crate::client::http_client()
            .https_only(true)
            .timeout(WAIT)
            .dns_resolver(Arc::new(web::Public(web::reachable)))
            .build()
            .map_err(|_| "unavailable")?;
        Ok(Self { runtime, client })
    }

    pub(crate) fn post(
        &self,
        url: Url,
        content: &str,
        body: String,
    ) -> Result<(u16, Vec<u8>), &'static str> {
        self.runtime.block_on(async {
            let request = self
                .client
                .post(url)
                .header("content-type", content)
                .body(body);
            let mut answer = request.send().await.map_err(|_| "network")?;
            let status = answer.status().as_u16();
            let mut found = Vec::new();
            while let Some(part) = answer.chunk().await.map_err(|_| "network")? {
                if found.len() + part.len() > ANSWER {
                    return Err("limit");
                }
                found.extend_from_slice(&part);
            }
            Ok((status, found))
        })
    }
}

fn now(db: &Db) -> Result<i64, &'static str> {
    db.query_row("SELECT unixepoch()", [""; 0], |row| row.get(0))
        .map_err(|_| "storage")
}

/// `id, name, scopes, granted_at, trusted` for each app that the signed-in person
/// has let in. A page says of a trusted one (`1`) that its next sign-in lets it in
/// again without asking. Only the session says whose: a request cannot name another person. An app
/// that the settings no longer have is shown by its id.
pub(crate) fn listed(db: &Db, secret: &str, apps: &[App]) -> Result<Vec<String>, &'static str> {
    let user = accounts::signed_in(db, secret)?;
    let mut found = Vec::new();
    for (client, scopes, granted) in grants_of(db, user)? {
        let app = apps.iter().find(|app| app.id == client);
        let name = app.map_or(client.as_str(), |app| app.name).to_owned();
        let trusted = u8::from(app.is_some_and(|app| app.trusted)).to_string();
        found.extend([client, name, scopes, granted.to_string(), trusted]);
    }
    Ok(found)
}

/// Disconnects one app of the signed-in person, with the form token of the
/// session. An unknown app, one of somebody else and one that is already gone
/// all answer the same.
pub(crate) fn disconnect_own(
    db: &Db,
    secret: &str,
    proof: &str,
    client: &str,
) -> Result<Vec<String>, &'static str> {
    crate::identity::proof(secret, proof)?;
    let user = accounts::signed_in(db, secret)?;
    let tx = db.write().map_err(|_| "storage")?;
    disconnect(&tx, user, client)?;
    tx.commit().map_err(|_| "storage")?;
    Ok(Vec::new())
}

/// Keeps a notice for every app of an account that is about to be removed, and
/// ends what those apps hold. Call it in the transaction that removes the
/// account: nothing is sent here, so a deletion never waits for an app.
pub(crate) fn gone(tx: &Db, user: i64) -> Result<(), &'static str> {
    // A file has the provider's tables only once the provider was opened.
    if let Some(file) = tx.file()
        && !file
            .table_exists(None, "oidc_notices")
            .map_err(|_| "storage")?
    {
        return Ok(());
    }
    tx.execute(
        "INSERT INTO oidc_notices(client,subject,tries,due_at)
         SELECT g.client, u.subject, 0, ?2 FROM oidc_grants g JOIN users u ON u.id=g.user_id
         WHERE g.user_id=?1 ON CONFLICT(client,subject) DO NOTHING",
        params![user, now(tx)?],
    )
    .map_err(|_| "storage")?;
    for grant in grants_of(tx, user)? {
        disconnect(tx, user, &grant.0)?;
    }
    Ok(())
}

fn claims(issuer: &str, client: &str, subject: &str, now: i64) -> Result<Value, &'static str> {
    Ok(json!({
        "iss": issuer,
        "aud": client,
        "iat": now,
        "jti": crate::identity::token()?,
        "sub_id": {"format": "iss_sub", "iss": issuer, "sub": subject},
    }))
}

/// Sends one notice that is due. Gives `sent`, `failed` (it is tried again,
/// later each time), `dropped` (no address for it, or too many tries) or `none`,
/// and the app.
pub(crate) fn notify(db: &Db, apps: &[App], wire: Wire) -> Result<Vec<String>, &'static str> {
    let tx = db.write().map_err(|_| "storage")?;
    let at = now(&tx)?;
    let rows = tx
        .query(
            "SELECT client,subject,tries FROM oidc_notices WHERE due_at<=?1
             ORDER BY due_at,client,subject LIMIT 1",
            params![at],
        )
        .map_err(|_| "storage")?;
    let Some(row) = rows.first() else {
        return Ok(vec!["none".to_owned(), String::new()]);
    };
    let client: String = row.get(0).map_err(|_| "storage")?;
    let subject: String = row.get(1).map_err(|_| "storage")?;
    let tries: i64 = row.get(2).map_err(|_| "storage")?;
    tx.execute(
        "UPDATE oidc_notices SET tries=?3, due_at=?4 WHERE client=?1 AND subject=?2",
        params![client, subject, tries + 1, at + CLAIM],
    )
    .map_err(|_| "storage")?;
    tx.commit().map_err(|_| "storage")?;

    let uri = apps
        .iter()
        .find(|app| app.id == client)
        .and_then(|app| app.notice);
    let url = uri.map(address).and_then(Result::ok);
    let sent = match url {
        Some(url) => {
            let mut claims = claims(wire.issuer, &client, &subject, at)?;
            claims["events"] = json!({ PURGED: {} });
            let token = (wire.sign)("secevent+jwt", &claims)?;
            matches!(
                (wire.post)(url, "application/secevent+jwt", token),
                Ok((200..=299, _))
            )
        }
        None => false,
    };
    let dropped = !sent && (uri.is_none() || tries + 1 >= TRIES);
    if sent || dropped {
        db.execute(
            "DELETE FROM oidc_notices WHERE client=?1 AND subject=?2",
            params![client, subject],
        )
    } else {
        let wait = (CLAIM << tries.min(11)).min(86_400);
        db.execute(
            "UPDATE oidc_notices SET due_at=?3 WHERE client=?1 AND subject=?2",
            params![client, subject, at + wait],
        )
    }
    .map_err(|_| "storage")?;
    let outcome = match (sent, dropped) {
        (true, _) => "sent",
        (false, true) => "dropped",
        _ => "failed",
    };
    Ok(vec![outcome.to_owned(), client])
}

/// Asks one app what it holds about the signed-in person: `data_export` or
/// `subscriptions`. It answers the JSON of the app, for that person alone, and
/// only an app that they have let in is asked.
pub(crate) fn ask(
    db: &Db,
    secret: &str,
    proof: &str,
    apps: &[App],
    client: &str,
    kind: &str,
    wire: Wire,
) -> Result<Vec<String>, &'static str> {
    crate::identity::proof(secret, proof)?;
    let user = accounts::signed_in(db, secret)?;
    if !grants_of(db, user)?.iter().any(|grant| grant.0 == client) {
        return Err("missing");
    }
    let app = apps.iter().find(|app| app.id == client).ok_or("missing")?;
    let (uri, typ) = match kind {
        "data_export" => (app.export, "data-export-query+jwt"),
        "subscriptions" => (app.subscriptions, "subscriptions-query+jwt"),
        _ => return Err("operation"),
    };
    let url = address(uri.ok_or("missing")?)?;
    let subject: String = db
        .query_row("SELECT subject FROM users WHERE id=?1", [user], |row| {
            row.get(0)
        })
        .map_err(|_| "storage")?;
    let at = now(db)?;
    let mut claims = claims(wire.issuer, client, &subject, at)?;
    claims["exp"] = json!(at + 120);
    let (status, body) = (wire.post)(url, "application/jwt", (wire.sign)(typ, &claims)?)?;
    let text = String::from_utf8(body).map_err(|_| "network")?;
    if status != 200 || serde_json::from_str::<Value>(&text).is_err() {
        return Err("network");
    }
    Ok(vec![text])
}

/// Refuses, before an account is deleted, while an app that it has let in and
/// that has an address for subscriptions says that one is active. Such an app
/// answers `{"active": false}` when there is none. Any other answer, and no
/// answer, refuses too: a subscription nobody could ask about may be running.
pub(crate) fn unsubscribed(
    db: &Db,
    secret: &str,
    apps: &[App],
    wire: Wire,
) -> Result<(), &'static str> {
    let user = accounts::signed_in(db, secret)?;
    let started = Instant::now();
    for (client, ..) in grants_of(db, user)? {
        let Some(uri) = apps
            .iter()
            .find(|app| app.id == client)
            .and_then(|app| app.subscriptions)
        else {
            continue;
        };
        let subject: String = db
            .query_row("SELECT subject FROM users WHERE id=?1", [user], |row| {
                row.get(0)
            })
            .map_err(|_| "storage")?;
        if started.elapsed() >= ASKING {
            return Err("unavailable");
        }
        let at = now(db)?;
        let mut claims = claims(wire.issuer, &client, &subject, at)?;
        claims["exp"] = json!(at + 120);
        let token = (wire.sign)("subscriptions-query+jwt", &claims)?;
        let (status, body) = (wire.post)(address(uri)?, "application/jwt", token)
            .map_err(|_| "unavailable")?;
        let active = serde_json::from_slice::<Value>(&body)
            .ok()
            .and_then(|answer| answer["active"].as_bool());
        match (status, active) {
            (200, Some(false)) => {}
            (200, Some(true)) => return Err("subscribed"),
            _ => return Err("unavailable"),
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests;
