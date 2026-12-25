//! One letter to one mail server (RFC 5321). The server is not trusted: every
//! answer has a size, every wait has an end, and nothing it said before TLS
//! counts after it.
use super::{Outcome, note::Note};
use crate::{
    private::{self, Secret},
    state::now_ms,
    tasks::Stop,
};
use base64::{Engine, engine::general_purpose::STANDARD as BASE64};
use rustls::{ClientConfig, ClientConnection, RootCertStore, StreamOwned, pki_types::ServerName};
use serde::Deserialize;
use std::{
    io::{self, ErrorKind, Read, Write},
    net::{IpAddr, TcpStream, ToSocketAddrs},
    sync::{Arc, LazyLock},
    time::{Duration, Instant},
};

type Result<T> = std::result::Result<T, &'static str>;

const MAX_LINE: usize = 2048;
const MAX_LINES: usize = 100;
/// At least this long for the answer to a complete letter, because giving up
/// there leaves open whether it was sent. Many servers read it first.
const LAST_WAIT: Duration = Duration::from_secs(15);

#[derive(Deserialize, Clone, Copy, PartialEq, Default)]
#[serde(rename_all = "lowercase")]
enum Encryption {
    #[default]
    Starttls,
    Tls,
    None,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    host: String,
    port: Option<u16>,
    user: Option<String>,
    password: Option<String>,
    password_file: Option<String>,
    password_env: Option<String>,
    #[serde(default)]
    encryption: Encryption,
    /// The operator accepts that anybody on the way reads letter and password.
    #[serde(default)]
    plain: bool,
    ca: Option<String>,
}

pub(crate) struct Server {
    host: String,
    port: u16,
    login: Option<(String, Secret)>,
    encryption: Encryption,
    tls: Option<Arc<ClientConfig>>,
}

/// The same roots as the HTTP client.
static PUBLIC: LazyLock<Option<Arc<ClientConfig>>> = LazyLock::new(|| {
    let roots = RootCertStore {
        roots: webpki_roots::TLS_SERVER_ROOTS.to_vec(),
    };
    private::tls(roots).map(Arc::new)
});

impl Server {
    pub(super) fn new(settings: Settings) -> Result<Self> {
        const BAD: &str = "configuration";
        let s = settings;
        let address = s.host.parse::<IpAddr>();
        let label = |label: &str| {
            (1..=63).contains(&label.len())
                && !label.starts_with('-')
                && label
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        };
        if address.is_err() && (s.host.len() > 253 || !s.host.split('.').all(label)) {
            return Err(BAD);
        }
        let open = s.encryption == Encryption::None;
        // A name such as `localhost` can lead to any address.
        let here = address.is_ok_and(|address| address.is_loopback());
        if (open && !here && !s.plain) || (!open && s.plain) || (open && s.ca.is_some()) {
            return Err(BAD);
        }
        let secret = Secret::new(s.password, s.password_file, s.password_env)?;
        let login = match (s.user, secret) {
            (None, None) => None,
            (Some(user), Some(secret))
                if (1..=320).contains(&user.len()) && !user.chars().any(char::is_control) =>
            {
                Some((user, secret))
            }
            _ => return Err(BAD),
        };
        let port = s.port.unwrap_or(match s.encryption {
            Encryption::Starttls => 587,
            Encryption::Tls => 465,
            Encryption::None => 1025,
        });
        if port == 0 {
            return Err(BAD);
        }
        let tls = match &s.ca {
            Some(path) => Some(Arc::new(
                private::authority(path).and_then(private::tls).ok_or(BAD)?,
            )),
            None => None,
        };
        Ok(Self {
            host: s.host,
            port,
            login,
            encryption: s.encryption,
            tls,
        })
    }

