//! Files in an S3-compatible bucket. The operator writes the server, the bucket
//! and the key. A program names that entry and never sees the key.
mod answer;
mod sign;

use crate::{client::Client, flight::Flight, jobs::slug, private::Secret, wire::Frame};
use serde::Deserialize;
use sign::{Signer, encode};
use std::{
    collections::BTreeMap,
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

const BAD: &str = "configuration";
const MAX_PLACES: usize = 32;
/// S3 takes no part below 5 MiB but the last.
const PART: usize = 8 << 20;
const MAX_PARTS: usize = 10_000;
const MAX_UPLOADS: usize = 4;
/// One value of a program.
const MAX_BYTES: usize = 1 << 20;
const PAGE: &str = "500";
/// Seven days, the most that the signature allows.
const MAX_LINK: u64 = 7 * 24 * 3600;
const MONTHS: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];
type Result<T> = std::result::Result<T, &'static str>;

/// One entry of `buckets` in the configuration.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    origin: String,
    bucket: String,
    region: Option<String>,
    key_id: String,
    secret: Option<String>,
    secret_file: Option<String>,
    secret_env: Option<String>,
}

struct Place {
    origin: String,
    /// The `Host` header that goes with that origin.
    host: String,
    bucket: String,
    region: String,
    key_id: String,
    secret: Secret,
}

/// A file that arrives in pieces. It is sent in parts once it is larger than one.
struct Upload {
    name: String,
    key: String,
    kind: String,
    /// The id that the server gave it, once a part was sent.
    remote: Option<String>,
    buffer: Vec<u8>,
    tags: Vec<String>,
}

/// What to ask the server of a place.
#[derive(Default)]
struct Request<'a> {
    method: &'a str,
    /// Without it the bucket itself.
    key: Option<&'a str>,
    query: &'a [(&'a str, &'a str)],
    /// Signed headers, with lower case names.
    headers: &'a [(&'a str, &'a str)],
    body: Vec<u8>,
}

struct Response {
    status: u16,
    /// Names and values in turn.
    headers: Vec<String>,
    body: Vec<u8>,
}

impl Response {
    fn header(&self, name: &str) -> &str {
        let mut pairs = self.headers.chunks_exact(2);
        pairs.find(|p| p[0] == name).map_or("", |p| &p[1])
    }

    fn text(&self) -> std::borrow::Cow<'_, str> {
        String::from_utf8_lossy(&self.body)
    }

    fn success(&self) -> bool {
        (200..300).contains(&self.status)
    }

    fn refusal(&self) -> &'static str {
        answer::refusal(self.status, &self.text())
    }

    /// Some operations answer 200 and put the error into the body.
    fn done(&self) -> Result<()> {
        if self.success() && !self.text().contains("<Error>") {
            Ok(())
        } else {
            Err(self.refusal())
        }
    }
}

pub struct Buckets {
    places: BTreeMap<String, Place>,
    /// Its origins are those of the places, so nothing else can be asked.
    client: Client,
    uploads: BTreeMap<u64, Upload>,
    last: u64,
    /// The id of the answer that is read in parts.
    streaming: Option<u64>,
}

/// The `Host` header for an origin, which has to be written as an origin.
fn host_of(origin: &str, private: bool, bare: bool) -> Option<(String, String)> {
    let url = match bare {
        true => crate::client::written(origin),
        false => crate::client::address_in(origin, private),
    }
    .ok()?;
    let written = url.origin().ascii_serialization();
    if written != origin.strip_suffix('/').unwrap_or(origin) {
        return None;
    }
    let host = written.split_once("://")?.1.to_owned();
    Some((written, host))
}

fn made_of(text: &str, allowed: &str, lengths: std::ops::RangeInclusive<usize>) -> bool {
    lengths.contains(&text.len())
        && text.bytes().all(|b| {
            b.is_ascii_lowercase() || b.is_ascii_digit() || allowed.as_bytes().contains(&b)
        })
}

