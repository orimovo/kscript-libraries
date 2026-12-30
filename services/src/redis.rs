//! One connection to Redis or Valkey, in the second version of its protocol.
//! The keys of an application, the queue and the shared state have one each.
//! The address, the user and the password stay in `Target`: no code, reply or
//! error holds any of them, and neither does what the server says.
mod keys;
#[cfg(test)]
pub(crate) mod tests;

pub use keys::{Keys, Settings, settings};

use crate::{
    jobs::slug,
    private::{authority, tls},
};
use rustls::{ClientConfig, ClientConnection, RootCertStore, StreamOwned, pki_types::ServerName};
use std::{
    io::{self, Read, Write},
    net::{IpAddr, SocketAddr, TcpStream, ToSocketAddrs},
    sync::{Arc, mpsc},
    thread,
    time::{Duration, Instant},
};

type Result<T, E = &'static str> = std::result::Result<T, E>;

const BAD: &str = "configuration";
const UNAVAILABLE: &str = "unavailable";
/// Of one operation with everything it needs. The host waits for 5 seconds.
const WHOLE: Duration = Duration::from_secs(4);
/// A connection that was quiet for longer is asked whether it is still there.
const RECENT: Duration = Duration::from_secs(1);
const PROBE: Duration = Duration::from_secs(1);
/// The bytes of one reply.
const MAX_REPLY: usize = (1 << 20) + (64 << 10);
const MAX_LINE: usize = 64 << 10;
const MAX_ADDRESSES: usize = 8;
/// Raised only by a change that an older program could not work beside.
const FORMAT: i64 = 1;

/// Where a server is, as the private configuration says it.
#[derive(Clone, Copy)]
pub(crate) struct Place<'a> {
    pub(crate) url: &'a str,
    pub(crate) ca: Option<&'a str>,
    /// Other names than those of this machine may be reached without TLS, if
    /// all their addresses are private.
    pub(crate) private: bool,
}

pub(crate) fn named(url: &str) -> bool {
    ["redis://", "rediss://", "valkey://", "valkeys://"]
        .iter()
        .any(|scheme| url.starts_with(scheme))
}

enum Host {
    Address(IpAddr),
    Name(String),
}

struct Target {
    host: Host,
    port: u16,
    user: Option<String>,
    password: Option<String>,
    database: u32,
    tls: Option<(Arc<ClientConfig>, ServerName<'static>)>,
    private: bool,
}

/// The text behind `%XX`.
fn plain(text: &str) -> Result<String> {
    let mut bytes = vec![];
    let mut parts = text.split('%');
    bytes.extend(parts.next().unwrap_or_default().bytes());
    for part in parts {
        let (code, rest) = part.split_at_checked(2).ok_or(BAD)?;
        if !code.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err(BAD);
        }
        bytes.push(u8::from_str_radix(code, 16).map_err(|_| BAD)?);
        bytes.extend(rest.bytes());
    }
    String::from_utf8(bytes).map_err(|_| BAD)
}

/// Whether a password may go to this address without TLS.
pub(crate) fn near(address: IpAddr, private: bool) -> bool {
    match address.to_canonical() {
        IpAddr::V4(ip) => ip.is_loopback() || private && ip.is_private(),
        IpAddr::V6(ip) => ip.is_loopback() || private && ip.is_unique_local(),
    }
}

/// Whether two addresses lead to one server, as far as they say.
pub(crate) fn same(one: &str, other: &str) -> bool {
    let place = |url: &str| {
        let url = reqwest::Url::parse(url).ok()?;
        Some((
            url.host_str()?.to_ascii_lowercase(),
            url.port().unwrap_or(6379),
        ))
    };
    place(one).is_some_and(|one| Some(one) == place(other))
}

