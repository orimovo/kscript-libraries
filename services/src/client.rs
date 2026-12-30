//! Per-worker, origin-scoped HTTP transport. All callers, including raw
//! service messages, go through the same checks before opening a connection.
mod later;
pub(crate) mod web;

pub(crate) use later::Later;

use crate::{
    flight::{CANCELLED, Flight},
    private::Secret,
};
use reqwest::{
    Method, Url,
    header::{HeaderMap, HeaderName, HeaderValue},
};
use std::{
    collections::BTreeSet,
    error::Error,
    future::{Future, poll_fn},
    net::IpAddr,
    pin::pin,
    sync::Arc,
    task::Poll,
    time::{Duration, Instant},
};
use tokio::{
    runtime::{Builder, Runtime},
    sync::Notify,
    time::timeout,
};

const MAX_BODY: usize = 512 * 1024;
/// A body of bytes, in either direction. It is one value of a program.
const MAX_BYTES: usize = 1 << 20;
/// An answer that the host takes in parts goes into a file.
const MAX_FILE: u64 = 4 << 30;
const PART: usize = 256 * 1024;
/// A body that arrives in pieces, so that it can be larger than one value.
const MAX_HELD: usize = 64 << 20;
/// For a request that a script waits for.
const LONGEST: usize = 900_000;
/// The longest wait before the next try.
const MAX_PAUSE: usize = 60_000;
/// An origin that sends nothing for this long is not waited for.
const STALL: Duration = Duration::from_secs(5);
/// How long a part that has something waits for more.
const GATHER: Duration = Duration::from_millis(200);
const MAX_HEADERS: usize = 64;
const MAX_FIELD: usize = 8192;
const MAX_HEADER_BYTES: usize = 32 * 1024;
type Result<T> = std::result::Result<T, &'static str>;

pub struct Client {
    origins: BTreeSet<String>,
    /// `anyPublicOrigin` of the settings: which addresses a request to an
    /// unlisted origin may reach. Without it there is no such request.
    anywhere: Option<fn(IpAddr) -> bool>,
    /// Listed names that may be asked over plain HTTP, with `privateNetwork`.
    /// Each has to resolve to private addresses only, at every connection.
    beside: Arc<BTreeSet<String>>,
    /// Listed origins that `allowPlainHttp` of the application names: plain
    /// HTTP to any host, without the private network and its address check.
    bare: BTreeSet<String>,
    proxy: Option<Proxy>,
    /// The clients go after a stopped read. The runtime stays: it limits the
    /// threads that wait for the resolver.
    transport: Option<(Runtime, Transports)>,
    parts: Option<Parts>,
    /// The body of the next `http.send`, as far as it has arrived.
    held: Vec<u8>,
}

/// The listed and the unlisted origins have a client each, so that a
/// connection to a listed address is never used again for an unlisted one.
#[derive(Default)]
struct Transports {
    listed: Option<reqwest::Client>,
    open: Option<reqwest::Client>,
}

/// `proxy` of the settings, with where its name and password are.
#[derive(Clone)]
struct Proxy {
    address: String,
    sign_in: Option<Arc<Secret>>,
}

/// An answer that the host takes in parts.
struct Parts {
    flight: Arc<Flight>,
    response: reqwest::Response,
    /// What the origin has sent and the host has not asked for yet.
    ahead: Vec<u8>,
    ended: bool,
    left: u64,
}

impl Parts {
    async fn next(&mut self) -> Result<Vec<u8>> {
        let mut data = std::mem::take(&mut self.ahead);
        let since = Instant::now();
        while !self.ended && data.len() < PART {
            let patience = if data.is_empty() {
                STALL.min(self.flight.left())
            } else {
                GATHER.saturating_sub(since.elapsed())
            };
            let chunk = match timeout(patience, self.response.chunk()).await {
                Ok(chunk) => chunk.map_err(|_| "network")?,
                Err(_) if data.is_empty() => return Err("timeout"),
                Err(_) => break,
            };
            let Some(chunk) = chunk else {
                self.ended = true;
                break;
            };
            self.left = self.left.checked_sub(chunk.len() as u64).ok_or("limit")?;
            data.extend_from_slice(&chunk);
        }
        if data.len() > PART {
            self.ahead = data.split_off(PART);
        }
        Ok(data)
    }
}

