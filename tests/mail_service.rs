//! What a program can do with letters, on the provider's own frames. Run with
//! cargo test --locked --manifest-path services/Cargo.toml mail::
use super::*;
use crate::{lab, state::now_ms};
use serde_json::{Value, json};
use std::{
    io::{Read, Write},
    net::TcpListener,
    path::PathBuf,
    sync::mpsc,
};

const KEY: &str = "fixture-key";

/// A folder with the state file, and one worker that uses it.
struct Desk {
    dir: PathBuf,
    mail: Mail,
    tasks: Tasks,
    jobs: Jobs,
}

impl Desk {
    /// Windows removes no file that is still open.
    fn end(self) {
        let dir = self.dir.clone();
        drop(self);
        let _ = std::fs::remove_dir_all(dir);
    }

    fn new(settings: Value) -> Self {
        let dir = lab::folder("mail");
        Self::at(dir, settings)
    }

    /// Another worker with the same file.
    fn again(&self, settings: Value) -> Self {
        Self::at(self.dir.clone(), settings)
    }

    fn at(dir: PathBuf, settings: Value) -> Self {
        let mail = open(&dir, settings).unwrap();
        let jobs = Jobs::open(dir.join("jobs.sqlite").to_str().unwrap()).unwrap();
        Self {
            dir,
            mail,
            tasks: Tasks::default(),
            jobs,
        }
    }

    fn call(&mut self, fields: &[&str]) -> Reply {
        let fields: Vec<_> = fields.iter().map(|f| f.to_string()).collect();
        let mut reply = self
            .mail
            .call(&fields, &mut self.tasks, Some(&mut self.jobs));
        while let Ok([state, id]) = reply.as_deref()
            && state == "running"
        {
            let wait = ["task.wait", id, "4000"].map(str::to_owned);
            reply = self.tasks.call(&wait);
        }
        reply
    }

    fn send_by(&mut self, mailer: &str, limit: &str, note: &Value) -> Reply {
        let letter = fields(note);
        let mut all = vec!["mail.send", mailer, limit];
        all.extend(letter.iter().map(String::as_str));
        self.call(&all)
    }

    fn send(&mut self, note: &Value) -> Reply {
        self.send_by("", "9000", note)
    }

    fn put(&mut self, queue: &str, key: &str, note: &Value) -> Reply {
        let letter = fields(note);
        let mut all = vec!["mail.queue", "", queue, "0", "3", key];
        all.extend(letter.iter().map(String::as_str));
        self.call(&all)
    }

    /// The number of the job, and the name of the letter that it carries.
    fn queue(&mut self, key: &str, note: &Value) -> Result<(String, String), &'static str> {
        let job = self.put("outbox", key, note)?;
        let ask = ["queue.inspectWaiting", "outbox", &job[0]].map(str::to_owned);
        let payload = self.jobs.call(&ask).unwrap()[0].clone();
        assert!(payload.len() < 80);
        Ok((
            job[0].clone(),
            payload.strip_prefix("mail:").unwrap().to_owned(),
        ))
    }

    fn done(&mut self) {
        let clear = ["queue.clear", "outbox"].map(str::to_owned);
        self.jobs.call(&clear).unwrap();
    }

    fn deliver(&mut self, id: &str) -> Reply {
        self.call(&["mail.deliver", id, "9000"])
    }

    fn list(&mut self, which: &str, address: &str) -> Vec<Value> {
        let mut found = vec![];
        let mut after = "0".to_owned();
        loop {
            let row = self.call(&["mail.next", which, address, &after]).unwrap();
            let [number, _, head, text, html, files @ ..] = row.as_slice() else {
                return found;
            };
            after.clone_from(number);
            let mut note: Value = serde_json::from_str(head).unwrap();
            (note["text"], note["html"]) = (json!(text), json!(html));
            for (index, data) in files.iter().enumerate() {
                note["files"][index]["data"] = json!(data);
            }
            found.push(note);
        }
    }

    fn sql(&self, text: &str) {
        let db = Connection::open(self.dir.join("state.sqlite")).unwrap();
        db.busy_timeout(Duration::from_secs(5)).unwrap();
        db.execute_batch(text).unwrap();
    }
}