impl Target {
    fn new(place: Place<'_>) -> Result<Self> {
        // The parser would leave these out without a word.
        if !named(place.url) || place.url.contains(|c: char| c.is_control() || c == ' ') {
            return Err(BAD);
        }
        let url = reqwest::Url::parse(place.url).map_err(|_| BAD)?;
        if url.query().is_some() || url.fragment().is_some() {
            return Err(BAD);
        }
        let name = url.host_str().ok_or(BAD)?;
        let bare = name.strip_prefix('[').and_then(|n| n.strip_suffix(']'));
        let host = match bare.unwrap_or(name).parse::<IpAddr>() {
            Ok(address) => Host::Address(address),
            Err(_) => {
                let known = |b: u8| b.is_ascii_alphanumeric() || b"-._".contains(&b);
                if name.len() > 253 || name.is_empty() || !name.bytes().all(known) {
                    return Err(BAD);
                }
                Host::Name(name.to_owned())
            }
        };
        let port = url.port().unwrap_or(6379);
        let database = match url.path().strip_prefix('/').unwrap_or_default() {
            "" => 0,
            text => {
                let number: u32 = text.parse().map_err(|_| BAD)?;
                if number.to_string() != text {
                    return Err(BAD);
                }
                number
            }
        };
        let user = Some(plain(url.username())?).filter(|user| !user.is_empty());
        let password = url.password().map(plain).transpose()?;
        let password = password.filter(|password| !password.is_empty());
        // An empty password is a value that somebody forgot to fill in.
        if port == 0 || password.is_none() && place.url.contains('@') {
            return Err(BAD);
        }
        let tls = if matches!(url.scheme(), "rediss" | "valkeys") {
            let roots = match place.ca {
                Some(path) => authority(path).ok_or(BAD)?,
                None => {
                    let mut roots = RootCertStore::empty();
                    roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
                    roots
                }
            };
            let config = tls(roots).ok_or(BAD)?;
            let name = match &host {
                Host::Address(address) => ServerName::from(*address),
                Host::Name(name) => ServerName::try_from(name.clone()).map_err(|_| BAD)?,
            };
            Some((Arc::new(config), name))
        } else {
            let allowed = match &host {
                Host::Address(address) => near(*address, place.private),
                Host::Name(name) => place.private || name == "localhost",
            };
            if place.ca.is_some() || !allowed {
                return Err(BAD);
            }
            None
        };
        Ok(Self {
            host,
            port,
            user,
            password,
            database,
            tls,
            private: place.private,
        })
    }
}

/// A socket that is given up at one moment, however slowly its bytes come.
struct Timed {
    socket: TcpStream,
    until: Instant,
}

impl Timed {
    fn left(&self) -> io::Result<Option<Duration>> {
        let left = self.until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(io::ErrorKind::TimedOut.into());
        }
        Ok(Some(left))
    }
}

impl Read for Timed {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        self.socket.set_read_timeout(self.left()?)?;
        self.socket.read(buffer)
    }
}

impl Write for Timed {
    fn write(&mut self, buffer: &[u8]) -> io::Result<usize> {
        self.socket.set_write_timeout(self.left()?)?;
        self.socket.write(buffer)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.socket.flush()
    }
}

enum Stream {
    Plain(Timed),
    Tls(Box<StreamOwned<ClientConnection, Timed>>),
}

impl Stream {
    fn timed(&mut self) -> &mut Timed {
        match self {
            Self::Plain(timed) => timed,
            Self::Tls(stream) => &mut stream.sock,
        }
    }
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        match self {
            Self::Plain(timed) => timed.read(buffer),
            Self::Tls(stream) => stream.read(buffer),
        }
    }
    fn send(&mut self, data: &[u8]) -> io::Result<()> {
        match self {
            Self::Plain(timed) => timed.write_all(data),
            Self::Tls(stream) => stream.write_all(data).and_then(|()| stream.flush()),
        }
    }
}

fn broken(error: io::Error) -> &'static str {
    match error.get_ref() {
        Some(inner) if inner.is::<rustls::Error>() => "tls",
        _ => UNAVAILABLE,
    }
}

#[derive(Debug, PartialEq)]
pub(crate) enum Value {
    Text(Vec<u8>),
    Number(i64),
    Nothing,
    List(Vec<Value>),
    /// What the server says is wrong. Never shown to anybody.
    Fault(String),
}