/// What to ask an origin for, before any of it is checked.
struct Ask<'a> {
    method: &'a str,
    url: &'a str,
    timeout: &'a str,
    limit: usize,
    body: Vec<u8>,
    headers: &'a [String],
}

/// The same after it was checked.
struct Checked {
    method: Method,
    url: Url,
    headers: HeaderMap,
    duration: Duration,
    /// The origin is not listed, so only a public address may answer.
    open: bool,
}

impl Client {
    #[cfg(test)]
    pub fn open(origins: &[String]) -> Result<Self> {
        Self::open_in(origins, false, &[])
    }

    /// `private` is `privateNetwork` of the settings. `bare` are the entries of
    /// `allowPlainHttp` of the application, which the host passes on.
    pub fn open_in(origins: &[String], private: bool, bare: &[String]) -> Result<Self> {
        if origins.len() > 128 {
            return Err("invalid_origin");
        }
        let mut allowed = BTreeSet::new();
        let mut beside = BTreeSet::new();
        let mut unchecked = BTreeSet::new();
        for origin in origins {
            let named = bare.iter().any(|entry| entry == origin);
            let url = match named {
                true => written(origin),
                false => address_in(origin, private),
            }
            .map_err(|_| "invalid_origin")?;
            if named && url.scheme() == "http" {
                unchecked.insert(url.origin().ascii_serialization());
            } else if url.scheme() == "http"
                && let Some(name) = url.domain()
            {
                beside.insert(name.to_owned());
            }
            // Check the raw input too. URL parsing can normalize '/a/..' to '/'.
            let authority = origin.split_once("://").ok_or("invalid_origin")?.1;
            if authority
                .strip_suffix('/')
                .unwrap_or(authority)
                .contains(['/', '?'])
            {
                return Err("invalid_origin");
            }
            allowed.insert(url.origin().ascii_serialization());
        }
        Ok(Self {
            origins: allowed,
            anywhere: None,
            beside: Arc::new(beside),
            bare: unchecked,
            proxy: None,
            transport: None,
            parts: None,
            held: Vec::new(),
        })
    }

    /// Lets an unlisted HTTPS origin with a public address be called.
    pub fn any_public(mut self) -> Result<Self> {
        // A proxy looks a name up itself, so its addresses cannot be checked.
        if self.proxy.is_some() {
            return Err("configuration");
        }
        self.anywhere = Some(web::reachable);
        Ok(self)
    }

    /// Sends HTTPS requests through a proxy. TLS stays end to end: the proxy
    /// only carries the connection (`CONNECT`).
    pub fn through(mut self, address: &str, sign_in: Option<Secret>) -> Result<Self> {
        if self.anywhere.is_some() {
            return Err("configuration");
        }
        let url = Url::parse(address).map_err(|_| "configuration")?;
        // A name or password belongs in `sign_in`, never in the address.
        if !address.bytes().all(|b| b.is_ascii_graphic())
            || address.contains(['@', '?', '#', '\\'])
            || url.scheme() != "http"
            || url.host_str().is_none()
            || url.path() != "/"
        {
            return Err("configuration");
        }
        if let Some(secret) = &sign_in {
            proxy_sign_in(secret)?;
        }
        self.proxy = Some(Proxy {
            address: url.to_string(),
            sign_in: sign_in.map(Arc::new),
        });
        Ok(self)
    }

    /// The HTTP client of a request: to a listed origin, or to any public one.
    fn builder(&self, open: bool) -> Result<reqwest::ClientBuilder> {
        let builder = http_client();
        if open {
            let allowed = self.anywhere.ok_or("denied")?;
            return Ok(builder.dns_resolver(Arc::new(web::Public(allowed))));
        }
        // The addresses that were checked are the ones connected to.
        let builder = match self.beside.is_empty() {
            true => builder,
            false => builder.dns_resolver(Arc::new(web::Beside(self.beside.clone()))),
        };
        let Some(proxy) = &self.proxy else {
            return Ok(builder);
        };
        let mut through = reqwest::Proxy::https(&proxy.address)
            .map_err(|_| "unavailable")?
            // This machine is not behind the proxy.
            .no_proxy(reqwest::NoProxy::from_string("localhost,127.0.0.1,::1"));
        if let Some(secret) = &proxy.sign_in {
            let (name, password) = proxy_sign_in(secret)?;
            through = through.basic_auth(&name, &password);
        }
        Ok(builder.proxy(through))
    }