fn open(dir: &std::path::Path, settings: Value) -> Result<Mail, &'static str> {
    let state = State::new(dir.join("state.sqlite"));
    let settings = match settings {
        Value::Null => None,
        settings => Some(serde_json::from_value(settings).map_err(|_| "json")?),
    };
    Mail::open(settings, state)
}

/// A letter as a program sends it: a short part, two texts and the files.
fn fields(note: &Value) -> Vec<String> {
    let mut note = note.clone();
    let text = |value: Value| value.as_str().unwrap_or_default().to_owned();
    let mut fields = vec![text(note["text"].take()), text(note["html"].take())];
    for file in note["files"].as_array_mut().into_iter().flatten() {
        fields.push(text(file["data"].take()));
        file.as_object_mut().unwrap().remove("data");
    }
    let head = note.as_object_mut().unwrap();
    head.remove("text");
    head.remove("html");
    if head["files"].is_null() {
        head.remove("files");
    }
    fields.insert(0, note.to_string());
    fields
}

fn note(more: Value) -> Value {
    let mut note = json!({
        "from": {"email": "shop@books.test"}, "to": [{"email": "ann@books.test"}],
        "subject": "Hi", "text": "Hi Ann"
    });
    note.as_object_mut()
        .unwrap()
        .extend(more.as_object().unwrap().clone());
    note
}

/// SendGrid's interface on the loopback address. It answers with the next
/// status, and hands over what it got.
fn receiver(answers: Vec<u16>) -> (Value, mpsc::Receiver<Value>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let origin = format!("http://{}", listener.local_addr().unwrap());
    let (tell, told) = mpsc::channel();
    thread::spawn(move || {
        for status in answers {
            let (mut stream, _) = listener.accept().unwrap();
            let mut data = vec![];
            let mut buffer = [0; 65536];
            let body = loop {
                let count = stream.read(&mut buffer).unwrap();
                data.extend_from_slice(&buffer[..count]);
                let Some(end) = data.windows(4).position(|w| w == b"\r\n\r\n") else {
                    continue;
                };
                let head = String::from_utf8_lossy(&data[..end]).to_lowercase();
                assert!(head.starts_with("post /v3/mail/send ") && head.contains(KEY));
                let length = head.split("content-length: ").nth(1).unwrap();
                let length: usize = length.lines().next().unwrap().parse().unwrap();
                if data.len() >= end + 4 + length {
                    break data[end + 4..].to_vec();
                }
            };
            tell.send(serde_json::from_slice(&body).unwrap()).unwrap();
            // An answer that repeats the key and the letter reaches nobody.
            let echo = format!("{KEY} {}", String::from_utf8_lossy(&body));
            let reply = format!(
                "HTTP/1.1 {status} X\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{echo}",
                echo.len()
            );
            let _ = stream.write_all(reply.as_bytes());
        }
    });
    let mailer = json!({"transport": "sendgrid", "origin": origin, "key": KEY});
    (mailer, told)
}

fn real(mailer: Value) -> Value {
    json!({"default": "shop", "from": {"email": "shop@books.test", "name": "Books"}, "mailers": {"shop": mailer}})
}