struct Link {
    stream: Stream,
    buffer: Vec<u8>,
    at: usize,
}

impl Link {
    fn send(&mut self, parts: &[&[u8]]) -> Result<()> {
        let mut data = format!("*{}\r\n", parts.len()).into_bytes();
        for part in parts {
            data.extend(format!("${}\r\n", part.len()).bytes());
            data.extend_from_slice(part);
            data.extend(b"\r\n");
        }
        self.stream.send(&data).map_err(broken)
    }

    fn fill(&mut self) -> Result<()> {
        if self.at > 0 {
            self.buffer.drain(..self.at);
            self.at = 0;
        }
        let mut chunk = [0; 16 << 10];
        match self.stream.read(&mut chunk).map_err(broken)? {
            0 => Err(UNAVAILABLE),
            count => {
                self.buffer.extend_from_slice(&chunk[..count]);
                Ok(())
            }
        }
    }

    fn line(&mut self) -> Result<String> {
        loop {
            let rest = &self.buffer[self.at..];
            // The alert of a server that expects TLS, which has no line end.
            if rest.first() == Some(&0x15) {
                return Err("tls");
            }
            if let Some(end) = rest.windows(2).position(|pair| pair == b"\r\n") {
                let line = String::from_utf8_lossy(&rest[..end]).into_owned();
                self.at += end + 2;
                return Ok(line);
            }
            if rest.len() > MAX_LINE {
                return Err(UNAVAILABLE);
            }
            self.fill()?;
        }
    }

    fn take(&mut self, count: usize) -> Result<Vec<u8>> {
        while self.buffer.len() - self.at < count + 2 {
            self.fill()?;
        }
        let end = self.at + count;
        let data = self.buffer[self.at..end].to_vec();
        if &self.buffer[end..end + 2] != b"\r\n" {
            return Err(UNAVAILABLE);
        }
        self.at = end + 2;
        Ok(data)
    }

    /// `left` counts the bytes that this reply may still have.
    fn receive(&mut self, depth: usize, left: &mut usize) -> Result<Value> {
        let line = self.line()?;
        let kind = line.chars().next().ok_or(UNAVAILABLE)?;
        let text = line.get(1..).ok_or(UNAVAILABLE)?;
        let number = || text.parse::<i64>().map_err(|_| UNAVAILABLE);
        let mut spend = |count: usize| -> Result<()> {
            *left = left.checked_sub(count).ok_or("limit")?;
            Ok(())
        };
        if matches!(kind, '+' | '-') {
            spend(text.len())?;
        }
        match kind {
            '+' => Ok(Value::Text(text.as_bytes().to_vec())),
            '-' => Ok(Value::Fault(text.to_owned())),
            ':' => Ok(Value::Number(number()?)),
            '$' | '*' if number()? == -1 => Ok(Value::Nothing),
            '$' => {
                let count = usize::try_from(number()?).map_err(|_| UNAVAILABLE)?;
                spend(count)?;
                self.take(count).map(Value::Text)
            }
            '*' if depth < 4 => {
                let count = usize::try_from(number()?).map_err(|_| UNAVAILABLE)?;
                spend(count.saturating_mul(4))?;
                (0..count)
                    .map(|_| self.receive(depth + 1, left))
                    .collect::<Result<_>>()
                    .map(Value::List)
            }
            _ => Err(UNAVAILABLE),
        }
    }
}

/// The code for what a server refused. A script passes on the errors of its
/// commands with words in front of them, and Redis 6.2 some with a dash too.
fn refusal(text: &str) -> &'static str {
    let says = |words: &[&str]| {
        words.iter().any(|word| {
            text.starts_with(word)
                || [" ", " -"]
                    .iter()
                    .any(|gap| text.contains(&format!("{gap}{word} ")))
        })
    };
    if says(&["NOAUTH", "WRONGPASS", "DENIED"]) {
        "login"
    } else if says(&[
        "NOPERM",
        "ACL failure in script:",
        "The user executing the script can't",
    ]) {
        "permission"
    } else if says(&["MOVED", "ASK", "CROSSSLOT", "CLUSTERDOWN"]) {
        "cluster"
    } else if says(&["WRONGTYPE", "ERR value is not an integer", "ERR hash value"]) {
        "wrong_type"
    } else if says(&["OOM"]) {
        "full"
    } else if says(&["ERR increment or decrement", "ERR string exceeds"]) {
        "limit"
    } else if says(&["NOSCRIPT"]) {
        "script"
    } else if says(&[
        "READONLY",
        "LOADING",
        "MASTERDOWN",
        "NOREPLICAS",
        "MISCONF",
        "BUSY",
        "TRYAGAIN",
        "ERR max number of clients",
    ]) {
        UNAVAILABLE
    } else {
        "refused"
    }
}