    #[cfg(test)]
    fn call(&mut self, fields: &[String]) -> Result<Vec<String>> {
        self.run(fields, None)
    }

    pub fn run(&mut self, fields: &[String], flight: Option<&Arc<Flight>>) -> Result<Vec<String>> {
        if let [op, body, pointer] = fields
            && op == "http.jsonString"
        {
            if body.len() > MAX_BODY || pointer.len() > MAX_FIELD {
                return Err("limit");
            }
            if (!pointer.is_empty() && !pointer.starts_with('/'))
                || pointer
                    .split('~')
                    .skip(1)
                    .any(|s| !s.starts_with(['0', '1']))
            {
                return Err("input");
            }
            // No transport, URL, logging or dynamic evaluation. Only return
            // an exact JSON string. Reject arrays, objects and scalar coercions.
            let data: serde_json::Value = serde_json::from_str(body).map_err(|_| "protocol")?;
            let value = data
                .pointer(pointer)
                .and_then(serde_json::Value::as_str)
                .ok_or("field")?;
            return Ok(vec![value.to_owned()]);
        }
        let [op, method, url, timeout, limit, body, headers @ ..] = fields else {
            return Err("input");
        };
        if op != "http.request" {
            return Err("input");
        }
        if body.len() > MAX_BODY {
            return Err("limit");
        }
        let ask = Ask {
            method,
            url,
            timeout,
            limit: number(limit, MAX_BODY)?,
            body: body.clone().into_bytes(),
            headers,
        };
        let (mut values, data) = self.send(ask, flight)?;
        values[1] = String::from_utf8(data).map_err(|_| "encoding")?;
        Ok(values)
    }

    /// As `http.request` with the body behind the fields, in both directions.
    /// The place of the text stays empty.
    pub fn bytes(
        &mut self,
        fields: &[String],
        data: Vec<u8>,
        flight: Option<&Arc<Flight>>,
    ) -> Result<(Vec<String>, Option<Vec<u8>>)> {
        let [_, method, url, timeout, limit, text, headers @ ..] = fields else {
            return Err("input");
        };
        if !text.is_empty() {
            return Err("input");
        }
        let ask = Ask {
            method,
            url,
            timeout,
            limit: number(limit, MAX_BYTES)?,
            body: data,
            headers,
        };
        let (values, data) = self.send(ask, flight)?;
        Ok((values, Some(data)))
    }

    /// Takes a piece of a body that `http.startHeld` sends, or drops them all.
    pub fn hold(&mut self, op: &str, data: Vec<u8>) -> Result<Vec<String>> {
        match op {
            "http.add" if data.len() <= MAX_HELD - self.held.len() => {
                self.held.extend_from_slice(&data);
                Ok(vec![self.held.len().to_string()])
            }
            "http.add" => {
                self.held = Vec::new();
                Err("limit")
            }
            "http.drop" if data.is_empty() => {
                self.held = Vec::new();
                Ok(vec![])
            }
            _ => Err("input"),
        }
    }

    /// The pieces so far. They go into one request only.
    pub fn take_held(&mut self) -> Vec<u8> {
        std::mem::take(&mut self.held)
    }

    /// For `bucket`: a request that it built and signed, to one of the origins
    /// of its own settings.
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn signed(
        &mut self,
        method: &str,
        url: &str,
        headers: &[String],
        body: Vec<u8>,
        timeout: &str,
        limit: usize,
        flight: Option<&Arc<Flight>>,
    ) -> Result<(Vec<String>, Vec<u8>)> {
        let ask = Ask {
            method,
            url,
            timeout,
            limit,
            body,
            headers,
        };
        self.send_within(ask, LONGEST, flight)
    }

    /// The status, an empty text and the headers, then the body.
    fn send(&mut self, ask: Ask, flight: Option<&Arc<Flight>>) -> Result<(Vec<String>, Vec<u8>)> {
        self.send_within(ask, 4000, flight)
    }

