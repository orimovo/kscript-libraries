//! Requests that outlive the call that started them.
use super::*;
use crate::lab;
use std::{
    io::{Read, Write},
    net::TcpListener,
    path::{Path, PathBuf},
    sync::atomic::AtomicUsize,
};

/// A server that takes `/MILLIS` and answers with what it got after that time.
struct Desk {
    origin: String,
    hits: Arc<AtomicUsize>,
    client: Client,
    later: Later,
    dir: PathBuf,
}

fn later(dir: &Path) -> Later {
    Later::new(State::new(dir.join("state.sqlite")))
}

fn desk() -> Desk {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let origin = format!("http://{}", listener.local_addr().unwrap());
    let hits = Arc::new(AtomicUsize::new(0));
    let seen = Arc::clone(&hits);
    thread::spawn(move || {
        for mut stream in listener.incoming().flatten() {
            seen.fetch_add(1, SeqCst);
            thread::spawn(move || {
                let mut data = [0; 4096];
                let count = stream.read(&mut data).unwrap();
                let text = String::from_utf8_lossy(&data[..count]).into_owned();
                let path = text.split(['/', ' ']).nth(2).unwrap();
                thread::sleep(Duration::from_millis(path.parse().unwrap()));
                let body = text.split("\r\n\r\n").nth(1).unwrap();
                let size = body.len() + 2;
                let _ = write!(
                    stream,
                    "HTTP/1.1 201 Created\r\nConnection: close\r\nContent-Length: {size}\r\n\r\n{body}"
                );
                let _ = stream.write_all(b"\0\xff");
            });
        }
    });
    let dir = lab::folder("later");
    Desk {
        client: Client::open(std::slice::from_ref(&origin)).unwrap(),
        later: later(&dir),
        origin,
        hits,
        dir,
    }
}

impl Desk {
    fn start(&mut self, path: &str, time: &str, limit: &str) -> Result<String> {
        let url = format!("{}{path}", self.origin);
        let fields = [
            "http.start",
            "POST",
            &url,
            time,
            limit,
            "",
            "X-Key",
            "k-7431",
        ];
        let fields = fields.map(str::to_owned);
        let (values, body) = self
            .later
            .start(&self.client, &fields, b"order 5512".into())?;
        assert_eq!((values[0].as_str(), body), ("running", None));
        Ok(values[1].clone())
    }

    fn wait(&mut self, id: &str, millis: &str) -> Answer {
        wait(&mut self.later, id, millis)
    }

    fn sql(&self, text: &str) {
        let db = State::new(self.dir.join("state.sqlite")).open().unwrap();
        db.execute_batch(text).unwrap();
    }
}

fn wait(later: &mut Later, id: &str, millis: &str) -> Answer {
    later.wait(&["http.wait", id, millis].map(str::to_owned), None)
}

#[test]
fn a_later_request_in_another_worker_reads_the_answer() {
    let mut desk = desk();
    assert_eq!(desk.wait("x", "0"), Err("gone"));
    assert!(!desk.dir.join("state.sqlite").exists());
    let id = desk.start("/1300", "60000", "100").unwrap();
    assert_eq!(desk.wait(&id, "0").unwrap().0, ["running", &id]);
    // Nothing of the request is in the file, and nor is its key.
    for file in std::fs::read_dir(&desk.dir).unwrap() {
        let data = std::fs::read(file.unwrap().path()).unwrap();
        for secret in [&b"k-7431"[..], b"order 5512"] {
            assert!(!data.windows(secret.len()).any(|part| part == secret));
        }
    }
    let mut other = later(&desk.dir);
    let (values, body) = wait(&mut other, &id, "4000").unwrap();
    assert_eq!(values[..2], ["201", ""]);
    assert_eq!(body.unwrap(), b"order 5512\0\xff");
    // Once more after a lost reply, and then no longer.
    assert!(desk.wait(&id, "0").is_ok());
    desk.sql("UPDATE calls SET until_ms=until_ms-60001");
    assert_eq!(desk.wait(&id, "0"), Err("gone"));
    assert_eq!(desk.hits.load(SeqCst), 1);
}