/// How the person who runs the server can put each code right.
pub(crate) fn advice(code: &str) -> &'static str {
    match code {
        UNAVAILABLE => {
            "Check that the server runs, and the host and port of its address. A server also says nothing when only one side uses TLS: rediss:// is with TLS, redis:// without."
        }
        "login" => "Check the user and password in the address.",
        "permission" => "Let this user run the commands and keys that services/README.md lists.",
        "tls" => {
            "Use rediss:// for a server with TLS and redis:// for one without. Its certificate must be valid for the host name, and signed by a known authority or the one in `ca`."
        }
        "cluster" => "Use a server without cluster mode, or an endpoint that hides the cluster.",
        "database" => "The server has no database with the number at the end of the address.",
        "store_eviction" => {
            "Set maxmemory-policy to noeviction. Now the server may drop jobs and locks."
        }
        "store_format" => "A newer kscript-services changed this store. Update this one.",
        "store_info" => "Allow this user INFO (+info), which shows maxmemory-policy.",
        "store_version" => "Use Redis 6.2 or newer, or Valkey.",
        "store_full" => "The server has no memory left for this store.",
        _ => "See services/README.md.",
    }
}

/// Addresses of a host name, asked for in a thread that can be left behind.
type Lookup = mpsc::Receiver<Vec<IpAddr>>;

/// What a store needs to know before it trusts a server with its keys.
struct Guard {
    meta: String,
}

pub(crate) struct Redis {
    target: Target,
    link: Option<Link>,
    /// When the server last answered.
    heard: Instant,
    until: Instant,
    /// At most one, so that a slow resolver cannot pile up threads.
    lookup: Option<Lookup>,
    guard: Option<Guard>,
}

impl Redis {
    /// Only checks the address: the first operation connects.
    pub(crate) fn new(place: Place<'_>) -> Result<Self> {
        Ok(Self {
            target: Target::new(place)?,
            link: None,
            heard: Instant::now(),
            until: Instant::now(),
            lookup: None,
            guard: None,
        })
    }

    /// Before each operation, which can be several commands.
    pub(crate) fn begin(&mut self) {
        self.begin_at(Instant::now());
    }

    /// For one that has run since then, such as a wait for a lock.
    pub(crate) fn begin_at(&mut self, since: Instant) {
        self.until = since + WHOLE;
    }

    /// For one that may not take as long as the others.
    pub(crate) fn begin_within(&mut self, most: Duration) {
        self.until = Instant::now() + most.min(WHOLE);
    }

    /// True while there is time for another step of a long operation.
    pub(crate) fn early(&self) -> bool {
        self.until.saturating_duration_since(Instant::now()) > WHOLE / 2
    }

    fn addresses(&mut self) -> Result<Vec<IpAddr>> {
        let name = match &self.target.host {
            Host::Address(address) => return Ok(vec![*address]),
            Host::Name(name) => name.clone(),
        };
        let lookup = self.lookup.take().unwrap_or_else(|| {
            let (done, ready) = mpsc::sync_channel(1);
            thread::spawn(move || {
                let found = (name.as_str(), 0).to_socket_addrs();
                let found = found.map(|list| list.map(|a| a.ip()).take(MAX_ADDRESSES).collect());
                let _ = done.send(found.unwrap_or_default());
            });
            ready
        });
        let left = self.until.saturating_duration_since(Instant::now());
        match lookup.recv_timeout(left) {
            Ok(found) => Ok(found),
            Err(_) => {
                self.lookup = Some(lookup);
                Err(UNAVAILABLE)
            }
        }
    }