    fn send_within(
        &mut self,
        ask: Ask,
        longest: usize,
        flight: Option<&Arc<Flight>>,
    ) -> Result<(Vec<String>, Vec<u8>)> {
        let Checked {
            method,
            url,
            headers,
            duration,
            open,
        } = self.checked(&ask, longest)?;
        self.stop_parts();
        let (runtime, client) = self.transport(open)?;
        let request = client.request(method, url).headers(headers).body(ask.body);
        // One timer covers DNS, connect, TLS, upload and every response
        // chunk. Reading another byte never resets the budget.
        let work = |duration| async move {
            timeout(duration, exchange(request, ask.limit))
                .await
                .map_err(|_| "timeout")?
        };
        let Some(flight) = flight else {
            return runtime.block_on(work(duration));
        };
        let result = during(runtime, flight, work(duration.min(flight.left())));
        if matches!(result, Err(CANCELLED | "timeout")) {
            self.disconnect();
        }
        result
    }

    fn checked(&self, ask: &Ask, longest: usize) -> Result<Checked> {
        let known = matches!(
            ask.method,
            "GET" | "HEAD" | "POST" | "PUT" | "PATCH" | "DELETE" | "OPTIONS"
        );
        if !known || (!ask.body.is_empty() && matches!(ask.method, "GET" | "HEAD")) {
            return Err("input");
        }
        let (url, open) = self.allowed(ask.url)?;
        Ok(Checked {
            url,
            open,
            duration: Duration::from_millis(number(ask.timeout, longest)? as u64),
            method: Method::from_bytes(ask.method.as_bytes()).map_err(|_| "input")?,
            headers: request_headers(ask.headers)?,
        })
    }

    /// Starts an answer that the host takes in parts, and stops the last one.
    /// Bytes behind the values say that parts follow. They do for a status of
    /// 200 to 299 only.
    pub fn open_parts(
        &mut self,
        fields: &[String],
        flight: Arc<Flight>,
    ) -> Result<(Vec<String>, Option<Vec<u8>>)> {
        self.stop_parts();
        let [op, url, limit, headers @ ..] = fields else {
            return Err("input");
        };
        if op != "http.download" {
            return Err("input");
        }
        let left = limit.parse::<u64>().map_err(|_| "input")?;
        if !(1..=MAX_FILE).contains(&left) || *limit != left.to_string() {
            return Err("input");
        }
        let (url, open) = self.allowed(url)?;
        let headers = request_headers(headers)?;
        let (runtime, client) = self.transport(open)?;
        let request = client.get(url).headers(headers);
        let left_to_it = flight.left();
        let work = async move {
            timeout(left_to_it, begin(request, left))
                .await
                .map_err(|_| "timeout")?
        };
        match during(runtime, &flight, work) {
            Ok((values, response)) if response.status().is_success() => {
                self.parts = Some(Parts {
                    flight,
                    response,
                    ahead: Vec::new(),
                    ended: false,
                    left,
                });
                Ok((values, Some(Vec::new())))
            }
            other => {
                let answer = other.map(|(values, _)| (values, None));
                self.disconnect();
                flight.finish(answer)
            }
        }
    }

    /// The next part of that answer, or no bytes after its last.
    pub fn next_part(&mut self, id: u64) -> Result<(Vec<String>, Option<Vec<u8>>)> {
        if self.parts.as_ref().is_none_or(|p| p.flight.id() != id) {
            return Err("not_running");
        }
        let mut parts = self.parts.take().ok_or("not_running")?;
        let flight = Arc::clone(&parts.flight);
        let runtime = self.runtime()?;
        match during(runtime, &flight, parts.next()) {
            Ok(data) if data.is_empty() => flight.finish(Ok((vec![], None))),
            Ok(data) => {
                self.parts = Some(parts);
                Ok((vec![], Some(data)))
            }
            Err(code) => {
                drop(parts);
                self.disconnect();
                flight.finish(Err(code))
            }
        }
    }

    pub fn stop_parts(&mut self) {
        if self.parts.take().is_some() {
            self.disconnect();
        }
    }

    /// The URL, and whether its origin is not listed.
    fn allowed(&self, raw: &str) -> Result<(Url, bool)> {
        if raw.len() > MAX_FIELD {
            return Err("limit");
        }
        let url = written(raw)?;
        let origin = url.origin().ascii_serialization();
        if self.bare.contains(&origin) {
            return Ok((url, false));
        }
        let url = address_in(raw, !self.beside.is_empty())?;
        if self.origins.contains(&origin) {
            return Ok((url, false));
        }
        let allowed = self.anywhere.ok_or("denied")?;
        if url.scheme() != "https" {
            return Err("denied");
        }
        // An address needs no lookup, so the resolver never sees it.
        let host = url.host_str().ok_or("input")?;
        if let Ok(ip) = host.trim_matches(['[', ']']).parse::<IpAddr>()
            && !allowed(ip)
        {
            return Err("denied");
        }
        Ok((url, true))
    }