#[test]
fn settings_are_checked_before_anything_is_sent() {
    let dir = lab::folder("mail");
    let check = |settings: Value| open(&dir, settings).map(|_| ());
    let api = || json!({"transport": "sendgrid", "key": KEY});
    let with = |name: &str, value: Value| {
        let mut settings = real(api());
        settings[name] = value;
        settings
    };
    assert_eq!(check(Value::Null), Ok(()));
    assert_eq!(check(json!({})), Ok(()));
    assert_eq!(check(json!({"default": "fake"})), Ok(()));
    assert_eq!(check(real(api())), Ok(()));
    assert_eq!(
        check(with("allowFrom", json!(["@books.test", "a@tea.test"]))),
        Ok(())
    );
    let errors = |to: Value, every: i64| with("errors", json!({"to": to, "everySeconds": every}));
    assert_eq!(check(errors(json!(["ops@books.test"]), 300)), Ok(()));
    for bad in [
        json!({"default": "shop"}),
        // Whoever really sends says as whom.
        with("from", Value::Null),
        with("from", json!({"email": "nobody"})),
        with("from", json!({"email": "a@books.test", "name": "a\nb"})),
        with("allowFrom", json!(["books.test"])),
        with("maxPerMinute", json!(0)),
        with("keepDays", json!(31)),
        with("keepBytes", json!(1)),
        with("mailers", json!({"log": api(), "shop": api()})),
        with("mailers", json!({"Shop": api(), "shop": api()})),
        real(json!({"transport": "sendgrid"})),
        real(json!({"transport": "sendgrid", "key": "a b"})),
        real(json!({"transport": "sendgrid", "key": KEY, "keyFile": "/x"})),
        real(json!({"transport": "sendgrid", "key": KEY, "origin": "http://mail.test"})),
        real(json!({"transport": "sendgrid", "key": KEY, "origin": "https://mail.test/v3"})),
        real(json!({"transport": "smtp", "host": "mailpit", "encryption": "none"})),
        errors(json!([]), 300),
        errors(json!(["nobody"]), 300),
        errors(json!(["ops@books.test"]), 0),
        json!({"errors": {"to": ["ops@books.test"]}}),
    ] {
        assert_eq!(check(bad.clone()), Err("configuration"), "{bad}");
    }
    for bad in [
        json!({"driver": "smtp"}),
        real(json!({"transport": "sendgrid", "key": KEY, "verify": false})),
        real(json!({"transport": "smtp", "host": "mail.test", "insecure": true})),
        real(json!({"transport": "ses", "key": KEY})),
    ] {
        assert_eq!(check(bad.clone()), Err("json"), "{bad}");
    }
    let _ = std::fs::remove_dir_all(dir);
}

#[test]
fn a_letter_is_checked_again_here() {
    let mut desk = Desk::new(json!({"default": "fake"}));
    let people = |count: usize| -> Vec<Value> {
        (0..count)
            .map(|n| json!({"email": format!("p{n}@books.test")}))
            .collect()
    };
    let file = |name: &str, kind: &str, data: &str| json!({"files": [{"name": name, "type": kind, "data": data}]});
    for (more, code) in [
        (json!({"from": null}), "from"),
        (json!({"from": {"email": "a@books.test\r\nX: y"}}), "input"),
        (
            json!({"from": {"email": "a@books.test", "name": "a\r\nBcc: x@y.test"}}),
            "input",
        ),
        (
            json!({"from": {"email": "a@books.test", "name": "\u{202e}gpj"}}),
            "input",
        ),
        (
            json!({"from": {"email": "a@books.test", "name": "a <x@y.test>"}}),
            "input",
        ),
        (
            json!({"from": {"email": "a@books.test", "name": "x".repeat(129)}}),
            "input",
        ),
        (json!({"to": []}), "input"),
        (json!({"to": [{"email": "a@books.test> SIZE=1"}]}), "input"),
        (
            json!({"to": [{"email": "ann@books.test", "x": 1}]}),
            "input",
        ),
        (json!({"to": people(51)}), "size"),
        (
            json!({"to": people(30), "cc": [{"email": "a@books.test"}], "bcc": people(50)}),
            "size",
        ),
        (json!({"replyTo": {"email": "x\n"}}), "input"),
        (json!({"subject": " "}), "input"),
        (json!({"subject": "a\r\nBcc: x@y.test"}), "input"),
        (json!({"subject": "x".repeat(257)}), "input"),
        (json!({"text": "a\0"}), "input"),
        (json!({"text": " ", "html": ""}), "input"),
        (json!({"headers": {"X": "y"}}), "input"),
        (json!({"text": "x".repeat(1_000_000)}), "size"),
        (file("../a.pdf", "application/pdf", "YQ=="), "input"),
        (file("a\u{202e}fdp.exe", "application/pdf", "YQ=="), "input"),
        (file("a.pdf", "application/pdf\r\nX: y", "YQ=="), "input"),
        (file("a.eml", "message/rfc822", "YQ=="), "input"),
        (file("a.pdf", "application/pdf", "YQ==\r\n"), "input"),
    ] {
        assert_eq!(desk.send(&note(more.clone())), Err(code), "{more:.80}");
    }
    for bad in ["", "[]", "{}", "null"] {
        assert_eq!(desk.call(&["mail.send", "", "9000", bad]), Err("input"));
        assert_eq!(
            desk.call(&["mail.send", "", "9000", bad, "Hi", ""]),
            Err("input")
        );
    }
    // A file without its data, and data without its file.
    let mut letter = fields(&note(file("a.txt", "text/plain", "YQ==")));
    for _ in 0..2 {
        letter.pop();
        let mut all = vec!["mail.send", "", "9000"];
        all.extend(letter.iter().map(String::as_str));
        assert_eq!(desk.call(&all), Err("input"));
        letter = [fields(&note(json!({}))), vec!["YQ==".into(), "YQ==".into()]].concat();
    }
    for (mailer, wait, code) in [
        ("other", "9000", "mailer"),
        ("", "999", "input"),
        ("", "300001", "input"),
    ] {
        assert_eq!(desk.send_by(mailer, wait, &note(json!({}))), Err(code));
    }
    assert!(desk.list("sent", "").is_empty());
    // Everybody is there once, and an open place wins over a hidden one.
    let twice = json!({"to": people(50), "cc": people(50), "bcc": people(50)});
    desk.send(&note(twice)).unwrap();
    let sent = &desk.list("sent", "P7@books.test")[0];
    assert_eq!(sent["to"].as_array().unwrap().len(), 50);
    assert_eq!((&sent["cc"], &sent["bcc"]), (&json!([]), &json!([])));
    desk.end();
}

