//! One letter through SendGrid's HTTP interface.
use super::{Outcome, note::Note, note::Person};
use crate::{client, private::Secret, tasks::Stop};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    error::Error,
    time::{Duration, Instant},
};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    origin: Option<String>,
    key: Option<String>,
    key_file: Option<String>,
    key_env: Option<String>,
}

pub(crate) struct Api {
    origin: String,
    key: Secret,
}

impl Api {
    pub(super) fn new(settings: Settings) -> Result<Self, &'static str> {
        const BAD: &str = "configuration";
        let origin = settings
            .origin
            .unwrap_or_else(|| "https://api.sendgrid.com".into());
        // HTTPS, or plain HTTP to a numeric address of this machine.
        let sound = client::address(&origin)
            .is_ok_and(|url| url.origin().ascii_serialization() == origin);
        let key = Secret::new(settings.key, settings.key_file, settings.key_env)?.ok_or(BAD)?;
        if !sound || !header(&key.read()?) {
            return Err(BAD);
        }
        Ok(Self { origin, key })
    }

    pub(super) fn send(
        &self,
        note: &Note,
        until: Instant,
        stop: &Stop,
    ) -> Result<Outcome, &'static str> {
        let key = self.key.read()?;
        if !header(&key) {
            return Err("configuration");
        }
        let left = until.saturating_duration_since(Instant::now());
        if left < Duration::from_millis(1) {
            return Err("timeout");
        }
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .max_blocking_threads(2)
            .build()
            .map_err(|_| "unavailable")?;
        let request = client::http_client()
            .timeout(left)
            .build()
            .map_err(|_| "unavailable")?
            .post(format!("{}/v3/mail/send", self.origin))
            .bearer_auth(key)
            .header("content-type", "application/json")
            .body(body(note).to_string());
        if !stop.commit() {
            return Err("cancelled");
        }
        let reply = runtime.block_on(async { request.send().await });
        runtime.shutdown_background();
        match reply.map(|reply| reply.status().as_u16()) {
            // 200 means that it only looked at the letter.
            Ok(202) => Ok(Outcome::Accepted),
            Ok(status) => Ok(Outcome::Refused(status)),
            Err(error) if error.is_connect() => Err(unreached(&error)),
            // The service may have the whole letter.
            Err(_) => Err("unknown"),
        }
    }
}

fn header(key: &str) -> bool {
    key.bytes().all(|b| b.is_ascii_graphic())
}

fn unreached(error: &reqwest::Error) -> &'static str {
    let mut cause: Option<&(dyn Error + 'static)> = error.source();
    while let Some(inner) = cause {
        let wrapped = inner.downcast_ref::<std::io::Error>();
        let wrapped = wrapped.and_then(|error| error.get_ref());
        if inner.is::<rustls::Error>() || wrapped.is_some_and(|e| e.is::<rustls::Error>()) {
            return "tls";
        }
        cause = inner.source();
    }
    if error.is_timeout() { "timeout" } else { "network" }
}

fn body(note: &Note) -> Value {
    let one = |person: &Person| match person.name.as_str() {
        "" => json!({"email": person.email}),
        name => json!({"email": person.email, "name": name}),
    };
    let all = |people: &[Person]| people.iter().map(one).collect::<Vec<_>>();
    let mut readers = json!({"to": all(&note.to)});
    for (name, people) in [("cc", &note.cc), ("bcc", &note.bcc)] {
        if !people.is_empty() {
            readers[name] = json!(all(people));
        }
    }
    let mut content = vec![];
    for (kind, text) in [("text/plain", &note.text), ("text/html", &note.html)] {
        if !text.trim().is_empty() {
            content.push(json!({"type": kind, "value": text}));
        }
    }
    let mut body = json!({
        "personalizations": [readers],
        "from": note.from.as_ref().map(one),
        "subject": note.subject,
        "content": content
    });
    if let Some(reply) = &note.reply_to {
        body["reply_to"] = one(reply);
    }
    if !note.files.is_empty() {
        let file = |file: &super::note::File| {
            json!({"filename": file.name, "type": file.kind, "content": file.data, "disposition": "attachment"})
        };
        body["attachments"] = note.files.iter().map(file).collect();
    }
    body
}