    fn connect(&mut self) -> Result<Link> {
        let addresses = self.addresses()?;
        let private = self.target.private;
        // One public address of several is enough to say no.
        if self.target.tls.is_none() && !addresses.iter().all(|ip| near(*ip, private)) {
            return Err(BAD);
        }
        let mut socket = None;
        for (index, address) in addresses.iter().enumerate() {
            let left = self.until.saturating_duration_since(Instant::now());
            let share = left / (addresses.len() - index) as u32;
            if share.is_zero() {
                break;
            }
            let address = SocketAddr::new(*address, self.target.port);
            if let Ok(found) = TcpStream::connect_timeout(&address, share) {
                socket = Some(found);
                break;
            }
        }
        let socket = socket.ok_or(UNAVAILABLE)?;
        socket.set_nodelay(true).map_err(|_| UNAVAILABLE)?;
        let mut timed = Timed {
            socket,
            until: self.until,
        };
        let stream = match &self.target.tls {
            None => Stream::Plain(timed),
            Some((config, name)) => {
                let mut session =
                    ClientConnection::new(Arc::clone(config), name.clone()).map_err(|_| "tls")?;
                while session.is_handshaking() {
                    // Without TLS a server hangs up at a greeting it cannot read.
                    session
                        .complete_io(&mut timed)
                        .map_err(|error| match error.kind() {
                            io::ErrorKind::UnexpectedEof | io::ErrorKind::ConnectionReset => "tls",
                            _ => broken(error),
                        })?;
                }
                Stream::Tls(Box::new(StreamOwned::new(session, timed)))
            }
        };
        Ok(Link {
            stream,
            buffer: vec![],
            at: 0,
        })
    }

    /// One command and its reply. After an error the connection is out of step.
    /// So it is when the server says more: the rest would answer the next one.
    fn exchange(link: &mut Link, until: Instant, parts: &[&[u8]]) -> Result<Value> {
        link.stream.timed().until = until;
        link.send(parts)?;
        let mut left = MAX_REPLY;
        let value = link.receive(0, &mut left)?;
        if link.at < link.buffer.len() {
            return Err(UNAVAILABLE);
        }
        Ok(value)
    }

    fn greet(&self, link: &mut Link) -> Result<()> {
        let mut ask = |parts: &[&[u8]]| Self::exchange(link, self.until, parts);
        if let Some(password) = &self.target.password {
            let user = self.target.user.as_deref();
            let mut login: Vec<&[u8]> = vec![b"AUTH"];
            login.extend(user.map(str::as_bytes));
            login.push(password.as_bytes());
            if let Value::Fault(text) = ask(&login)? {
                return Err(match refusal(&text) {
                    UNAVAILABLE => UNAVAILABLE,
                    _ => "login",
                });
            }
        }
        if self.target.database != 0 {
            let number = self.target.database.to_string();
            if let Value::Fault(text) = ask(&[b"SELECT", number.as_bytes()])? {
                return Err(match refusal(&text) {
                    "refused" if text.contains("cluster") => "cluster",
                    "refused" => "database",
                    code => code,
                });
            }
        }
        let Some(guard) = &self.guard else {
            return Ok(());
        };
        let mut info = |section: &[u8]| match ask(&[b"INFO", section])? {
            Value::Text(text) => Ok(String::from_utf8_lossy(&text).into_owned()),
            Value::Fault(text) => Err(match refusal(&text) {
                "permission" | "refused" => "store_info",
                code => code,
            }),
            _ => Err("store_info"),
        };
        let server = info(b"server")?;
        let version = field(&server, "redis_version").and_then(|text| {
            let mut parts = text.split('.').map(str::parse::<u32>);
            Some((parts.next()?.ok()?, parts.next()?.ok()?))
        });
        if field(&server, "valkey_version").is_none() && version.is_some_and(|v| v < (6, 2)) {
            return Err("store_version");
        }
        let memory = info(b"memory")?;
        let policy = field(&memory, "maxmemory_policy").ok_or("store_info")?;
        if policy.starts_with("allkeys") {
            return Err("store_eviction");
        }
        let meta = guard.meta.as_bytes();
        let first = FORMAT.to_string();
        let mut found = ask(&[b"HGET", meta, b"format"])?;
        // Only an empty store is written to: a full server lets nobody write,
        // and whoever makes room there has to come in.
        if found == Value::Nothing {
            found = match ask(&[b"HSETNX", meta, b"format", first.as_bytes()])? {
                Value::Number(1) => return Ok(()),
                Value::Fault(text) => Value::Fault(text),
                _ => ask(&[b"HGET", meta, b"format"])?,
            };
        }
        match found {
            Value::Text(text) if text == first.as_bytes() => Ok(()),
            Value::Fault(text) => Err(store(refusal(&text))),
            _ => Err("store_format"),
        }
    }