#[test]
fn without_settings_a_letter_is_shown_and_nothing_is_stored() {
    let mut desk = Desk::new(Value::Null);
    let long = note(json!({"text": "雪".repeat(3000), "cc": [{"email": "bo@books.test"}]}));
    let shown = desk.send(&long).unwrap();
    assert_eq!(
        shown[..3],
        ["logged", "ann@books.test, bo@books.test", "Hi"]
    );
    assert_eq!(shown[3].chars().count(), 2000);
    // A name of a mailer counts nowhere here, but it has to be one.
    assert_eq!(desk.send_by("bulk", "9000", &long).unwrap()[0], "logged");
    assert_eq!(desk.send_by("a b", "9000", &long), Err("mailer"));
    let report = ["mail.report", "Type", "", "home", "text"];
    assert_eq!(desk.call(&report).unwrap(), ["off"]);
    assert!(!desk.dir.join("state.sqlite").exists());
    // A test can catch them for a while. Another worker sees that too.
    desk.call(&["mail.fake"]).unwrap();
    let mut other = desk.again(Value::Null);
    assert_eq!(other.send(&note(json!({}))).unwrap(), ["caught"]);
    assert_eq!(desk.list("sent", "ann@books.test").len(), 1);
    assert!(desk.list("sent", "nn@books.test").is_empty());
    desk.sql("UPDATE marks SET value=1 WHERE name='mail.catch.until'");
    assert_eq!(desk.send(&note(json!({}))).unwrap()[0], "logged");
    desk.call(&["mail.fake"]).unwrap();
    assert!(desk.list("sent", "").is_empty());
    desk.end();
}

#[test]
fn only_known_senders_leave_and_not_too_many() {
    let (mailer, told) = receiver(vec![202, 400, 202]);
    let mut settings = real(mailer);
    settings["maxPerMinute"] = json!(3);
    settings["allowFrom"] = json!(["@tea.test"]);
    let mut desk = Desk::new(settings);
    let unsigned = note(json!({
        "from": null, "replyTo": {"email": "help@tea.test"}, "bcc": [{"email": "cy@books.test"}],
        "html": "<p>Hi</p>", "files": [{"name": "a.txt", "type": "text/plain", "data": "YQ=="}]
    }));
    assert_eq!(desk.send(&unsigned).unwrap(), ["sent", "shop"]);
    let sent = told.recv().unwrap();
    assert_eq!(
        sent["from"],
        json!({"email": "shop@books.test", "name": "Books"})
    );
    assert_eq!(sent["reply_to"], json!({"email": "help@tea.test"}));
    assert_eq!(
        sent["personalizations"],
        json!([{"to": [{"email": "ann@books.test"}], "bcc": [{"email": "cy@books.test"}]}])
    );
    assert_eq!(sent["attachments"][0]["content"], "YQ==");
    let refused = desk.send(&note(json!({"from": {"email": "A@Tea.test"}})));
    assert_eq!(refused.unwrap(), ["refused", "shop", "400"]);
    let foreign = note(json!({"from": {"email": "boss@bank.test"}}));
    assert_eq!(desk.send(&foreign), Err("sender"));
    assert_eq!(desk.send(&note(json!({}))).unwrap(), ["sent", "shop"]);
    // Another worker shares the minute.
    let mut other = desk.again(real(json!({"transport": "sendgrid", "key": KEY})));
    other.mail = Mail {
        office: Arc::clone(&desk.mail.office),
        db: None,
    };
    assert_eq!(other.send(&note(json!({}))), Err("limit"));
    // Nobody reads or catches letters where real ones are sent.
    for fields in [
        &["mail.fake"][..],
        &["mail.next", "sent", "", "0"],
        &["mail.next", "queued", "", "0"],
    ] {
        assert_eq!(desk.call(fields), Err("real"));
    }
    desk.end();
}

