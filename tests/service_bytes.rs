//! Frames that end with bytes, and answers that a host takes in parts
//! (services/README.md). A script can send any of these frames too.
use super::*;
use std::{
    io::{PipeReader, PipeWriter, pipe},
    net::{TcpListener, TcpStream},
    time::{Duration, Instant},
};

const PART: usize = 256 * 1024;

/// An origin that answers one request after another by its path.
fn origin() -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    thread::spawn(move || {
        for stream in listener.incoming() {
            thread::spawn(move || answer(stream.unwrap()));
        }
    });
    address
}

fn answer(mut stream: TcpStream) -> Option<()> {
    let mut data = Vec::new();
    let mut chunk = [0; 65536];
    let head = loop {
        let count = stream.read(&mut chunk).ok().filter(|count| *count > 0)?;
        data.extend_from_slice(&chunk[..count]);
        if let Some(end) = data.windows(4).position(|w| w == b"\r\n\r\n") {
            break end + 4;
        }
    };
    let text = String::from_utf8_lossy(&data[..head]).to_ascii_lowercase();
    let size = text
        .lines()
        .find_map(|line| line.strip_prefix("content-length: ")?.parse().ok())
        .unwrap_or(0);
    let mut body = data.split_off(head);
    while body.len() < size {
        let count = stream.read(&mut chunk).ok().filter(|count| *count > 0)?;
        body.extend_from_slice(&chunk[..count]);
    }
    let path = text.split(' ').nth(1).unwrap().to_owned();
    let mut send = |status: &str, length: usize, body: &[u8]| {
        let head = format!(
            "HTTP/1.1 {status}\r\nConnection: close\r\nX-Path: {path}\r\nContent-Length: {length}\r\n\r\n"
        );
        stream.write_all(head.as_bytes()).ok()?;
        stream.write_all(body).ok()
    };
    match path.as_str() {
        "/echo" => send("200 OK", body.len(), &body),
        "/raw" => send("200 OK", 4, b"\0\xff\r\n"),
        "/missing" => send("404 Not Found", 4, b"none"),
        "/moved" => send("302 Found", 0, b""),
        "/empty" => send("200 OK", 0, b""),
        "/short" => send("200 OK", 100, b"ten bytes."),
        "/stalls" => {
            send("200 OK", 100, b"first")?;
            // Until the client goes.
            stream.read(&mut chunk).ok().map(drop)
        }
        _ => {
            let size: usize = path.strip_prefix("/size/").unwrap().parse().unwrap();
            send("200 OK", size, &pattern(size))
        }
    }
}

fn pattern(size: usize) -> Vec<u8> {
    (0..size).map(|at| (at % 251) as u8).collect()
}

struct Host {
    input: PipeWriter,
    output: PipeReader,
}

type Frame = (String, Vec<String>, Option<Vec<u8>>);

impl Host {
    fn new(origin: &str) -> Self {
        let (input, output) = (pipe().unwrap(), pipe().unwrap());
        let config = Config {
            origins: vec![origin.into()],
            ..Config::default()
        };
        thread::spawn(move || {
            let mut services = Services::open(config).unwrap();
            let _ = serve(input.0, output.1, &mut services);
        });
        Self {
            input: input.1,
            output: output.0,
        }
    }

    fn send(&mut self, fields: &[&str], data: Option<&[u8]>) {
        let mut frame = vec![0; 4];
        for field in fields {
            frame.extend((field.len() as u32).to_le_bytes());
            frame.extend(field.as_bytes());
        }
        if let Some(data) = data {
            frame.extend((data.len() as u32 | 1 << 31).to_le_bytes());
            frame.extend(data);
        }
        let size = frame.len() as u32 - 4;
        frame[..4].copy_from_slice(&size.to_le_bytes());
        self.input.write_all(&frame).unwrap();
    }

    fn reply(&mut self) -> Frame {
        let (mut fields, data) = wire::read(&mut self.output).unwrap().unwrap();
        (fields.remove(0), fields, data)
    }