/// A key that stays where it is in an address. `.` and `..` would not.
fn key_text(key: &str) -> bool {
    key.len() <= 1024
        && !key.starts_with('/')
        && !key.chars().any(char::is_control)
        && !key.split('/').any(|part| part == "." || part == "..")
}

fn checked_key(key: &str) -> Result<&str> {
    if !key.is_empty() && key_text(key) {
        Ok(key)
    } else {
        Err("input")
    }
}

fn number(text: &str, most: u64) -> Result<u64> {
    let n = text.parse::<u64>().map_err(|_| "input")?;
    if (1..=most).contains(&n) && n.to_string() == text {
        Ok(n)
    } else {
        Err("input")
    }
}

/// The type of a file by the end of its name, when the program gives none.
fn kind_of(key: &str, given: &str) -> String {
    if !given.is_empty() {
        return given.to_owned();
    }
    let name = key.rsplit('/').next().unwrap_or(key);
    let end = name.rsplit_once('.').map_or("", |(_, end)| end);
    match end.to_ascii_lowercase().as_str() {
        "avif" => "image/avif",
        "css" => "text/css; charset=utf-8",
        "csv" => "text/csv; charset=utf-8",
        "gif" => "image/gif",
        "htm" | "html" => "text/html; charset=utf-8",
        "jpg" | "jpeg" => "image/jpeg",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "json" => "application/json",
        "md" => "text/markdown; charset=utf-8",
        "mp3" => "audio/mpeg",
        "mp4" => "video/mp4",
        "pdf" => "application/pdf",
        "png" => "image/png",
        "svg" => "image/svg+xml",
        "txt" => "text/plain; charset=utf-8",
        "wasm" => "application/wasm",
        "webm" => "video/webm",
        "webp" => "image/webp",
        "xml" => "application/xml",
        "zip" => "application/zip",
        _ => "application/octet-stream",
    }
    .to_owned()
}

/// `2015-10-21T07:28:00Z` from the date of a header or of a list. Empty for
/// anything else.
fn moment(text: &str) -> String {
    let parts: Vec<_> = text.split(' ').collect();
    if let [_, day, month, year, time, "GMT"] = parts[..]
        && let Some(month) = MONTHS.iter().position(|m| *m == month)
    {
        return format!("{year}-{:02}-{day}T{time}Z", month + 1);
    }
    match (text.get(..19), text.ends_with('Z')) {
        (Some(start), true) if start.as_bytes()[10] == b'T' => format!("{start}Z"),
        _ => String::new(),
    }
}

impl Buckets {
    pub fn open(
        settings: BTreeMap<String, Settings>,
        private: bool,
        plain: &[String],
    ) -> Result<Self> {
        if settings.is_empty() || settings.len() > MAX_PLACES {
            return Err(BAD);
        }
        let mut places = BTreeMap::new();
        let mut bare = vec![];
        for (name, entry) in settings {
            // Named by the bucket or by its origin in `allowPlainHttp`.
            let named = plain.iter().any(|one| *one == name || *one == entry.origin);
            let (origin, host) = host_of(&entry.origin, private, named).ok_or(BAD)?;
            if named {
                bare.push(origin.clone());
            }
            let region = entry.region.unwrap_or_else(|| "us-east-1".into());
            let secret =
                Secret::new(entry.secret, entry.secret_file, entry.secret_env)?.ok_or(BAD)?;
            let key_id = entry.key_id;
            if !slug(&name, 32)
                || !made_of(&entry.bucket, ".-", 3..=63)
                || entry.bucket.starts_with(['.', '-'])
                || !made_of(&region, "-", 1..=64)
                || !(1..=128).contains(&key_id.len())
                || !key_id
                    .bytes()
                    .all(|b| b.is_ascii_graphic() && b != b'/' && b != b',')
            {
                return Err(BAD);
            }
            let bucket = entry.bucket;
            places.insert(
                name,
                Place {
                    origin,
                    host,
                    bucket,
                    region,
                    key_id,
                    secret,
                },
            );
        }
        let origins: Vec<_> = places.values().map(|p| p.origin.clone()).collect();
        Ok(Self {
            client: Client::open_in(&origins, private, &bare).map_err(|_| BAD)?,
            places,
            uploads: BTreeMap::new(),
            last: 0,
            streaming: None,
        })
    }