#[test]
fn a_kept_letter_is_sent_once() {
    let (mailer, told) = receiver(vec![503, 202, 202]);
    let mut desk = Desk::new(real(mailer));
    let letter = note(json!({"text": "雪".repeat(100_000)}));
    let first = desk.queue("hi-ann", &letter).unwrap();
    assert_eq!(desk.queue("hi-ann", &letter).unwrap(), first);
    let id = first.1;
    assert_ne!(
        desk.queue("", &letter).unwrap().1,
        desk.queue("", &letter).unwrap().1
    );
    // The key belongs to another letter, which stays the one that is sent.
    assert_eq!(desk.queue("hi-ann", &note(json!({}))), Err("conflict"));
    let count = |desk: &Desk| -> i64 {
        let db = Connection::open(desk.dir.join("state.sqlite")).unwrap();
        db.query_row("SELECT count(*) FROM kept", [], |row| row.get(0))
            .unwrap()
    };
    assert_eq!(count(&desk), 3);
    assert_eq!(desk.put("Not a queue", "", &letter), Err("input"));
    assert_eq!(count(&desk), 3);
    assert_eq!(desk.deliver("other"), Err("gone"));
    // Refused, so it stays.
    assert_eq!(desk.deliver(&id).unwrap(), ["refused", "shop", "503"]);
    told.recv().unwrap();
    // Another worker has it.
    let hold = |until: i64| format!("UPDATE kept SET held_until_ms={until} WHERE id='{id}'");
    desk.sql(&hold(now_ms() + 20_000));
    assert_eq!(desk.deliver(&id), Err("busy"));
    // That one stopped long ago.
    desk.sql(&hold(now_ms() - 1));
    assert_eq!(desk.deliver(&id).unwrap(), ["sent", "shop"]);
    assert_eq!(told.recv().unwrap()["content"][0]["value"], letter["text"]);
    // The queue asks again, because the worker stopped before it said so.
    assert_eq!(desk.deliver(&id).unwrap()[0], "sent");
    assert!(told.try_recv().is_err());
    // To be sent once more after that is a new wish.
    desk.done();
    assert_eq!(desk.queue("hi-ann", &letter).unwrap().1, id);
    assert_eq!(desk.deliver(&id).unwrap(), ["sent", "shop"]);
    // Too old.
    let id = desk.queue("", &letter).unwrap().1;
    desk.sql("UPDATE kept SET at_ms=at_ms-604900000");
    desk.queue("", &letter).unwrap();
    assert_eq!(desk.deliver(&id), Err("gone"));
    desk.end();
}

#[test]
fn a_letter_for_much_later_is_still_there() {
    let (mailer, told) = receiver(vec![202]);
    let mut settings = real(mailer);
    settings["keepDays"] = json!(1);
    let mut desk = Desk::new(settings);
    let letter = fields(&note(json!({})));
    let mut all = vec!["mail.queue", "", "outbox", "172800", "3", ""];
    all.extend(letter.iter().map(String::as_str));
    let job = desk.call(&all).unwrap();
    let ask = ["queue.inspectWaiting", "outbox", &job[0]].map(str::to_owned);
    let payload = desk.jobs.call(&ask).unwrap()[0].clone();
    // Two days later, when another one comes.
    desk.sql("UPDATE kept SET at_ms=at_ms-172800000");
    desk.queue("", &note(json!({}))).unwrap();
    let id = payload.strip_prefix("mail:").unwrap();
    assert_eq!(desk.deliver(id).unwrap(), ["sent", "shop"]);
    drop(told);
    for bad in ["-1", "2592001", "x"] {
        all[3] = bad;
        assert_eq!(desk.call(&all), Err("input"));
    }
    desk.end();
}