    fn call(&mut self, fields: &[&str], data: Option<&[u8]>) -> Frame {
        self.send(fields, data);
        self.reply()
    }

    fn code(&mut self, fields: &[&str], data: Option<&[u8]>) -> String {
        let (code, values, data) = self.call(fields, data);
        assert!(code.is_empty() || values.is_empty() && data.is_none());
        code
    }
}

#[test]
fn bytes_go_both_ways_behind_the_fields() {
    let origin = origin();
    let mut host = Host::new(&origin);
    let echo = format!("{origin}/echo");
    let ask = |method, url, limit| ["http.requestBytes", method, url, "4000", limit, ""];
    for data in [&b"\0\xff\xfe"[..], b"", &pattern(1 << 20)] {
        let (code, values, back) = host.call(&ask("POST", &echo, "1048576"), Some(data));
        assert_eq!((code.as_str(), values[0].as_str()), ("", "200"));
        assert_eq!(values[1], "");
        assert!(back.as_deref() == Some(data));
    }
    // Without a body the bytes may be left out.
    let raw = format!("{origin}/raw");
    let (code, _, back) = host.call(&ask("GET", &raw, "4"), None);
    assert_eq!(
        (code.as_str(), back.as_deref()),
        ("", Some(&b"\0\xff\r\n"[..]))
    );
    assert_eq!(host.code(&ask("GET", &raw, "3"), None), "limit");
    // Text is still text, and what is not cannot become it.
    let text = ["http.request", "GET", &raw, "4000", "4", ""];
    assert_eq!(host.code(&text, None), "encoding");

    for (fields, data, code) in [
        (ask("GET", &raw, "4"), Some(&b"x"[..]), "input"),
        (ask("POST", &echo, "1048577"), Some(b"x"), "input"),
        (
            ask("POST", "http://127.0.0.1:1/", "4"),
            Some(b"x"),
            "denied",
        ),
        (
            ["http.requestBytes", "POST", &echo, "4000", "4", "x"],
            Some(b"x"),
            "input",
        ),
        (
            ["http.request", "POST", &echo, "4000", "4", ""],
            Some(b"x"),
            "input",
        ),
    ] {
        assert_eq!(host.code(&fields, data), code, "{fields:?}");
    }
    assert_eq!(host.code(&["sql.query"], Some(b"x")), "input");
    let read = |rest: &[&str]| [&["read"], rest].concat().join("\n");
    let read = |method| read(&ask(method, &raw, "4"));
    let get = read("GET");
    assert_eq!(host.code(&get.split('\n').collect::<Vec<_>>(), None), "");
    let post = read("POST");
    let post: Vec<_> = post.split('\n').collect();
    assert_eq!(host.code(&post, None), "read_only");
}

#[test]
fn a_large_answer_comes_in_parts_the_host_asks_for() {
    let origin = origin();
    let mut host = Host::new(&origin);
    assert_eq!(
        host.call(&["features"], None).1,
        ["within", "bytes", "stream"]
    );
    let size = 5 * PART + 77;
    for id in ["1", "2"] {
        let url = format!("{origin}/size/{size}");
        let ask = ["stream", id, "9000", "http.download", &url, "4294967296"];
        let (code, values, mut part) = host.call(&ask, None);
        assert_eq!((code.as_str(), values[0].as_str()), ("", "200"));
        assert!(values.contains(&"x-path".to_owned()));
        let mut all = Vec::new();
        while let Some(data) = part {
            assert!(data.len() <= PART);
            all.extend(data);
            let (code, _, next) = host.call(&["next", id], None);
            assert_eq!(code, "");
            part = next;
        }
        assert!(all == pattern(size));
        assert_eq!(host.code(&["next", id], None), "not_running");
        assert_eq!(host.code(&["cancel", id], None), "not_running");
    }
    let empty = format!("{origin}/empty");
    let ask = ["stream", "3", "9000", "http.download", &empty, "1"];
    assert!(host.call(&ask, None).2.is_some());
    assert_eq!(
        host.call(&["next", "3"], None),
        (String::new(), vec![], None)
    );
}