    fn place(&self, name: &str) -> Result<&Place> {
        self.places.get(name).ok_or("unknown")
    }

    /// The path, the signed headers and the address of a request.
    fn signed(&self, name: &str, ask: &Request) -> Result<(String, Vec<String>)> {
        let place = self.place(name)?;
        let secret = place.secret.read()?;
        let time = now();
        let signer = Signer {
            key_id: &place.key_id,
            secret: &secret,
            region: &place.region,
            time: &time,
        };
        let mut path = format!("/{}", place.bucket);
        if let Some(key) = ask.key {
            path = format!("{path}/{}", encode(key, true));
        }
        let query = sign::query(ask.query);
        let headers = signer.headers(
            ask.method,
            &place.host,
            &path,
            &query,
            ask.headers,
            &ask.body,
        )?;
        let mark = if query.is_empty() { "" } else { "?" };
        Ok((format!("{}{path}{mark}{query}", place.origin), headers))
    }

    fn send(
        &mut self,
        name: &str,
        ask: Request,
        millis: &str,
        flight: Option<&Arc<Flight>>,
    ) -> Result<Response> {
        let (url, headers) = self.signed(name, &ask)?;
        let (mut values, body) = self.client.signed(
            ask.method, &url, &headers, ask.body, millis, MAX_BYTES, flight,
        )?;
        let status = values
            .first()
            .and_then(|s| s.parse().ok())
            .ok_or("protocol")?;
        Ok(Response {
            status,
            headers: values.split_off(2),
            body,
        })
    }