    /// Workers that never make an HTTP request pay no TLS or runtime setup.
    fn runtime(&mut self) -> Result<&Runtime> {
        if self.transport.is_none() {
            let runtime = Builder::new_current_thread()
                .enable_all()
                .max_blocking_threads(2)
                .build()
                .map_err(|_| "unavailable")?;
            self.transport = Some((runtime, Transports::default()));
        }
        let (runtime, _) = self.transport.as_ref().ok_or("unavailable")?;
        Ok(runtime)
    }

    fn transport(&mut self, open: bool) -> Result<(&Runtime, &reqwest::Client)> {
        self.runtime()?;
        let missing = match &self.transport {
            Some((_, made)) if open => made.open.is_none(),
            Some((_, made)) => made.listed.is_none(),
            None => return Err("unavailable"),
        };
        let built = if missing {
            Some(self.builder(open)?.build().map_err(|_| "unavailable")?)
        } else {
            None
        };
        let (runtime, made) = self.transport.as_mut().ok_or("unavailable")?;
        let slot = if open {
            &mut made.open
        } else {
            &mut made.listed
        };
        if built.is_some() {
            *slot = built;
        }
        Ok((runtime, slot.as_ref().ok_or("unavailable")?))
    }

    /// The task that owns the socket only runs inside `block_on`. Without
    /// this the origin would keep an open connection until the next call.
    fn disconnect(&mut self) {
        if let Some((runtime, made)) = &mut self.transport {
            *made = Transports::default();
            runtime.block_on(async { tokio::time::sleep(Duration::from_millis(1)).await });
        }
    }
}

/// Runs `work` until it is done, or nothing if the flight is stopped.
fn during<T>(
    runtime: &Runtime,
    flight: &Flight,
    work: impl Future<Output = Result<T>>,
) -> Result<T> {
    let stop = Arc::new(Notify::new());
    let wake = Arc::clone(&stop);
    let (result, stopped) = flight.during(
        move || wake.notify_one(),
        || {
            runtime.block_on(async {
                let mut work = pin!(work);
                let mut stop = pin!(stop.notified());
                poll_fn(|cx| match stop.as_mut().poll(cx) {
                    Poll::Ready(()) => Poll::Ready(Err(CANCELLED)),
                    Poll::Pending => work.as_mut().poll(cx),
                })
                .await
            })
        },
    )?;
    if stopped { Err(CANCELLED) } else { result }
}

impl Drop for Client {
    fn drop(&mut self) {
        if let Some((runtime, _)) = self.transport.take() {
            // An OS resolver call may outlive its deadline.
            runtime.shutdown_background();
        }
    }
}

/// A wait before another try, for a language that cannot sleep.
pub(crate) fn pause(millis: &str) -> Result<()> {
    let millis = number(millis, MAX_PAUSE)?;
    std::thread::sleep(Duration::from_millis(millis as u64));
    Ok(())
}

pub(crate) fn http_client() -> reqwest::ClientBuilder {
    reqwest::Client::builder()
        .http1_only()
        // Some servers refuse a request without a name. A caller's own header wins.
        .user_agent("KScript")
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .retry(reqwest::retry::never())
        .pool_max_idle_per_host(1)
        .pool_idle_timeout(Duration::from_secs(30))
}

/// `name:password`, read at each use of the proxy.
fn proxy_sign_in(secret: &Secret) -> Result<(String, String)> {
    let text = secret.read()?;
    let (name, password) = text.split_once(':').ok_or("configuration")?;
    Ok((name.to_owned(), password.to_owned()))
}

/// Why a request got no answer at all.
fn unsent(error: reqwest::Error) -> &'static str {
    if web::refused(&error) {
        "denied"
    } else {
        "network"
    }
}

/// Whether a key can go into a header as it is.
pub(super) fn header(key: &str) -> bool {
    key.bytes().all(|b| b.is_ascii_graphic())
}