#[test]
fn an_answer_in_parts_ends_early_with_a_code() {
    let origin = origin();
    let mut host = Host::new(&origin);
    let url = |path: &str| format!("{origin}{path}");
    let open = |host: &mut Host, ms: &str, path: &str, limit: &str| {
        host.call(
            &["stream", "7", ms, "http.download", &url(path), limit],
            None,
        )
    };
    // Only an answer with a file has parts.
    for (path, status) in [("/missing", "404"), ("/moved", "302")] {
        let (code, values, part) = open(&mut host, "9000", path, "100");
        assert_eq!(
            (code.as_str(), values[0].as_str(), part),
            ("", status, None)
        );
        assert_eq!(host.code(&["next", "7"], None), "not_running");
    }
    assert_eq!(open(&mut host, "9000", "/size/101", "100").0, "limit");
    // Shorter than it said.
    assert_eq!(open(&mut host, "9000", "/short", "100").0, "");
    let mut code = String::new();
    while code.is_empty() {
        let next = host.call(&["next", "7"], None);
        assert!(!next.0.is_empty() || next.2.is_some());
        code = next.0;
    }
    assert_eq!(code, "network");
    assert_eq!(host.code(&["next", "7"], None), "not_running");

    // The time that the host gives ends it, and so does the host itself.
    let start = Instant::now();
    assert_eq!(open(&mut host, "400", "/stalls", "100").0, "");
    assert_eq!(host.call(&["next", "7"], None).2.unwrap(), b"first");
    assert_eq!(host.code(&["next", "7"], None), "timeout");
    assert_eq!(open(&mut host, "9000", "/stalls", "100").0, "");
    assert_eq!(host.call(&["next", "7"], None).2.unwrap(), b"first");
    host.send(&["next", "7"], None);
    thread::sleep(Duration::from_millis(150));
    host.send(&["cancel", "7"], None);
    assert_eq!(host.reply().0, "cancelled");
    assert_eq!(host.reply().0, "");
    assert_eq!(host.code(&["next", "7"], None), "not_running");
    // Between two parts too, and by any other request.
    assert_eq!(open(&mut host, "9000", "/stalls", "100").0, "");
    assert_eq!(host.code(&["cancel", "7"], None), "");
    assert_eq!(host.code(&["next", "7"], None), "not_running");
    assert_eq!(open(&mut host, "9000", "/stalls", "100").0, "");
    let raw = url("/raw");
    let other = ["http.requestBytes", "GET", &raw, "4000", "4", ""];
    assert_eq!(host.code(&other, None), "");
    assert_eq!(host.code(&["next", "7"], None), "not_running");
    assert!(start.elapsed() < Duration::from_secs(5));

    let raw = url("/raw");
    for fields in [
        &["stream"][..],
        &["stream", "1"],
        &["stream", "1", "0", "http.download", &raw, "1"],
        &["stream", "x", "1", "http.download", &raw, "1"],
        &["stream", "1", "9", "http.download", &raw, "0"],
        &["stream", "1", "9", "http.download", &raw, "4294967297"],
        &["stream", "1", "9", "http.download", &raw, "+1"],
        &["stream", "1", "9", "http.download", &raw],
        &["stream", "1", "9", "http.download", &raw, "1", "X"],
        &["stream", "1", "9", "http.request", &raw, "1"],
        &["stream", "1", "9", "sql.query", "SELECT 1", "1"],
        &["next"],
        &["next", "x"],
    ] {
        assert_eq!(host.code(fields, None), "input", "{fields:?}");
    }
    let other = [
        "stream",
        "1",
        "9000",
        "http.download",
        "http://127.0.0.1:1/",
        "1",
    ];
    assert_eq!(host.code(&other, None), "denied");
}