    pub(super) fn send(&self, note: &Note, until: Instant, stop: &Stop) -> Result<Outcome> {
        let letter = stuffed(&super::mime::letter(note, now_ms() / 1000)?)?;
        let sender = note.sender();
        let domain = sender.rsplit('@').next().unwrap_or("localhost");
        let mut line = Line::connect(&self.host, self.port, until)?;
        if self.encryption == Encryption::Tls {
            line = line.secured(self.tls()?, &self.host)?;
        }
        if line.reply()?.0 != 220 {
            return Err("network");
        }
        let mut abilities = line.hello(domain)?;
        if self.encryption == Encryption::Starttls {
            // Without it somebody on the way may have removed the offer.
            if !abilities.iter().any(|a| a == "STARTTLS") || line.ask("STARTTLS")? != 220 {
                return Err("tls");
            }
            line = line.secured(self.tls()?, &self.host)?;
            abilities = line.hello(domain)?;
        }
        if let Some((user, secret)) = &self.login {
            line.sign_in(&abilities, user, &secret.read()?)?;
        }
        let size = |a: &String| a.strip_prefix("SIZE ")?.trim().parse::<usize>().ok();
        let limit = abilities.iter().find_map(size).unwrap_or(0);
        if limit > 0 && letter.len() > limit {
            return Ok(line.refused(552));
        }
        let announced = if abilities
            .iter()
            .any(|a| a == "SIZE" || a.starts_with("SIZE "))
        {
            format!(" SIZE={}", letter.len())
        } else {
            String::new()
        };
        let code = line.ask(&format!("MAIL FROM:<{sender}>{announced}"))?;
        if code != 250 {
            return Ok(line.refused(code));
        }
        for email in note.people() {
            // One refused reader stops the letter for all. Otherwise the
            // caller could not send it again without repeating it to some.
            let code = line.ask(&format!("RCPT TO:<{email}>"))?;
            if !matches!(code, 250..=252) {
                return Ok(line.refused(code));
            }
        }
        let code = line.ask("DATA")?;
        if code != 354 {
            return Ok(line.refused(code));
        }
        line.write(letter.as_bytes())?;
        // A server sends nothing before this last line. After it the caller
        // cannot take the letter back.
        if line.socket().left().is_err() {
            return Err("timeout");
        }
        if !stop.commit() {
            return Err("cancelled");
        }
        line.socket().until = until.max(Instant::now() + LAST_WAIT);
        let code = line.ask(".").map_err(|_| "unknown")?;
        let _ = line.write(b"QUIT\r\n");
        Ok(match code {
            250 => Outcome::Accepted,
            _ => Outcome::Refused(code),
        })
    }

    fn tls(&self) -> Result<Arc<ClientConfig>> {
        self.tls.clone().or_else(|| PUBLIC.clone()).ok_or("tls")
    }
}

/// Every line ends with CR LF, and a leading dot is doubled, so that nothing in
/// a letter ends it or becomes a command.
fn stuffed(letter: &str) -> Result<String> {
    let mut out = String::with_capacity(letter.len() + 64);
    for line in letter.strip_suffix("\r\n").unwrap_or(letter).split("\r\n") {
        if line.len() > 998 || line.contains(['\r', '\n', '\0']) {
            return Err("input");
        }
        if line.starts_with('.') {
            out.push('.');
        }
        out.push_str(line);
        out.push_str("\r\n");
    }
    Ok(out)
}

/// The connection with the end of its time. One read of a TLS record, or one
/// write of a large piece, is many of the socket, and a server that takes or
/// gives one byte at a time would start the time again with each.
struct Socket {
    stream: TcpStream,
    until: Instant,
}

impl Socket {
    fn left(&self) -> io::Result<Option<Duration>> {
        let left = self.until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(ErrorKind::TimedOut.into());
        }
        Ok(Some(left))
    }
}

impl Read for Socket {
    fn read(&mut self, data: &mut [u8]) -> io::Result<usize> {
        self.stream.set_read_timeout(self.left()?)?;
        self.stream.read(data)
    }
}

impl Write for Socket {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.stream.set_write_timeout(self.left()?)?;
        self.stream.write(data)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.stream.flush()
    }
}

enum Pipe {
    Plain(Socket),
    Tls(Box<StreamOwned<ClientConnection, Socket>>),
}

/// The conversation with one server.
struct Line {
    pipe: Pipe,
    /// Received and not read yet.
    held: Vec<u8>,
}

fn failure(error: &io::Error) -> &'static str {
    match error.kind() {
        ErrorKind::WouldBlock | ErrorKind::TimedOut => "timeout",
        // A wrong certificate, name or protocol.
        _ if error
            .get_ref()
            .is_some_and(|inner| inner.is::<rustls::Error>()) =>
        {
            "tls"
        }
        _ => "network",
    }
}