/// Why no connection was made.
pub(super) fn unreached(error: &reqwest::Error) -> &'static str {
    let mut cause: Option<&(dyn Error + 'static)> = error.source();
    while let Some(inner) = cause {
        let wrapped = inner.downcast_ref::<std::io::Error>();
        let wrapped = wrapped.and_then(|error| error.get_ref());
        if inner.is::<rustls::Error>() || wrapped.is_some_and(|e| e.is::<rustls::Error>()) {
            return "tls";
        }
        cause = inner.source();
    }
    if error.is_timeout() {
        "timeout"
    } else {
        "network"
    }
}

fn number(text: &str, max: usize) -> Result<usize> {
    let n = text.parse::<usize>().map_err(|_| "input")?;
    if !(1..=max).contains(&n) || text != n.to_string() {
        return Err("input");
    }
    Ok(n)
}

// Accept only explicit ASCII URLs. Reject ambiguous authority spellings
// (userinfo, shorthand IPv4, escaped hosts) before checking the origin.
pub(super) fn address(raw: &str) -> Result<Url> {
    address_in(raw, false)
}

/// `address`, where `private` also lets a name be asked over plain HTTP. What
/// the name resolves to is checked when it is connected to.
pub(super) fn address_in(raw: &str, private: bool) -> Result<Url> {
    let url = written(raw)?;
    let host = url.host_str().ok_or("input")?;
    let allowed = match host.trim_matches(['[', ']']).parse::<IpAddr>() {
        Ok(ip) => ip.is_loopback(),
        Err(_) => private,
    };
    if url.scheme() == "http" && !allowed {
        return Err("denied");
    }
    Ok(url)
}

/// Every rule of an address but the one about where plain HTTP may go.
pub(super) fn written(raw: &str) -> Result<Url> {
    if !raw.bytes().all(|b| b.is_ascii_graphic()) || raw.contains(['#', '\\']) {
        return Err("input");
    }
    for part in raw.split('%').skip(1) {
        if part.len() < 2 || !part.as_bytes()[..2].iter().all(u8::is_ascii_hexdigit) {
            return Err("input");
        }
    }
    let (scheme, rest) = raw.split_once("://").ok_or("input")?;
    if !matches!(scheme, "http" | "https") {
        return Err("input");
    }
    let authority = rest.split(['/', '?']).next().ok_or("input")?;
    let url = Url::parse(raw).map_err(|_| "input")?;
    let host = url.host_str().ok_or("input")?;
    let port = url.port_or_known_default().ok_or("input")?;
    if port == 0
        || !(authority.eq_ignore_ascii_case(host)
            || authority.eq_ignore_ascii_case(&format!("{host}:{port}")))
    {
        return Err("input");
    }
    let ip = host.trim_matches(['[', ']']).parse::<IpAddr>();
    if ip.is_err()
        && (host.len() > 253
            || host.split('.').any(|label| {
                label.is_empty()
                    || label.len() > 63
                    || label.starts_with('-')
                    || label.ends_with('-')
                    || !label
                        .bytes()
                        .all(|b| b == b'-' || b.is_ascii_alphanumeric())
            }))
    {
        return Err("input");
    }
    Ok(url)
}

fn request_headers(fields: &[String]) -> Result<HeaderMap> {
    if !fields.len().is_multiple_of(2) {
        return Err("input");
    }
    if fields.len() > 2 * MAX_HEADERS {
        return Err("limit");
    }
    let mut headers = HeaderMap::new();
    let mut total = 0;
    for pair in fields.chunks_exact(2) {
        let len = pair[0].len() + pair[1].len();
        total += len;
        if len > MAX_FIELD || total > MAX_HEADER_BYTES {
            return Err("limit");
        }
        let name = HeaderName::from_bytes(pair[0].as_bytes()).map_err(|_| "input")?;
        let value = HeaderValue::from_str(&pair[1]).map_err(|_| "input")?;
        if headers.contains_key(&name)
            || !pair[1].is_ascii()
            || name.as_str().starts_with("proxy-")
            || matches!(
                name.as_str(),
                "host"
                    | "connection"
                    | "content-length"
                    | "transfer-encoding"
                    | "trailer"
                    | "te"
                    | "upgrade"
                    | "keep-alive"
                    | "expect"
                    | "accept-encoding"
            )
        {
            return Err("input");
        }
        headers.insert(name, value);
    }
    Ok(headers)
}