/// A mail server on loopback. With the end of a letter it does `then`, and
/// takes the letter.
fn takes(then: impl Fn() + Send + 'static) -> (Value, mpsc::Receiver<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let (tell, told) = mpsc::channel();
    thread::spawn(move || {
        for stream in listener.incoming() {
            let mut stream = stream.unwrap();
            let _ = stream.write_all(b"220 here\r\n");
            let (mut got, mut byte) = (String::new(), [0]);
            let mut letter = false;
            while stream.read(&mut byte).is_ok_and(|n| n == 1) {
                got.push(byte[0].into());
                if !got.ends_with("\r\n") {
                    continue;
                }
                let line = std::mem::take(&mut got);
                if letter && line != ".\r\n" {
                    continue;
                }
                if letter {
                    then();
                    tell.send(()).unwrap();
                }
                letter = line == "DATA\r\n";
                let reply: &[u8] = if letter { b"354 go\r\n" } else { b"250 ok\r\n" };
                let _ = stream.write_all(reply);
            }
        }
    });
    let mailer =
        json!({"transport": "smtp", "host": "127.0.0.1", "port": port, "encryption": "none"});
    (mailer, told)
}

#[test]
fn a_full_disk_does_not_send_a_letter_twice() {
    let dir = lab::folder("mail");
    let file = dir.join("state.sqlite");
    // From the moment the server has the letter, nothing can be written.
    let (mailer, told) = takes(move || {
        let db = Connection::open(&file).unwrap();
        db.busy_timeout(Duration::from_secs(5)).unwrap();
        db.execute_batch(
            "CREATE TRIGGER full BEFORE UPDATE ON kept BEGIN SELECT RAISE(FAIL, 'full'); END;",
        )
        .unwrap();
    });
    let mut desk = Desk::at(dir, real(mailer));
    let id = desk.queue("", &note(json!({}))).unwrap().1;
    // Told as a failure, the queue would try it again.
    assert_eq!(desk.deliver(&id).unwrap(), ["sent", "shop"]);
    // And whoever asks again meanwhile finds it held.
    assert_eq!(desk.deliver(&id), Err("busy"));
    assert_eq!(told.try_iter().count(), 1);
    desk.end();
}

#[test]
fn a_letter_waits_for_its_turn_and_the_file_has_an_end() {
    let (mailer, told) = receiver(vec![202, 202]);
    let mut settings = real(mailer);
    settings["maxPerMinute"] = json!(1);
    settings["keepBytes"] = json!(1 << 20);
    let mut desk = Desk::new(settings);
    let large = note(json!({"text": "x".repeat(600_000)}));
    let first = desk.queue("", &large).unwrap().1;
    assert_eq!(desk.queue("", &large), Err("full"));
    assert_eq!(desk.deliver(&first).unwrap()[0], "sent");
    let second = desk.queue("", &large).unwrap().1;
    // The next minute is too far away, so the letter stays for later.
    assert_eq!(desk.deliver(&second), Err("limit"));
    desk.sql(&format!("UPDATE slots SET next_ms={}", now_ms() + 1000));
    assert_eq!(desk.deliver(&second).unwrap()[0], "sent");
    assert_eq!(told.iter().count(), 2);
    desk.end();
}

#[test]
fn a_test_sees_what_is_queued_and_what_is_sent() {
    let mut desk = Desk::new(json!({"default": "fake"}));
    desk.queue("", &note(json!({"subject": "Before"}))).unwrap();
    desk.call(&["mail.fake"]).unwrap();
    assert!(desk.list("queued", "").is_empty());
    let later = note(json!({"subject": "Later"}));
    let id = desk.queue("later", &later).unwrap().1;
    assert_eq!(desk.list("queued", "ann@books.test")[0]["subject"], "Later");
    assert!(desk.list("sent", "").is_empty());
    assert_eq!(desk.deliver(&id).unwrap(), ["caught"]);
    assert!(desk.list("queued", "").is_empty());
    assert_eq!(desk.list("sent", "")[0]["subject"], "Later");
    // The same one once more, in the next test.
    desk.done();
    desk.call(&["mail.fake"]).unwrap();
    desk.queue("later", &later).unwrap();
    assert_eq!(desk.list("queued", "ann@books.test").len(), 1);
    assert!(desk.list("sent", "").is_empty());
    // More than fits in one answer, and quotes that take two bytes in JSON.
    for _ in 0..4 {
        desk.send(&note(json!({"text": "\"".repeat(900_000)})))
            .unwrap();
    }
    assert_eq!(desk.list("sent", "").len(), 4);
    // With the text that is made of long HTML it still fits.
    desk.call(&["mail.fake"]).unwrap();
    let page = "<p>雪</p>".repeat(100_000);
    for html in [&page[..600_000], &page[..990_000]] {
        desk.send(&note(json!({"text": "", "html": html}))).unwrap();
    }
    let sent = desk.list("sent", "");
    let lengths: Vec<_> = sent
        .iter()
        .map(|n| n["text"].as_str().unwrap().len())
        .collect();
    assert!(
        (100_000..103_000).contains(&lengths[0]) && lengths[1] < 5,
        "{lengths:?}"
    );
    desk.sql("UPDATE caught SET size=67108864 WHERE seq=(SELECT max(seq) FROM caught)");
    assert_eq!(desk.send(&note(json!({}))), Err("full"));
    desk.end();
}