    /// Any operation that answers in one frame.
    pub fn call(
        &mut self,
        fields: &[String],
        data: Option<Vec<u8>>,
        flight: Option<&Arc<Flight>>,
    ) -> Result<Frame> {
        let [op, name, millis, rest @ ..] = fields else {
            return Err("input");
        };
        self.place(name)?;
        number(millis, 900_000)?;
        let data = data.unwrap_or_default();
        let none = |values| Ok((values, None));
        match (op.as_str(), rest) {
            ("bucket.put", [key, kind]) => {
                self.put(name, checked_key(key)?, kind, data, millis, flight)?;
                none(vec![])
            }
            ("bucket.get", [key]) => {
                let ask = Request {
                    method: "GET",
                    key: Some(checked_key(key)?),
                    ..Default::default()
                };
                let reply = self.send(name, ask, millis, flight)?;
                if reply.success() {
                    let kind = reply.header("content-type").to_owned();
                    let modified = moment(reply.header("last-modified"));
                    return Ok((vec!["1".into(), kind, modified], Some(reply.body)));
                }
                match reply.refusal() {
                    "missing" => none(vec!["0".into()]),
                    code => Err(code),
                }
            }
            ("bucket.head", [key]) => {
                let ask = Request {
                    method: "HEAD",
                    key: Some(checked_key(key)?),
                    ..Default::default()
                };
                let reply = self.send(name, ask, millis, flight)?;
                if reply.success() {
                    let size = number(reply.header("content-length"), u64::MAX)
                        .map_or_else(|_| "0".into(), |n| n.to_string());
                    let kind = reply.header("content-type").to_owned();
                    let modified = moment(reply.header("last-modified"));
                    return none(vec!["1".into(), size, kind, modified]);
                }
                match reply.refusal() {
                    "missing" => none(vec!["0".into()]),
                    code => Err(code),
                }
            }
            ("bucket.list", [prefix, deep, token]) => {
                if !key_text(prefix) || !matches!(deep.as_str(), "0" | "1") {
                    return Err("input");
                }
                none(self.list(name, prefix, deep == "1", token, millis, flight)?)
            }
            ("bucket.delete", [key]) => {
                let ask = Request {
                    method: "DELETE",
                    key: Some(checked_key(key)?),
                    ..Default::default()
                };
                self.send(name, ask, millis, flight)?.done()?;
                none(vec![])
            }
            ("bucket.copy", [from, to]) => {
                let source = format!(
                    "/{}/{}",
                    self.place(name)?.bucket,
                    encode(checked_key(from)?, true)
                );
                let ask = Request {
                    method: "PUT",
                    key: Some(checked_key(to)?),
                    headers: &[("x-amz-copy-source", &source)],
                    ..Default::default()
                };
                self.send(name, ask, millis, flight)?.done()?;
                none(vec![])
            }
            ("bucket.create", []) => {
                // Some servers, AWS in us-east-1 among them, answer 200 when the
                // bucket is yours already, so it is looked for first. A key that
                // may not look goes on to ask.
                let look = Request {
                    method: "HEAD",
                    ..Default::default()
                };
                if self.send(name, look, millis, flight)?.success() {
                    return none(vec!["0".into()]);
                }
                let region = self.place(name)?.region.clone();
                let body = match region.as_str() {
                    "us-east-1" | "auto" => String::new(),
                    region => format!(
                        "<CreateBucketConfiguration \
                         xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\">\
                         <LocationConstraint>{region}</LocationConstraint>\
                         </CreateBucketConfiguration>"
                    ),
                };
                let ask = Request {
                    method: "PUT",
                    body: body.into_bytes(),
                    ..Default::default()
                };
                let reply = self.send(name, ask, millis, flight)?;
                if answer::text(&reply.text(), "Code").as_deref() == Some("BucketAlreadyOwnedByYou")
                {
                    return none(vec!["0".into()]);
                }
                reply.done()?;
                none(vec!["1".into()])
            }
            ("bucket.sign", [method, key, seconds]) => {
                if !matches!(method.as_str(), "GET" | "PUT") {
                    return Err("input");
                }
                none(vec![self.link(
                    name,
                    method,
                    checked_key(key)?,
                    number(seconds, MAX_LINK)?,
                )?])
            }
            ("bucket.add", [id, key, kind]) => {
                let id = self.add(name, id, checked_key(key)?, kind, data, millis, flight)?;
                none(vec![id])
            }
            ("bucket.finish", [id]) => {
                self.finish(name, id, millis, flight)?;
                none(vec![])
            }
            ("bucket.abort", [id]) => {
                let (_, upload) = self.take(name, id)?;
                self.discard(upload, millis);
                none(vec![])
            }
            _ => Err("input"),
        }
    }

    fn put(
        &mut self,
        name: &str,
        key: &str,
        kind: &str,
        body: Vec<u8>,
        millis: &str,
        flight: Option<&Arc<Flight>>,
    ) -> Result<()> {
        let kind = kind_of(key, kind);
        let ask = Request {
            method: "PUT",
            key: Some(key),
            headers: &[("content-type", &kind)],
            body,
            ..Default::default()
        };
        self.send(name, ask, millis, flight)?.done()
    }