/// The status, an empty text and the headers of an answer that is not read yet.
async fn begin(
    request: reqwest::RequestBuilder,
    limit: u64,
) -> Result<(Vec<String>, reqwest::Response)> {
    let response = request.send().await.map_err(unsent)?;
    let status = response.status().as_u16();
    if !(200..=599).contains(&status) {
        return Err("protocol");
    }
    if response.content_length().is_some_and(|n| n > limit)
        || response.headers().len() > MAX_HEADERS
    {
        return Err("limit");
    }
    let mut values = vec![status.to_string(), String::new()];
    let mut total = 0;
    for (name, value) in response.headers() {
        let len = name.as_str().len() + value.len();
        total += len;
        if len > MAX_FIELD || total > MAX_HEADER_BYTES {
            return Err("limit");
        }
        let value = value.to_str().map_err(|_| "protocol")?;
        if name == "content-encoding" && !value.eq_ignore_ascii_case("identity") {
            return Err("encoding");
        }
        values.push(name.to_string());
        values.push(value.to_owned());
    }
    Ok((values, response))
}

async fn exchange(
    request: reqwest::RequestBuilder,
    limit: usize,
) -> Result<(Vec<String>, Vec<u8>)> {
    let (values, mut response) = begin(request, limit as u64).await?;
    let mut data = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| "network")? {
        if chunk.len() > limit - data.len() {
            return Err("limit");
        }
        data.extend_from_slice(&chunk);
    }
    Ok((values, data))
}

#[cfg(test)]
#[path = "../../tests/client_tls.rs"]
mod tls;

#[cfg(test)]
#[path = "../../tests/client_public.rs"]
mod public;

#[cfg(test)]
mod tests {
    use super::*;

    fn fields(values: &[&str]) -> Vec<String> {
        values.iter().map(|s| (*s).to_owned()).collect()
    }

    #[test]
    fn a_name_is_asked_over_plain_http_only_where_the_network_is_private() {
        let listed = ["http://search.invalid:7700".to_owned()];
        assert!(Client::open(&listed).is_err());
        let client = Client::open_in(&listed, true, &[]).unwrap();
        assert!(client.beside.contains("search.invalid"));
        assert!(client.allowed("http://search.invalid:7700/indexes").is_ok());
        // Only a listed one, and no address of another machine.
        assert_eq!(
            client.allowed("http://other.invalid/").unwrap_err(),
            "denied"
        );
        for raw in [
            "http://10.0.0.5/",
            "http://93.184.216.34/",
            "http://[fd00::1]/",
        ] {
            assert!(
                Client::open_in(&[raw.to_owned()], true, &[]).is_err(),
                "{raw}"
            );
        }
        assert!(Client::open_in(&["http://127.0.0.1:9000".to_owned()], false, &[]).is_ok());

        // `allowPlainHttp` names it, and then neither rule holds for it.
        let listed = [
            "http://10.0.0.5:9000".to_owned(),
            "http://far.invalid".to_owned(),
        ];
        assert!(Client::open_in(&listed, false, &[]).is_err());
        let named = [listed[0].clone(), listed[1].clone()];
        let client = Client::open_in(&listed, false, &named).unwrap();
        assert!(client.allowed("http://10.0.0.5:9000/x").is_ok());
        assert!(client.allowed("http://far.invalid/x").is_ok());
        // Another port of it is another origin.
        assert_eq!(
            client.allowed("http://10.0.0.5:9001/").unwrap_err(),
            "denied"
        );
        // An entry that is not listed gives nothing.
        assert!(Client::open_in(&listed[..1], false, &named[1..]).is_err());
    }

    #[test]
    fn json_strings_are_bounded_and_do_not_start_a_transport() {
        let mut client = Client::open(&["https://example.org".into()]).unwrap();
        let body = r#"{"x/y":[{"~key":"hello\n\u2665"},123]}"#;
        let mut read =
            |data: &str, path: &str| client.call(&fields(&["http.jsonString", data, path]));
        assert_eq!(
            read(body, "/x~1y/0/~0key"),
            Ok(vec!["hello\n♥".to_string()])
        );
        assert_eq!(read(body, "/x~1y/1"), Err("field"));
        assert_eq!(read(body, "/missing"), Err("field"));
        assert_eq!(read("{}", "key"), Err("input"));
        assert_eq!(read("{}", "/~"), Err("input"));
        assert_eq!(read("[", ""), Err("protocol"));
        assert_eq!(read(&"[".repeat(256), ""), Err("protocol"));
        assert_eq!(read(&" ".repeat(MAX_BODY + 1), ""), Err("limit"));
        assert!(client.transport.is_none());
    }