#[test]
fn failures_share_one_letter_in_each_period() {
    let mut settings = json!({"default": "fake", "from": {"email": "shop@books.test"}});
    settings["errors"] = json!({"to": ["ops@books.test"], "everySeconds": 2});
    let mut desk = Desk::new(settings.clone());
    let mut other = desk.again(settings);
    let report = |desk: &mut Desk, kind: &str, message: &str| {
        let fields = ["mail.report", kind, "KS_X", "checkout", message];
        assert_eq!(desk.call(&fields).unwrap(), ["reported"]);
    };
    // The first one goes at once.
    report(&mut desk, "Type", &"m\r\nBcc: x@y.test ".repeat(99));
    let start = Instant::now();
    let first = loop {
        let first = desk.list("sent", "ops@books.test");
        if !first.is_empty() {
            break first;
        }
        assert!(start.elapsed() < Duration::from_secs(2));
    };
    assert_eq!(first.len(), 1);
    assert!(!first[0]["subject"].as_str().unwrap().contains("Bcc"));
    let text = first[0]["text"].as_str().unwrap();
    assert!(text.contains("checkout") && text.contains("KS_X") && text.len() < 800);
    // The rest waits for one more, from whatever worker.
    for count in 0..60 {
        report(&mut desk, "Network", "");
        report(&mut other, &format!("Type {count}"), "");
        report(&mut other, &format!("More {count}"), "");
    }
    let start = Instant::now();
    while desk.list("sent", "").len() < 2 {
        assert!(start.elapsed() < Duration::from_secs(20));
        thread::sleep(Duration::from_millis(50));
    }
    // Slow machines can need more than one period for the reports.
    let mut lines = 0;
    let mut total = 0;
    let start = Instant::now();
    while total < 180 {
        assert!(start.elapsed() < Duration::from_secs(20));
        let sent = desk.list("sent", "");
        let texts: Vec<_> = sent[1..]
            .iter()
            .map(|n| n["text"].as_str().unwrap())
            .collect();
        let counts = texts
            .iter()
            .flat_map(|t| t.lines())
            .filter_map(|l| l.strip_prefix("Times: "));
        let counts: Vec<i64> = counts.map(|count| count.parse().unwrap()).collect();
        (total, lines) = (counts.iter().sum(), counts.len());
        thread::sleep(Duration::from_millis(50));
    }
    assert_eq!(total, 180);
    assert!(lines < 180);
    desk.end();
}

#[test]
fn a_failure_that_could_not_be_mailed_stays() {
    let (mailer, told) = receiver(vec![500, 202]);
    let mut settings = real(mailer);
    settings["errors"] = json!({"to": ["ops@books.test"], "everySeconds": 1});
    let mut desk = Desk::new(settings);
    // Refused here, or to the thread that looks now and then.
    let _ = desk.call(&["mail.report", "Type", "", "", "lost?"]);
    told.recv_timeout(Duration::from_secs(20)).unwrap();
    let again = told.recv_timeout(Duration::from_secs(20)).unwrap();
    assert_eq!(
        again["personalizations"][0]["to"][0]["email"],
        "ops@books.test"
    );
    assert!(
        again["content"][0]["value"]
            .as_str()
            .unwrap()
            .contains("lost?")
    );
    desk.end();
}