    /// The token of the next page, then four fields for each entry.
    fn list(
        &mut self,
        name: &str,
        prefix: &str,
        deep: bool,
        token: &str,
        millis: &str,
        flight: Option<&Arc<Flight>>,
    ) -> Result<Vec<String>> {
        let mut query = vec![("list-type", "2"), ("max-keys", PAGE), ("prefix", prefix)];
        if !deep {
            query.push(("delimiter", "/"));
        }
        if !token.is_empty() {
            query.push(("continuation-token", token));
        }
        let ask = Request {
            method: "GET",
            query: &query,
            ..Default::default()
        };
        let reply = self.send(name, ask, millis, flight)?;
        if !reply.success() {
            return Err(reply.refusal());
        }
        let xml = std::str::from_utf8(&reply.body).map_err(|_| "protocol")?;
        if !xml.contains("<ListBucketResult") {
            return Err("protocol");
        }
        let next = match answer::text(xml, "IsTruncated").as_deref() {
            Some("true") => answer::text(xml, "NextContinuationToken").ok_or("protocol")?,
            _ => String::new(),
        };
        let mut values = vec![next];
        for folder in answer::elements(xml, "CommonPrefixes") {
            let key = answer::text(folder, "Prefix").ok_or("protocol")?;
            values.extend(["d".into(), key, "0".into(), String::new()]);
        }
        for file in answer::elements(xml, "Contents") {
            let key = answer::text(file, "Key").ok_or("protocol")?;
            let size = answer::text(file, "Size").ok_or("protocol")?;
            let modified = answer::text(file, "LastModified").unwrap_or_default();
            values.extend(["f".into(), key, size, moment(&modified)]);
        }
        Ok(values)
    }

    /// An address that opens one file without the key, for a while.
    fn link(&self, name: &str, method: &str, key: &str, seconds: u64) -> Result<String> {
        let place = self.place(name)?;
        let secret = place.secret.read()?;
        let time = now();
        let signer = Signer {
            key_id: &place.key_id,
            secret: &secret,
            region: &place.region,
            time: &time,
        };
        let path = format!("/{}/{}", place.bucket, encode(key, true));
        let query = signer.link(method, &place.host, &path, seconds)?;
        Ok(format!("{}{path}?{query}", place.origin))
    }

    fn take(&mut self, name: &str, id: &str) -> Result<(u64, Upload)> {
        let id = number(id, u64::MAX)?;
        if self.uploads.get(&id).is_none_or(|u| u.name != name) {
            return Err("gone");
        }
        Ok((id, self.uploads.remove(&id).ok_or("gone")?))
    }

    /// Takes a piece, and sends what is enough for a part. A failure ends the
    /// whole upload.
    #[allow(clippy::too_many_arguments)]
    fn add(
        &mut self,
        name: &str,
        id: &str,
        key: &str,
        kind: &str,
        data: Vec<u8>,
        millis: &str,
        flight: Option<&Arc<Flight>>,
    ) -> Result<String> {
        let (id, mut upload) = if id.is_empty() {
            // A run that failed leaves its upload here. The oldest goes.
            if self.uploads.len() >= MAX_UPLOADS
                && let Some((_, left)) = self.uploads.pop_first()
            {
                self.discard(left, millis);
            }
            self.last += 1;
            let upload = Upload {
                name: name.to_owned(),
                key: key.to_owned(),
                kind: kind.to_owned(),
                remote: None,
                buffer: vec![],
                tags: vec![],
            };
            (self.last, upload)
        } else {
            self.take(name, id)?
        };
        upload.buffer.extend_from_slice(&data);
        if upload.buffer.len() >= PART
            && let Err(code) = self.part(&mut upload, millis, flight)
        {
            self.discard(upload, millis);
            return Err(code);
        }
        self.uploads.insert(id, upload);
        Ok(id.to_string())
    }

    fn part(
        &mut self,
        upload: &mut Upload,
        millis: &str,
        flight: Option<&Arc<Flight>>,
    ) -> Result<()> {
        if upload.tags.len() >= MAX_PARTS {
            return Err("limit");
        }
        let remote = match &upload.remote {
            Some(remote) => remote.clone(),
            None => {
                let kind = kind_of(&upload.key, &upload.kind);
                let ask = Request {
                    method: "POST",
                    key: Some(&upload.key),
                    query: &[("uploads", "")],
                    headers: &[("content-type", &kind)],
                    ..Default::default()
                };
                let reply = self.send(&upload.name, ask, millis, flight)?;
                reply.done()?;
                let remote = answer::text(&reply.text(), "UploadId").ok_or("protocol")?;
                upload.remote = Some(remote.clone());
                remote
            }
        };
        let number = (upload.tags.len() + 1).to_string();
        let ask = Request {
            method: "PUT",
            key: Some(&upload.key),
            query: &[("partNumber", &number), ("uploadId", &remote)],
            body: std::mem::take(&mut upload.buffer),
            ..Default::default()
        };
        let reply = self.send(&upload.name, ask, millis, flight)?;
        reply.done()?;
        let tag = reply.header("etag");
        if tag.is_empty() || tag.contains(['<', '&']) {
            return Err("protocol");
        }
        upload.tags.push(tag.to_owned());
        Ok(())
    }