    /// Leaves a connection that is known to answer.
    fn ready(&mut self) -> Result<Link> {
        if let Some(mut link) = self.link.take() {
            if self.heard.elapsed() < RECENT {
                return Ok(link);
            }
            let until = self.until.min(Instant::now() + PROBE);
            let answer = Self::exchange(&mut link, until, &[b"PING"]);
            if matches!(answer, Ok(Value::Text(_))) {
                return Ok(link);
            }
        }
        let mut link = self.connect()?;
        self.greet(&mut link)?;
        Ok(link)
    }

    /// Sends a command once. An error after that says nothing about whether
    /// the server did it, so nothing is ever sent again.
    pub(crate) fn ask(&mut self, parts: &[&[u8]]) -> Result<Value> {
        let mut link = self.ready()?;
        let value = Self::exchange(&mut link, self.until, parts)?;
        self.heard = Instant::now();
        let code = match &value {
            Value::Fault(text) => refusal(text),
            _ => "",
        };
        // As after a failover: the name can lead to another server by now.
        if code != UNAVAILABLE {
            self.link = Some(link);
        }
        if code.is_empty() {
            Ok(value)
        } else {
            Err(code)
        }
    }
}

fn field<'a>(info: &'a str, name: &str) -> Option<&'a str> {
    info.lines()
        .find_map(|line| line.strip_prefix(name)?.strip_prefix(':'))
        .map(str::trim)
}