impl Line {
    fn connect(host: &str, port: u16, until: Instant) -> Result<Self> {
        // The resolver has no limit of its own. What comes too late is not used.
        let found = (host, port).to_socket_addrs().map_err(|_| "network")?;
        let mut code = "network";
        for address in found.take(4) {
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return Err("timeout");
            }
            match TcpStream::connect_timeout(&address, left.min(Duration::from_secs(10))) {
                Ok(stream) => {
                    let _ = stream.set_nodelay(true);
                    return Ok(Self {
                        pipe: Pipe::Plain(Socket { stream, until }),
                        held: vec![],
                    });
                }
                Err(error) => code = failure(&error),
            }
        }
        Err(code)
    }

    fn socket(&mut self) -> &mut Socket {
        match &mut self.pipe {
            Pipe::Plain(socket) => socket,
            Pipe::Tls(tls) => &mut tls.sock,
        }
    }

    fn secured(mut self, tls: Arc<ClientConfig>, host: &str) -> Result<Self> {
        // Somebody on the way could have put answers here before the
        // encryption, to have them taken for answers of the server.
        if !self.held.is_empty() {
            return Err("tls");
        }
        let name = ServerName::try_from(host.to_owned()).map_err(|_| "tls")?;
        let client = ClientConnection::new(tls, name).map_err(|_| "tls")?;
        let Pipe::Plain(stream) = self.pipe else {
            return Err("tls");
        };
        self.pipe = Pipe::Tls(Box::new(StreamOwned::new(client, stream)));
        loop {
            let Pipe::Tls(tls) = &mut self.pipe else {
                return Err("tls");
            };
            if !tls.conn.is_handshaking() {
                return Ok(self);
            }
            // An end in the middle is what a server without TLS does.
            let step = if tls.conn.wants_write() {
                tls.conn.write_tls(&mut tls.sock).map(|_| ())
            } else {
                tls.conn.read_tls(&mut tls.sock).and_then(|n| match n {
                    0 => Err(ErrorKind::UnexpectedEof.into()),
                    _ => Ok(()),
                })
            };
            step.map_err(|error| match failure(&error) {
                "network" => "tls",
                code => code,
            })?;
            if tls.conn.process_new_packets().is_err() {
                // Tell the server why, then hang up.
                let _ = tls.conn.write_tls(&mut tls.sock);
                return Err("tls");
            }
        }
    }

    fn write(&mut self, data: &[u8]) -> Result<()> {
        let sent = match &mut self.pipe {
            Pipe::Plain(stream) => stream.write_all(data),
            Pipe::Tls(tls) => tls.write_all(data).and_then(|()| tls.flush()),
        };
        sent.map_err(|error| failure(&error))
    }

    fn read_line(&mut self) -> Result<Vec<u8>> {
        loop {
            if let Some(end) = self.held.iter().position(|b| *b == b'\n') {
                let mut line: Vec<u8> = self.held.drain(..=end).collect();
                while line.last().is_some_and(|b| matches!(b, b'\n' | b'\r')) {
                    line.pop();
                }
                return Ok(line);
            }
            if self.held.len() > MAX_LINE {
                return Err("network");
            }
            let mut data = [0; 1024];
            let count = match &mut self.pipe {
                Pipe::Plain(stream) => stream.read(&mut data),
                Pipe::Tls(tls) => tls.read(&mut data),
            };
            match count {
                Ok(0) => return Err("network"),
                Ok(count) => self.held.extend_from_slice(&data[..count]),
                Err(error) if error.kind() == ErrorKind::Interrupted => {}
                Err(error) => return Err(failure(&error)),
            }
        }
    }

    /// The code and the text of every line. The text never leaves this module:
    /// a server can repeat the letter or the password in it.
    fn reply(&mut self) -> Result<(u16, Vec<String>)> {
        let mut code = None;
        let mut lines = vec![];
        for _ in 0..MAX_LINES {
            let line = self.read_line()?;
            let (digits, rest) = line.split_at_checked(3).ok_or("network")?;
            let number = std::str::from_utf8(digits)
                .ok()
                .and_then(|d| d.parse::<u16>().ok());
            let number = number.filter(|n| (200..600).contains(n)).ok_or("network")?;
            if code.is_some_and(|code| code != number) {
                return Err("network");
            }
            code = Some(number);
            let (last, text) = match rest.split_first() {
                None => (true, &rest[..0]),
                Some((b' ', text)) => (true, text),
                Some((b'-', text)) => (false, text),
                Some(_) => return Err("network"),
            };
            lines.push(String::from_utf8_lossy(text).to_ascii_uppercase());
            if last {
                return Ok((number, lines));
            }
        }
        Err("network")
    }

    fn ask(&mut self, command: &str) -> Result<u16> {
        self.write(format!("{command}\r\n").as_bytes())?;
        Ok(self.reply()?.0)
    }

    /// What the server can do.
    fn hello(&mut self, domain: &str) -> Result<Vec<String>> {
        self.write(format!("EHLO {domain}\r\n").as_bytes())?;
        match self.reply()? {
            (250, mut lines) => {
                lines.remove(0);
                Ok(lines)
            }
            _ => Err("network"),
        }
    }

    fn sign_in(&mut self, abilities: &[String], user: &str, password: &str) -> Result<()> {
        let kinds = abilities.iter().find_map(|a| a.strip_prefix("AUTH "));
        let can = |kind: &str| kinds.is_some_and(|all| all.split(' ').any(|one| one == kind));
        let code = if can("PLAIN") {
            let answer = BASE64.encode(format!("\0{user}\0{password}"));
            self.ask(&format!("AUTH PLAIN {answer}"))?
        } else if can("LOGIN") {
            if self.ask("AUTH LOGIN")? != 334 || self.ask(&BASE64.encode(user))? != 334 {
                return Err("auth");
            }
            self.ask(&BASE64.encode(password))?
        } else {
            return Err("auth");
        };
        if code == 235 { Ok(()) } else { Err("auth") }
    }

    fn refused(&mut self, code: u16) -> Outcome {
        let _ = self.write(b"RSET\r\nQUIT\r\n");
        Outcome::Refused(code)
    }
}

#[cfg(test)]
#[path = "../../../tests/mail_server.rs"]
mod tests;