    fn finish(
        &mut self,
        name: &str,
        id: &str,
        millis: &str,
        flight: Option<&Arc<Flight>>,
    ) -> Result<()> {
        let (_, mut upload) = self.take(name, id)?;
        if upload.remote.is_none() {
            let body = std::mem::take(&mut upload.buffer);
            return self.put(name, &upload.key, &upload.kind, body, millis, flight);
        }
        let done = self.complete(&mut upload, millis, flight);
        if done.is_err() {
            self.discard(upload, millis);
        }
        done
    }

    fn complete(
        &mut self,
        upload: &mut Upload,
        millis: &str,
        flight: Option<&Arc<Flight>>,
    ) -> Result<()> {
        if !upload.buffer.is_empty() {
            self.part(upload, millis, flight)?;
        }
        let parts: String = upload
            .tags
            .iter()
            .enumerate()
            .map(|(i, tag)| {
                format!(
                    "<Part><PartNumber>{}</PartNumber><ETag>{tag}</ETag></Part>",
                    i + 1
                )
            })
            .collect();
        let remote = upload.remote.clone().ok_or("protocol")?;
        let ask = Request {
            method: "POST",
            key: Some(&upload.key),
            query: &[("uploadId", &remote)],
            body: format!("<CompleteMultipartUpload>{parts}</CompleteMultipartUpload>")
                .into_bytes(),
            ..Default::default()
        };
        self.send(&upload.name, ask, millis, flight)?.done()
    }

    /// Frees the parts on the server, as far as it lets us.
    fn discard(&mut self, upload: Upload, millis: &str) {
        if let Some(remote) = &upload.remote {
            let ask = Request {
                method: "DELETE",
                key: Some(&upload.key),
                query: &[("uploadId", remote)],
                ..Default::default()
            };
            let _ = self.send(&upload.name, ask, millis, None);
        }
    }

    /// Starts `bucket.download`, an answer that the host takes in parts.
    pub fn open_parts(&mut self, fields: &[String], flight: Arc<Flight>) -> Result<Frame> {
        let [_, name, key, limit] = fields else {
            return Err("input");
        };
        let ask = Request {
            method: "GET",
            key: Some(checked_key(key)?),
            ..Default::default()
        };
        let (url, headers) = self.signed(name, &ask)?;
        let mut download = vec!["http.download".to_owned(), url, limit.clone()];
        download.extend(headers);
        self.streaming = Some(flight.id());
        self.client.open_parts(&download, flight)
    }

    pub fn streaming(&self, id: u64) -> bool {
        self.streaming == Some(id)
    }

    pub fn next_part(&mut self, id: u64) -> Result<Frame> {
        self.client.next_part(id)
    }

    pub fn stop_parts(&mut self) {
        self.streaming = None;
        self.client.stop_parts();
    }
}