/// The codes that a queue or a shared state has for the same thing.
fn store(code: &'static str) -> &'static str {
    match code {
        "wrong_type" | "refused" | "limit" | "script" => "storage",
        "full" => "store_full",
        code => code,
    }
}

/// The keys of a queue or a shared state, and the script that works on them.
/// All of them have one hash tag, and every operation is one run of the script,
/// which nothing comes between.
pub(crate) struct Tables {
    redis: Redis,
    base: String,
    script: &'static str,
    digest: String,
}

impl Tables {
    pub(crate) fn new(
        place: Place<'_>,
        kind: &str,
        name: Option<&str>,
        script: &'static str,
    ) -> Result<Self> {
        let mut redis = Redis::new(place)?;
        let base = match name {
            Some(name) if !slug(name, 32) => return Err(BAD),
            Some(name) => format!("{{kscript_{kind}_{name}}}:"),
            None => format!("{{kscript_{kind}}}:"),
        };
        redis.guard = Some(Guard {
            meta: format!("{base}meta"),
        });
        // The name that Redis gives to a script.
        let digest =
            ring::digest::digest(&ring::digest::SHA1_FOR_LEGACY_USE_ONLY, script.as_bytes());
        let digest = digest.as_ref().iter().map(|b| format!("{b:02x}")).collect();
        Ok(Self {
            redis,
            base,
            script,
            digest,
        })
    }

    pub(crate) fn begin(&mut self) {
        self.redis.begin();
    }

    pub(crate) fn begin_at(&mut self, since: Instant) {
        self.redis.begin_at(since);
    }

    pub(crate) fn begin_within(&mut self, most: Duration) {
        self.redis.begin_within(most);
    }

    pub(crate) fn early(&self) -> bool {
        self.redis.early()
    }

    /// The first item of the reply is empty or a code of ours.
    pub(crate) fn run(&mut self, keys: &[String], args: &[&str]) -> Result<Row> {
        let count = keys.len().to_string();
        let keys: Vec<String> = keys
            .iter()
            .map(|key| format!("{}{key}", self.base))
            .collect();
        let mut parts: Vec<&[u8]> = vec![b"EVALSHA", self.digest.as_bytes(), count.as_bytes()];
        parts.extend(keys.iter().map(|key| key.as_bytes()));
        parts.extend(args.iter().map(|arg| arg.as_bytes()));
        let reply = match self.redis.ask(&parts) {
            // The server does not know the script, so it did nothing.
            Err("script") => {
                parts[0] = b"EVAL";
                parts[1] = self.script.as_bytes();
                self.redis.ask(&parts)
            }
            other => other,
        };
        match reply.map_err(store)? {
            Value::List(values) => Ok(Row(values.into_iter())),
            _ => Err("storage"),
        }
    }

    #[cfg(test)]
    pub(crate) fn raw(&mut self, command: &str, key: &str, rest: &[&str]) -> Value {
        self.redis.begin();
        let key = format!("{}{key}", self.base);
        let mut parts = vec![command.as_bytes(), key.as_bytes()];
        parts.extend(rest.iter().map(|part| part.as_bytes()));
        self.redis.ask(&parts).unwrap()
    }

    /// The value of one field, without the script.
    pub(crate) fn field(&mut self, key: &str, field: &str) -> Result<Option<String>> {
        let key = format!("{}{key}", self.base);
        match self
            .redis
            .ask(&[b"HGET", key.as_bytes(), field.as_bytes()])
            .map_err(store)?
        {
            Value::Nothing => Ok(None),
            value => text(value).map(Some),
        }
    }
}

fn text(value: Value) -> Result<String> {
    match value {
        Value::Text(text) => String::from_utf8(text).map_err(|_| "storage"),
        _ => Err("storage"),
    }
}

/// The items of a script's reply, one after the other.
pub(crate) struct Row(std::vec::IntoIter<Value>);

impl Row {
    fn next(&mut self) -> Result<Value> {
        self.0.next().ok_or("storage")
    }

    pub(crate) fn text(&mut self) -> Result<String> {
        text(self.next()?)
    }

    pub(crate) fn maybe(&mut self) -> Result<Option<String>> {
        match self.next()? {
            Value::Nothing => Ok(None),
            value => text(value).map(Some),
        }
    }

    pub(crate) fn number(&mut self) -> Result<i64> {
        match self.next()? {
            Value::Number(number) => Ok(number),
            Value::Text(text) => std::str::from_utf8(&text)
                .ok()
                .and_then(|text| text.parse().ok())
                .ok_or("storage"),
            _ => Err("storage"),
        }
    }

    /// A time, or nothing.
    pub(crate) fn end(&mut self) -> Result<Option<i64>> {
        match self.next()? {
            Value::Nothing => Ok(None),
            Value::Number(number) => Ok(Some(number)),
            _ => Err("storage"),
        }
    }

    pub(crate) fn flag(&mut self) -> Result<bool> {
        Ok(self.number()? != 0)
    }

    /// Every item that is left, as text.
    pub(crate) fn texts(mut self) -> Result<Vec<String>> {
        let mut found = vec![];
        while self.0.len() > 0 {
            found.push(self.text()?);
        }
        Ok(found)
    }

    pub(crate) fn numbers(mut self) -> Result<Vec<i64>> {
        let mut found = vec![];
        while self.0.len() > 0 {
            found.push(self.number()?);
        }
        Ok(found)
    }

    /// The code that came first, if it is one of `known`.
    pub(crate) fn code(&mut self, known: &[&'static str]) -> Result<Option<&'static str>> {
        let code = self.text()?;
        if code.is_empty() {
            return Ok(None);
        }
        known
            .iter()
            .find(|word| **word == code)
            .map(|word| Some(*word))
            .ok_or("storage")
    }
}
