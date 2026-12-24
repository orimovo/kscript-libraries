//! The conversation with a mail server that is slow, broken or hostile. The
//! servers are scripts on a loopback port. tests/mail_smtp.py has one with TLS.
use super::*;
use crate::mail::note::Note;
use serde_json::{Value, json};
use std::{net::TcpListener, sync::mpsc, thread};

const GOOD: &str = "250 fine";

/// Answers each command with what `answer` says. Nothing at all hangs up, and
/// `wait` is a server that never answers. Hands over what it got.
fn server(
    hello: &'static str,
    answer: impl Fn(&str) -> &'static str + Send + 'static,
) -> (u16, mpsc::Receiver<String>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let (tell, told) = mpsc::channel();
    thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut got = String::new();
        let mut line = String::new();
        let mut letter = false;
        let _ = stream.write_all(format!("{hello}\r\n").as_bytes());
        let mut byte = [0];
        while stream.read(&mut byte).is_ok_and(|n| n == 1) {
            got.push(byte[0].into());
            line.push(byte[0].into());
            if !line.ends_with("\r\n") {
                continue;
            }
            let command = std::mem::take(&mut line);
            let command = command.trim_end();
            if letter && command != "." {
                continue;
            }
            let reply = answer(command);
            letter = command == "DATA" && reply.starts_with("354");
            match reply {
                "" => break,
                "wait" => continue,
                reply => drop(stream.write_all(format!("{reply}\r\n").as_bytes())),
            }
        }
        let _ = tell.send(got);
    });
    (port, told)
}

/// A server that takes everything.
fn kind(command: &str) -> &'static str {
    match command {
        "DATA" => "354 go on",
        "QUIT" => "",
        _ if command.starts_with("EHLO") => "250-here\r\n250-SIZE 1000000\r\n250 8BITMIME",
        _ => GOOD,
    }
}

fn open(port: u16, more: Value) -> Result<Server> {
    let mut settings = json!({"host": "127.0.0.1", "port": port, "encryption": "none"});
    let more = more.as_object().unwrap().clone();
    settings.as_object_mut().unwrap().extend(more);
    Server::new(serde_json::from_value(settings).map_err(|_| "json")?)
}

fn note() -> Note {
    let head = json!({
        "from": {"email": "shop@Books.test"},
        "to": [{"email": "ann@books.test"}],
        "cc": [{"email": "bo@books.test"}, {"email": "ANN@books.test"}],
        "bcc": [{"email": "cy@books.test"}, {"email": "bo@books.test"}],
        "subject": "Hi"
    });
    let fields = [head.to_string(), ".\nHi".into(), String::new()];
    Note::parse(&fields, &Default::default()).unwrap()
}

fn send(port: u16, more: Value, millis: u64) -> Result<Outcome> {
    let until = Instant::now() + Duration::from_millis(millis);
    open(port, more)?.send(&note(), until, &Stop::default())
}

#[test]
fn a_letter_names_each_reader_once_and_no_hidden_one() {
    let (port, told) = server("220 here", kind);
    assert_eq!(send(port, json!({}), 9000), Ok(Outcome::Accepted));
    let got = told.recv().unwrap();
    let (head, letter) = got.split_once("DATA\r\n").unwrap();
    let mut lines = head.lines();
    assert_eq!(lines.next(), Some("EHLO books.test"));
    assert!(
        lines
            .next()
            .unwrap()
            .starts_with("MAIL FROM:<shop@books.test> SIZE=")
    );
    let rest: Vec<_> = lines.collect();
    assert_eq!(
        rest,
        [
            "RCPT TO:<ann@books.test>",
            "RCPT TO:<bo@books.test>",
            "RCPT TO:<cy@books.test>"
        ]
    );
    let letter = letter.strip_suffix("\r\n.\r\nQUIT\r\n").unwrap();
    assert!(!letter.contains("\r\n.") && !letter.contains("cy@") && !letter.contains("Bcc"));
}