#[test]
fn a_request_of_a_process_that_ended_is_not_sent_again() {
    let mut desk = desk();
    let id = desk.start("/600", "60000", "100").unwrap();
    desk.sql("UPDATE calls SET until_ms=0");
    for _ in 0..2 {
        assert_eq!(desk.wait(&id, "0"), Err("lost"));
    }
    // Its own thread comes too late.
    thread::sleep(Duration::from_millis(900));
    assert_eq!(desk.wait(&id, "0"), Err("lost"));
    assert_eq!(desk.hits.load(SeqCst), 1);
}

#[test]
fn what_goes_wrong_has_a_code() {
    let mut desk = desk();
    for (path, time, limit, code) in [
        ("/0", "900001", "100", "input"),
        ("/0", "0", "100", "input"),
        ("/0", "1000", "1048577", "input"),
        ("/#", "1000", "100", "input"),
    ] {
        assert_eq!(desk.start(path, time, limit), Err(code));
    }
    let elsewhere = ["http.start", "GET", "https://example.org/", "1000", "9", ""];
    let elsewhere = elsewhere.map(str::to_owned);
    let refused = desk.later.start(&desk.client, &elsewhere, vec![]);
    assert_eq!(refused, Err("denied"));
    assert_eq!(desk.hits.load(SeqCst), 0);
    let late = desk.start("/5000", "50", "100").unwrap();
    let large = desk.start("/0", "4000", "11").unwrap();
    assert_eq!(desk.wait(&late, "4000"), Err("timeout"));
    assert_eq!(desk.wait(&large, "4000"), Err("limit"));
    for millis in ["-1", "4001", "x"] {
        assert_eq!(desk.wait(&late, millis), Err("input"));
    }
}

#[test]
fn a_few_run_at_once_and_the_file_stays_small() {
    let mut desk = desk();
    let ids: Vec<_> = (0..MAX_RUNNING)
        .map(|_| desk.start("/700", "4000", "100").unwrap())
        .collect();
    assert_eq!(desk.start("/0", "4000", "100"), Err("busy"));
    for id in &ids {
        assert!(desk.wait(id, "4000").unwrap().1.is_some());
    }
    // The oldest answer makes room for a new one.
    desk.sql("UPDATE calls SET body=zeroblob(8388608)");
    thread::sleep(Duration::from_millis(50));
    let id = desk.start("/0", "4000", "100").unwrap();
    assert!(desk.wait(&id, "4000").is_ok());
    let left = ids.iter().filter(|id| desk.wait(id, "0") != Err("gone"));
    assert_eq!(left.count(), MAX_RUNNING - 1);
}

#[test]
fn an_answer_that_arrives_while_a_start_waits_for_the_file_is_kept() {
    let dir = lab::folder("later");
    let mut starting = later(&dir);
    starting.open().unwrap();
    // Somebody else writes, so the new request waits for the file.
    let mut other = State::new(dir.join("state.sqlite")).open().unwrap();
    let held = write(&mut other).unwrap();
    let start = thread::spawn(move || add(starting.open().unwrap()).unwrap());
    thread::sleep(Duration::from_millis(300));
    // And there ends a request: its answer is kept from this moment.
    let now = now_ms();
    held.execute(
        "INSERT INTO calls VALUES('earlier','','[]',x'',?1,?2)",
        params![now, now + KEEP_MS],
    )
    .unwrap();
    held.commit().unwrap();
    start.join().unwrap();
    let found: i64 = other
        .query_row("SELECT count(*) FROM calls WHERE id='earlier'", [], |row| {
            row.get(0)
        })
        .unwrap();
    assert_eq!(found, 1);
    // Windows removes no folder that holds an open file.
    drop(other);
    std::fs::remove_dir_all(dir).unwrap();
}