fn now() -> String {
    let since = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    sign::stamp(since.as_secs())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(change: impl FnOnce(&mut serde_json::Value)) -> Result<Buckets> {
        let mut value = serde_json::json!({
            "origin": "https://s3.example.org", "bucket": "shop-files",
            "keyId": "ID", "secret": "SECRET"
        });
        change(&mut value);
        let entry = serde_json::from_value(value).map_err(|_| BAD)?;
        Buckets::open(BTreeMap::from([("files".to_owned(), entry)]), false, &[])
    }

    fn fields(values: &[&str]) -> Vec<String> {
        values.iter().map(|s| (*s).to_owned()).collect()
    }

    #[test]
    fn settings_are_checked() {
        assert!(entry(|_| {}).is_ok());
        for (name, bad) in [
            ("origin", "http://s3.example.org"),
            ("origin", "https://s3.example.org/shop"),
            ("origin", "https://user@s3.example.org"),
            ("bucket", "Shop"),
            ("bucket", "a/b"),
            ("bucket", ".."),
            ("region", "us east"),
            ("keyId", "a/b"),
            ("keyId", ""),
            ("secret", ""),
            ("secretFile", "/two/secrets"),
            ("extra", "x"),
        ] {
            assert!(entry(|v| v[name] = bad.into()).is_err(), "{name} {bad}");
        }
        assert!(entry(|v| v["origin"] = "http://127.0.0.1:9000".into()).is_ok());
    }

    #[test]
    fn a_program_cannot_leave_its_bucket() {
        let mut buckets = entry(|_| {}).unwrap();
        for key in [
            "",
            "/a",
            "../b",
            "a/../../b",
            "a/.",
            "a\nb",
            &"k".repeat(1025),
        ] {
            let args = fields(&["bucket.get", "files", "4000", key]);
            assert_eq!(
                buckets.call(&args, None, None).err(),
                Some("input"),
                "{key:?}"
            );
        }
        let other = fields(&["bucket.get", "other", "4000", "a"]);
        assert_eq!(buckets.call(&other, None, None).err(), Some("unknown"));
        for bad in [
            &["bucket.sign", "files", "4000", "DELETE", "a", "60"][..],
            &["bucket.sign", "files", "4000", "GET", "a", "604801"],
            &["bucket.sign", "files", "4000", "GET", "a", "0"],
            &["bucket.get", "files", "0", "a"],
            &["bucket.drop", "files", "4000"],
        ] {
            assert_eq!(buckets.call(&fields(bad), None, None).err(), Some("input"));
        }
        let finish = fields(&["bucket.finish", "files", "4000", "7"]);
        assert_eq!(buckets.call(&finish, None, None).err(), Some("gone"));
    }

    #[test]
    fn uploads_that_were_left_do_not_pile_up() {
        let mut buckets = entry(|_| {}).unwrap();
        let start = fields(&["bucket.add", "files", "4000", "", "a", ""]);
        for n in 1..=MAX_UPLOADS + 2 {
            let reply = buckets.call(&start, Some(vec![0; 3]), None).unwrap();
            assert_eq!(reply.0, [n.to_string()]);
        }
        assert_eq!(buckets.uploads.len(), MAX_UPLOADS);
        let first = fields(&["bucket.finish", "files", "4000", "1"]);
        assert_eq!(buckets.call(&first, None, None).err(), Some("gone"));
    }

    #[test]
    fn a_link_names_the_file_and_not_the_secret() {
        let mut buckets = entry(|_| {}).unwrap();
        let args = fields(&["bucket.sign", "files", "4000", "GET", "a b/c?.pdf", "60"]);
        let link = buckets.call(&args, None, None).unwrap().0.remove(0);
        assert!(link.starts_with("https://s3.example.org/shop-files/a%20b/c%3F.pdf?"));
        assert!(link.contains("X-Amz-Expires=60&"));
        assert!(!link.contains("SECRET"));
    }

    #[test]
    fn dates_of_headers_and_lists() {
        assert_eq!(
            moment("Wed, 21 Oct 2015 07:28:00 GMT"),
            "2015-10-21T07:28:00Z"
        );
        assert_eq!(moment("2009-10-12T17:50:30.000Z"), "2009-10-12T17:50:30Z");
        assert_eq!(moment("yesterday"), "");
        assert_eq!(kind_of("a/b.PDF", ""), "application/pdf");
        assert_eq!(kind_of("a.b/c", ""), "application/octet-stream");
    }
}