    #[test]
    fn a_held_body_is_bounded_and_ends_with_its_request() {
        let mut client = Client::open(&["https://example.org".into()]).unwrap();
        let piece = || vec![0; MAX_BYTES];
        for n in 1..=MAX_HELD / MAX_BYTES {
            let values = client.hold("http.add", piece()).unwrap();
            assert_eq!(values, [(n * MAX_BYTES).to_string()]);
        }
        assert_eq!(client.hold("http.add", vec![0]), Err("limit"));
        assert!(client.held.is_empty());
        client.hold("http.add", piece()).unwrap();
        assert_eq!(client.take_held().len(), MAX_BYTES);
        assert!(client.held.is_empty());
        client.hold("http.add", piece()).unwrap();
        client.hold("http.drop", vec![]).unwrap();
        assert!(client.held.is_empty());
        for millis in ["0", "60001", "-1", "1s"] {
            assert_eq!(pause(millis), Err("input"), "{millis}");
        }
        assert!(client.transport.is_none());
    }

    #[test]
    fn validate_origins_without_dns() {
        let mut client = Client::open(&fields(&[
            "https://Example.org:443/",
            "http://127.0.0.1:8080",
            "http://[::1]",
        ]))
        .unwrap();
        assert!(client.origins.contains("https://example.org"));
        for origin in [
            "http://example.org",
            "http://localhost",
            "http://192.0.2.1",
            "http://127.1",
            "http://2130706433",
            "http://[::]",
            "https://example.org:0",
            "https://example.org:",
            "https://user@example.org",
            "https://@example.org",
            "https://example.org/query",
            "https://example.org/?",
            "https://example.org/#",
            "https://example.org/./",
            "https://example.org//",
            "https://*.org",
            "https://exa\nmple.org",
            "https://a..b",
            "https://%65xample.org",
        ] {
            assert!(
                matches!(Client::open(&fields(&[origin])), Err("invalid_origin")),
                "{origin:?}"
            );
        }
        for url in [
            "https://example.org:444/path",
            "https://example.org.bad.invalid",
            "https://other.example.org",
            "http://127.0.0.1:8081",
            "http://example.org",
        ] {
            let args = fields(&["http.request", "GET", url, "1", "1", ""]);
            assert_eq!(client.call(&args), Err("denied"));
        }
        assert!(client.transport.is_none());
    }

    #[test]
    fn raw_protocol_does_not_bypass_policy() {
        let origin = "https://example.org";
        let mut client = Client::open(&fields(&[origin])).unwrap();
        let base = fields(&["http.request", "GET", origin, "3500", "524288", ""]);
        for n in 0..base.len() {
            assert_eq!(client.call(&base[..n]), Err("input"));
        }
        for (slot, invalid) in [
            (0, "http.other"),
            (1, "CONNECT"),
            (1, "get"),
            (2, "data:text/plain,demo"),
            (2, "https://example.org/%"),
            (2, "https://example.org/%FG"),
            (2, "https://example.org#hidden"),
            (2, "https://example.org\\attacker"),
            (2, "https://a:b@example.org"),
            (2, "https://example.org/path with spaces"),
            (3, "0"),
            (3, "+1"),
            (3, "4001"),
            (4, "0"),
            (4, "524289"),
            (5, "on-get"),
        ] {
            let mut args = base.clone();
            args[slot] = invalid.into();
            assert_eq!(client.call(&args), Err("input"), "{invalid:?}");
        }
        for name in [
            "Host",
            "Content-Length",
            "Connection",
            "Transfer-Encoding",
            "Proxy-Authorization",
            "Accept-Encoding",
            "Te",
            "Expect",
            "bad name",
        ] {
            let mut args = base.clone();
            args.extend(fields(&[name, "x"]));
            assert_eq!(client.call(&args), Err("input"));
        }
        for bad in [
            fields(&["X"]),
            fields(&["X", "a", "x", "b"]),
            fields(&["X", "a\r\nInjected: 1"]),
        ] {
            assert_eq!(client.call(&[base.clone(), bad].concat()), Err("input"));
        }
        let mut large = base;
        large[1] = "POST".into();
        large[5] = "é".repeat(MAX_BODY / 2 + 1);
        assert_eq!(client.call(&large), Err("limit"));
        assert!(client.transport.is_none());
    }
}