#[test]
fn one_refused_reader_stops_the_letter_for_all() {
    type Case = (fn(&str) -> bool, &'static str, u16);
    let cases: [Case; 5] = [
        (|c| c.starts_with("MAIL"), "451 later", 451),
        (|c| c.contains("cy@"), "550-no\r\n550 such person", 550),
        (|c| c == "DATA", "554 no", 554),
        (|c| c == ".", "552 too much", 552),
        // Any other answer in the 200s is no promise.
        (|c| c == ".", "221 bye", 221),
    ];
    for (which, reply, status) in cases {
        let (port, told) = server("220 here", move |c| if which(c) { reply } else { kind(c) });
        assert_eq!(send(port, json!({}), 9000), Ok(Outcome::Refused(status)));
        let got = told.recv().unwrap();
        assert_eq!(
            got.contains("\r\n.\r\n"),
            [552, 221].contains(&status),
            "{status}"
        );
    }
    // Its limit is known before the letter goes out.
    let small = |c: &str| {
        if c.starts_with("EHLO") {
            "250-a\r\n250 SIZE 100"
        } else {
            kind(c)
        }
    };
    let (port, told) = server("220 here", small);
    assert_eq!(send(port, json!({}), 9000), Ok(Outcome::Refused(552)));
    assert!(!told.recv().unwrap().contains("MAIL"));
}

#[test]
fn nothing_is_said_without_the_encryption_that_was_asked_for() {
    let secret = json!({"encryption": "starttls", "user": "shop", "password": "fixture-password"});
    // Taken out of the offer, refused, or followed by answers that somebody on
    // the way put there.
    let offers: [fn(&str) -> &'static str; 4] = [
        kind,
        |c| match c {
            "STARTTLS" => "454 not now",
            _ => "250-here\r\n250 STARTTLS",
        },
        |c| match c {
            "STARTTLS" => "220 go\r\n250-here\r\n250 AUTH PLAIN",
            _ => "250-here\r\n250 STARTTLS",
        },
        // And a server that goes on without TLS.
        |c| match c {
            "STARTTLS" => "220 go",
            c if c.starts_with("EHLO") => "250-here\r\n250-STARTTLS\r\n250 AUTH PLAIN",
            _ => "250 fine",
        },
    ];
    for offer in offers {
        let (port, told) = server("220 here", offer);
        let result = send(port, secret.clone(), 1500);
        assert!(matches!(result, Err("tls" | "timeout")), "{result:?}");
        let got = told.recv().unwrap();
        assert!(!got.contains("AUTH") && !got.contains("MAIL"), "{got}");
    }
}

#[test]
fn a_password_is_only_given_to_a_server_that_asks() {
    let login = json!({"user": "shop", "password": "fixture-password"});
    let (port, told) = server("220 here", kind);
    assert_eq!(send(port, login.clone(), 9000), Err("auth"));
    assert!(!told.recv().unwrap().contains("AUTH"));
    let plain = |c: &str| match c {
        "AUTH PLAIN AHNob3AAZml4dHVyZS1wYXNzd29yZA==" => "235 yes",
        c if c.starts_with("AUTH") => "535 no",
        c if c.starts_with("EHLO") => "250-here\r\n250 AUTH LOGIN PLAIN",
        c => kind(c),
    };
    let (port, _) = server("220 here", plain);
    assert_eq!(send(port, login.clone(), 9000), Ok(Outcome::Accepted));
    let steps = |c: &str| match c {
        "AUTH LOGIN" | "c2hvcA==" => "334 next",
        "Zml4dHVyZS1wYXNzd29yZA==" => "235 yes",
        c if c.starts_with("EHLO") => "250-here\r\n250 auth login",
        c => kind(c),
    };
    let (port, _) = server("220 here", steps);
    assert_eq!(send(port, login, 9000), Ok(Outcome::Accepted));
    let (port, told) = server("220 here", plain);
    let wrong = json!({"user": "shop", "password": "fixture-other"});
    assert_eq!(send(port, wrong, 9000), Err("auth"));
    assert!(!told.recv().unwrap().contains("MAIL"));
}

#[test]
fn answers_are_bounded_and_make_sense() {
    let long: &'static str = Box::leak(format!("250-{}", "x".repeat(5000)).into_boxed_str());
    let many: &'static str = Box::leak(["250-x"; 200].join("\r\n").into_boxed_str());
    for reply in [
        long,
        many,
        "hello",
        "25",
        "999 x",
        "250-a\r\n550 b",
        "250/x",
        "099 x",
        "",
        "\u{1f4e7}",
    ] {
        let answer = move |c: &str| {
            if c.starts_with("EHLO") {
                reply
            } else {
                kind(c)
            }
        };
        let (port, told) = server("220 here", answer);
        assert_eq!(send(port, json!({}), 9000), Err("network"), "{reply:.20}");
        assert!(!told.recv().unwrap().contains("MAIL"));
    }
    let (port, _) = server("554 go away", kind);
    assert_eq!(send(port, json!({}), 9000), Err("network"));
    let start = Instant::now();
    let (port, _) = server("220 here", |c| {
        if c.starts_with("RCPT") {
            "wait"
        } else {
            kind(c)
        }
    });
    assert_eq!(send(port, json!({}), 1000), Err("timeout"));
    assert!(start.elapsed() < Duration::from_secs(5));
    // Nobody listens there any more.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);
    assert_eq!(send(port, json!({}), 9000), Err("network"));
}

#[test]
fn the_end_of_a_letter_is_the_point_of_no_return() {
    // After it nobody knows.
    let (port, _) = server("220 here", |c| if c == "." { "" } else { kind(c) });
    assert_eq!(send(port, json!({}), 9000), Err("unknown"));
    // Before it the letter can be taken back, also when all of it was written.
    let (port, told) = server("220 here", kind);
    let stop = Stop::default();
    assert!(stop.stop());
    let until = Instant::now() + Duration::from_secs(9);
    let result = open(port, json!({})).unwrap().send(&note(), until, &stop);
    assert_eq!(result, Err("cancelled"));
    let got = told.recv().unwrap();
    assert!(got.contains("DATA") && !got.contains("\r\n.\r\n"));
}

#[test]
fn a_letter_holds_no_command() {
    assert_eq!(
        stuffed(".\r\n..a\r\nb.\r\n").unwrap(),
        "..\r\n...a\r\nb.\r\n"
    );
    assert_eq!(stuffed("a").unwrap(), "a\r\n");
    let long = "x".repeat(999);
    for bad in ["a\nb", "a\rb", "a\r\n.\nMAIL", "a\0", &long] {
        assert!(stuffed(bad).is_err());
    }
}

#[test]
fn an_open_connection_is_the_choice_of_the_operator() {
    let check = |settings: Value| {
        let settings = serde_json::from_value(settings).map_err(|_| "json")?;
        Server::new(settings).map(|server| server.port)
    };
    let none =
        |host: &str, plain: bool| json!({"host": host, "encryption": "none", "plain": plain});
    assert_eq!(check(json!({"host": "mail.books.test"})), Ok(587));
    assert_eq!(
        check(json!({"host": "mail.books.test", "encryption": "tls"})),
        Ok(465)
    );
    for host in ["127.0.0.1", "::1"] {
        assert_eq!(check(json!({"host": host, "encryption": "none"})), Ok(1025));
    }
    for host in ["mailpit", "192.0.2.7"] {
        assert_eq!(check(none(host, true)), Ok(1025));
    }
    for bad in [
        none("localhost", false),
        none("mailpit", false),
        none("0.0.0.0", false),
        none("192.0.2.7", false),
        json!({"host": "mail.books.test", "plain": true}),
        json!({"host": "", "encryption": "tls"}),
        json!({"host": "a b"}),
        json!({"host": "a/b"}),
        json!({"host": "-a.test"}),
        json!({"host": "mail.books.test", "port": 0}),
        json!({"host": "mail.books.test", "user": "x"}),
        json!({"host": "mail.books.test", "password": "x"}),
        json!({"host": "mail.books.test", "user": "a\r\nb", "password": "x"}),
        json!({"host": "mail.books.test", "ca": "/no/such/file"}),
        json!({"host": "127.0.0.1", "encryption": "none", "ca": "/no/such/file"}),
    ] {
        assert_eq!(check(bad.clone()), Err("configuration"), "{bad}");
    }
    for bad in [
        json!({"host": "mail.books.test", "encryption": "optional"}),
        json!({"host": "mail.books.test", "verify": false}),
        json!({}),
    ] {
        assert_eq!(check(bad), Err("json"));
    }
}
