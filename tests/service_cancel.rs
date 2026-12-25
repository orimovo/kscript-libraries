//! `within` and `cancel` frames on a real pipe (services/README.md, "Stop a
//! read"). Scripts can send them too, so no order of them may cost the pipe
//! its one reply per frame or reach another request.
use super::*;
use std::{
    io::{PipeReader, PipeWriter, pipe},
    net::{TcpListener, TcpStream},
    path::PathBuf,
    sync::atomic::{AtomicUsize, Ordering},
    time::{Duration, Instant},
};

/// Well under the five seconds a read may take, and enough for a busy runner.
const SOON: Duration = Duration::from_secs(3);
/// Long enough for a read to have started.
const STARTED: Duration = Duration::from_millis(150);

struct Host {
    input: Option<PipeWriter>,
    replies: mpsc::Receiver<Reply>,
    ended: mpsc::Receiver<bool>,
}

fn encode(fields: &[&str]) -> Vec<u8> {
    let mut data = vec![];
    for field in fields {
        data.extend((field.len() as u32).to_le_bytes());
        data.extend(field.as_bytes());
    }
    let mut frame = (data.len() as u32).to_le_bytes().to_vec();
    frame.extend(data);
    frame
}

/// The error codes a test expects, so that a reply compares with `Err`.
fn code(text: &str) -> &'static str {
    [
        "cancelled",
        "not_running",
        "input",
        "read_only",
        "timeout",
        "sql_limit",
        "sql_busy",
        "denied",
        "operation",
        "sql_error",
        "database_unavailable",
        "host_version",
        "transaction_open",
        "transaction_expired",
    ]
    .into_iter()
    .find(|known| *known == text)
    .unwrap_or_else(|| panic!("unexpected code {text}"))
}

fn replies(mut output: PipeReader) -> mpsc::Receiver<Reply> {
    let (send, receive) = mpsc::channel();
    thread::spawn(move || {
        while let Ok(Some((mut fields, _))) = wire::read(&mut output) {
            let error = fields.remove(0);
            let reply = if error.is_empty() {
                Ok(fields)
            } else {
                Err(code(&error))
            };
            if send.send(reply).is_err() {
                break;
            }
        }
    });
    receive
}

impl Host {
    fn new(config: Config) -> Self {
        let (input, to_host) = (pipe().unwrap(), pipe().unwrap());
        let (end, ended) = mpsc::channel();
        thread::spawn(move || {
            let mut services = Services::open(config).unwrap();
            let clean = serve(input.0, to_host.1, &mut services).is_ok();
            let _ = end.send(clean);
        });
        Self {
            input: Some(input.1),
            replies: replies(to_host.0),
            ended,
        }
    }

    fn sql(database: &str) -> Self {
        Self::new(Config {
            database: Some(database.into()),
            ..Config::default()
        })
    }

    fn send(&mut self, fields: &[&str]) {
        let input = self.input.as_mut().unwrap();
        input.write_all(&encode(fields)).unwrap();
    }

    fn reply(&self) -> Reply {
        self.replies.recv_timeout(Duration::from_secs(10)).unwrap()
    }

    fn call(&mut self, fields: &[&str]) -> Reply {
        self.send(fields);
        self.reply()
    }

    fn silent(&self) -> bool {
        self.replies.try_recv().is_err()
    }

    /// Sends a read, cancels it once it runs and checks both replies.
    fn stop(&mut self, id: &str, read: &[&str]) {
        self.send(&[&["within", id, "5000", "read"], read].concat());
        thread::sleep(STARTED);
        assert!(self.silent(), "the read must still run");
        let start = Instant::now();
        assert_eq!(self.call(&["cancel", id]), Err("cancelled"));
        assert_eq!(self.reply(), Ok(vec![]));
        assert!(start.elapsed() < SOON);
    }
}

struct Scratch(PathBuf);

impl Scratch {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(format!("ks-cancel-{name}-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    fn file(&self) -> String {
        self.0.join("app.db").to_str().unwrap().into()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

const TABLE: &[&str] = &[
    "sql.migrate",
    "1",
    "1",
    "CREATE TABLE ks_cancel (id INTEGER)",
    "1",
    "DROP TABLE ks_cancel",
];
const ONE: &[&str] = &["sql.query", "SELECT 1 AS n", "0"];
/// 100 rows joined eight times: far more work than any deadline allows.
const SLOW: &[&str] = &[
    "sql.query",
    "SELECT count(*) AS n FROM ks_cancel a, ks_cancel b, ks_cancel c, ks_cancel d, \
     ks_cancel e, ks_cancel f, ks_cancel g, ks_cancel h",
    "0",
];

fn one() -> Reply {
    Ok(vec!["1".into(), "n".into(), "i1".into()])
}

fn filled(scratch: &Scratch) -> Host {
    let mut host = Host::sql(&scratch.file());
    host.call(TABLE).unwrap();
    let mut rows = String::from("INSERT INTO ks_cancel VALUES (0)");
    (1..100).for_each(|n| rows += &format!(", ({n})"));
    host.call(&["sql.execute", &rows, "0"]).unwrap();
    host
}

#[test]
fn a_control_frame_gets_one_reply_and_stops_nothing() {
    let scratch = Scratch::new("control");
    let mut host = Host::sql(&scratch.file());
    assert_eq!(
        host.call(&["features"]),
        Ok(["within", "bytes", "stream"].map(String::from).to_vec())
    );
    for (frame, code) in [
        (&["features", ""][..], "input"),
        (&["cancel"], "input"),
        (&["cancel", ""], "input"),
        (&["cancel", "x"], "input"),
        (&["cancel", "-1"], "input"),
        (&["cancel", "+1"], "input"),
        (&["cancel", "01"], "input"),
        (&["cancel", " 1"], "input"),
        (&["cancel", "18446744073709551616"], "input"),
        (&["cancel", "1", "1"], "input"),
        // Well formed, with nothing to stop.
        (&["cancel", "1"], "not_running"),
        (&["cancel", "18446744073709551615"], "not_running"),
        (&["within"], "input"),
        (&["within", "1"], "input"),
        (&["within", "x", "9", "read", "sql.query"], "input"),
        (&["within", "1", "x", "read", "sql.query"], "input"),
        (&["within", "1", "0", "read", "sql.query"], "input"),
        (&["within", "1", "-9", "read", "sql.query"], "input"),
        // Only a marked read can be stopped halfway.
        (&["within", "1", "9"], "read_only"),
        (
            &["within", "1", "9", "sql.query", "SELECT 1 AS n", "0"],
            "read_only",
        ),
        (&["within", "1", "9", "cancel", "1"], "read_only"),
        (&["within", "1", "900", "read"], "read_only"),
        (
            &[
                "within",
                "1",
                "900",
                "read",
                "sql.execute",
                "DELETE FROM a",
                "0",
            ],
            "read_only",
        ),
        (
            &["within", "1", "900", "read", "within", "2", "9"],
            "read_only",
        ),
        (
            &["within", "1", "900", "read", "http.request", "POST"],
            "read_only",
        ),
        (
            &["within", "1", "900", "read", "http.request", "GET"],
            "denied",
        ),
        (
            &["read", "within", "1", "900", "read", "sql.query"],
            "read_only",
        ),
    ] {
        assert_eq!(host.call(frame), Err(code), "{frame:?}");
        assert!(host.silent(), "{frame:?}");
    }
    // An older host sends the mark alone, or none.
    assert_eq!(host.call(&[&["read"], ONE].concat()), one());
    assert_eq!(host.call(ONE), one());
    let within = [&["within", "1", "5000", "read"], ONE].concat();
    assert_eq!(host.call(&within), one());
    // A cancel that comes after the reply, twice.
    assert_eq!(host.call(&["cancel", "1"]), Err("not_running"));
    assert_eq!(host.call(&["cancel", "1"]), Err("not_running"));
    assert_eq!(host.call(&within), one());
    // The host may ask for less time than the limit, never more.
    let long = ["within", "2", "18446744073709551615", "read"];
    assert_eq!(host.call(&[&long[..], ONE].concat()), one());
}

#[test]
fn a_cancel_stops_only_the_read_it_names() {
    let scratch = Scratch::new("named");
    let mut host = filled(&scratch);
    host.stop("7", SLOW);
    assert_eq!(host.call(ONE), one());

    // A stale id, then a malformed one, leave the running read alone. The
    // provider reads one frame ahead, so each needs a read of its own.
    for (wrong, code) in [("7", "not_running"), ("08", "input"), ("9", "not_running")] {
        host.send(&[&["within", "8", "400", "read"], SLOW].concat());
        host.send(&["cancel", wrong]);
        assert_eq!(host.reply(), Err("sql_limit"), "{wrong}");
        assert_eq!(host.reply(), Err(code), "{wrong}");
    }

    // Sent twice while the read runs: one stops it, both are answered.
    host.send(&[&["within", "10", "5000", "read"], SLOW].concat());
    host.send(&["cancel", "10"]);
    host.send(&["cancel", "10"]);
    host.send(ONE);
    assert_eq!(host.reply(), Err("cancelled"));
    assert_eq!(host.reply(), Ok(vec![]));
    assert_eq!(host.reply(), Err("not_running"));
    assert_eq!(host.reply(), one());

    // An ordinary call has no id. Nothing sent behind it can stop it.
    host.send(&["sql.execute", "DELETE FROM ks_cancel", "0"]);
    host.send(&["cancel", "10"]);
    assert_eq!(host.reply(), Ok(vec!["100".into()]));
    assert_eq!(host.reply(), Err("not_running"));
}

#[test]
fn another_worker_keeps_its_read() {
    let scratch = Scratch::new("workers");
    let mut first = filled(&scratch);
    let mut second = Host::sql(&scratch.file());
    // The same id on both: an id only means something on its own pipe.
    second.send(&[&["within", "1", "1500", "read"], SLOW].concat());
    first.stop("1", SLOW);
    assert!(second.silent());
    assert_eq!(second.reply(), Err("sql_limit"));
}

#[test]
fn a_cancel_that_races_the_reply_never_reaches_the_next_request() {
    let scratch = Scratch::new("race");
    let mut host = filled(&scratch);
    let quick = [
        "sql.query",
        "SELECT count(*) AS n FROM ks_cancel a, ks_cancel b",
        "0",
    ];
    for round in 0..200_u64 {
        let id = round.to_string();
        host.send(&[&["within", &id, "5000", "read"], &quick[..]].concat());
        thread::sleep(Duration::from_micros(round * 5));
        host.send(&["cancel", &id]);
        host.send(&quick);
        let (read, cancel) = (host.reply(), host.reply());
        // The two replies always agree on what happened.
        if cancel.is_ok() {
            assert_eq!(read, Err("cancelled"));
        } else {
            assert_eq!(
                (read.unwrap()[2].as_str(), cancel),
                ("i10000", Err("not_running"))
            );
        }
        assert_eq!(host.reply().unwrap()[2], "i10000");
    }
}

#[test]
fn sqlite_waits_for_a_writer_only_until_the_cancel() {
    let scratch = Scratch::new("writer");
    let mut host = filled(&scratch);
    let writer = rusqlite::Connection::open(scratch.file()).unwrap();
    writer.execute_batch("BEGIN EXCLUSIVE").unwrap();
    let count = ["sql.query", "SELECT count(*) AS n FROM ks_cancel", "0"];
    host.stop("1", &count);
    // Its deadline ends the wait too.
    let start = Instant::now();
    let short = [&["within", "2", "200", "read"], &count[..]].concat();
    assert_eq!(host.call(&short), Err("timeout"));
    assert!(start.elapsed() < SOON);
    // A read that is not cancelled gets its rows once the writer is done.
    host.send(&[&["within", "3", "5000", "read"], &count[..]].concat());
    thread::sleep(STARTED);
    writer.execute_batch("COMMIT").unwrap();
    assert_eq!(host.reply().unwrap()[2], "i100");
}

#[test]
fn a_host_that_goes_away_stops_its_read() {
    let scratch = Scratch::new("gone");
    for broken in [false, true] {
        let mut host = if broken {
            Host::sql(&scratch.file())
        } else {
            filled(&scratch)
        };
        host.send(&[&["within", "1", "5000", "read"], SLOW].concat());
        thread::sleep(STARTED);
        if broken {
            // Too short to be a frame.
            let input = host.input.as_mut().unwrap();
            input.write_all(&[1, 0, 0, 0, 0]).unwrap();
        } else {
            host.input = None;
        }
        let clean = host.ended.recv_timeout(SOON).unwrap();
        assert_eq!(clean, !broken);
    }
}

/// Answers `/fast`. Never answers `/slow`, and reports when its socket closes.
fn origin() -> (String, Arc<AtomicUsize>, mpsc::Receiver<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let origin = format!("http://{}", listener.local_addr().unwrap());
    let slow = Arc::new(AtomicUsize::new(0));
    let (closed, closes) = mpsc::channel();
    let seen = Arc::clone(&slow);
    let answer = move |mut stream: TcpStream| {
        let (seen, closed) = (Arc::clone(&seen), closed.clone());
        thread::spawn(move || {
            let (mut request, mut byte) = (vec![], [0]);
            while matches!(stream.read(&mut byte), Ok(1)) {
                request.push(byte[0]);
                if !request.ends_with(b"\r\n\r\n") {
                    continue;
                }
                if request.starts_with(b"GET /slow") {
                    seen.fetch_add(1, Ordering::SeqCst);
                    let _ = stream.read(&mut byte);
                    let _ = closed.send(());
                    return;
                }
                let reply = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok";
                stream.write_all(reply).unwrap();
                request.clear();
            }
        });
    };
    thread::spawn(move || listener.incoming().flatten().for_each(answer));
    (origin, slow, closes)
}

#[test]
fn a_cancelled_request_closes_its_connection_and_is_not_sent_again() {
    let (origin, slow, closes) = origin();
    let mut host = Host::new(Config {
        origins: vec![origin.clone()],
        ..Config::default()
    });
    let (slow_url, fast_url) = (format!("{origin}/slow"), format!("{origin}/fast"));
    let get = |url| ["http.request", "GET", url, "4000", "10", ""];
    let fast = |host: &mut Host| {
        let within = [&["within", "9", "5000", "read"], &get(&fast_url)[..]].concat();
        assert_eq!(host.call(&within).unwrap()[..2], ["200", "ok"]);
        assert_eq!(host.call(&get(&fast_url)).unwrap()[..2], ["200", "ok"]);
    };
    fast(&mut host);
    host.stop("1", &get(&slow_url));
    closes.recv_timeout(SOON).unwrap();
    fast(&mut host);
    // The deadline of the read is shorter than the timeout it asked for.
    let start = Instant::now();
    let short = [&["within", "2", "200", "read"], &get(&slow_url)[..]].concat();
    assert_eq!(host.call(&short), Err("timeout"));
    assert!(start.elapsed() < SOON);
    closes.recv_timeout(SOON).unwrap();
    fast(&mut host);
    assert_eq!(slow.load(Ordering::SeqCst), 2);
}

/// Sessions of this database busy with a `pg_sleep` statement, seen from
/// outside. Parsing it counts too, so this proves that none is left, not that
/// one sleeps.
fn sleepers(observer: &mut postgres::Client) -> i64 {
    sessions(observer, "state = 'active'")
}

/// Whether one session is inside `pg_sleep`. Only then has the server all it
/// needs to go on without the client.
fn asleep(observer: &mut postgres::Client) -> bool {
    sessions(observer, "wait_event = 'PgSleep'") == 1
}

fn sessions(observer: &mut postgres::Client, filter: &str) -> i64 {
    let query = format!(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() \
         AND pid <> pg_backend_pid() AND query LIKE '%pg_sleep%' AND {filter}"
    );
    observer.query_one(&query, &[]).unwrap().get(0)
}

fn eventually(what: &str, mut check: impl FnMut() -> bool) {
    let start = Instant::now();
    while !check() {
        assert!(start.elapsed() < SOON, "{what}");
        thread::sleep(Duration::from_millis(10));
    }
}

fn sleep(seconds: &'static str) -> [&'static str; 4] {
    // Bound as text: `void` is no column type a query may return.
    let text = "SELECT 1 AS n FROM (SELECT pg_sleep($1::text::float8)) s";
    ["sql.query", text, "1", seconds]
}

fn cancel_on_postgres(config: impl Fn() -> Config, observer: &str) {
    let mut observer = postgres::Client::connect(observer, postgres::NoTls).unwrap();
    let mut host = Host::new(config());
    let pid = ["sql.query", "SELECT pg_backend_pid() AS n", "0"];
    let exists = |observer: &mut postgres::Client, pid: &str| {
        let query = format!("SELECT count(*) FROM pg_stat_activity WHERE pid = {pid}");
        observer.query_one(&query, &[]).unwrap().get::<_, i64>(0) == 1
    };

    // The backend is gone as soon as the cancel is acknowledged.
    let first = host.call(&pid).unwrap()[2][1..].to_owned();
    host.send(&[&["within", "1", "5000", "read"], &sleep("t4.5")[..]].concat());
    eventually("the read must start", || asleep(&mut observer));
    assert_eq!(host.call(&["cancel", "1"]), Err("cancelled"));
    assert_eq!(host.reply(), Ok(vec![]));
    assert_eq!(sleepers(&mut observer), 0);
    eventually("the session must close", || !exists(&mut observer, &first));
    let second = host.call(&pid).unwrap()[2][1..].to_owned();
    assert_ne!(first, second);

    // Another worker sleeps through a cancel with the same id.
    let mut other = Host::new(config());
    assert_eq!(other.call(ONE), one());
    other.send(&[&["within", "2", "5000", "read"], &sleep("t1")[..]].concat());
    host.stop("2", &sleep("t4.5"));
    assert_eq!(other.reply(), one());

    // The deadline travels, ends the statement by itself and leaves the
    // session and its usual limit alone.
    let current = host.call(&pid).unwrap();
    let limit = [
        "sql.query",
        "SELECT current_setting('statement_timeout') AS n",
        "0",
    ];
    let sent = host.call(&[&["within", "3", "700", "read"], &limit[..]].concat());
    let sent = sent.unwrap()[2].clone();
    let sent: u32 = sent[1..].strip_suffix("ms").unwrap().parse().unwrap();
    assert!((1..=701).contains(&sent), "{sent}");
    let short = [&["within", "4", "300", "read"], &sleep("t4.5")[..]].concat();
    assert_eq!(host.call(&short), Err("sql_limit"));
    assert_eq!(sleepers(&mut observer), 0);
    assert_eq!(host.call(&limit).unwrap()[2], "t5s");
    assert_eq!(host.call(&pid).unwrap(), current);

    // Whenever the cancel lands, the request after it is untouched.
    let quick = [
        "sql.query",
        "SELECT 1 AS n FROM (SELECT pg_sleep(0.004)) s",
        "0",
    ];
    for round in 10..50_u64 {
        let id = round.to_string();
        host.send(&[&["within", &id, "5000", "read"], &quick[..]].concat());
        thread::sleep(Duration::from_micros(round * 200));
        host.send(&["cancel", &id]);
        host.send(&quick);
        let (read, cancel) = (host.reply(), host.reply());
        if cancel.is_ok() {
            assert_eq!(read, Err("cancelled"));
        } else {
            assert_eq!((read, cancel), (one(), Err("not_running")));
        }
        assert_eq!(host.reply(), one(), "round {round}");
    }

    // A session that cannot roll back is replaced, so a later write works.
    let before = host.call(&pid).unwrap()[2][1..].to_owned();
    host.send(&[&["within", "55", "5000", "read"], &sleep("t4.5")[..]].concat());
    eventually("the read must start", || asleep(&mut observer));
    let end = format!("SELECT pg_terminate_backend({before})");
    observer.query_one(&end, &[]).unwrap();
    assert!(host.replies.recv_timeout(SOON).unwrap().is_err());
    assert_ne!(host.call(&pid).unwrap()[2][1..], before);

    // No deadline is too short for the request after it.
    let create = "CREATE TABLE IF NOT EXISTS ks_cancel_writes (id INTEGER)";
    observer.batch_execute(create).unwrap();
    for _ in 0..200 {
        host.send(&[&["within", "56", "1", "read"], ONE].concat());
        let _ = host.replies.recv_timeout(SOON).unwrap();
        let write = [
            "sql.execute",
            "INSERT INTO ks_cancel_writes VALUES (1)",
            "0",
        ];
        assert_eq!(host.call(&write), Ok(vec!["1".into()]));
    }

    // The process is killed, as the host does without an acknowledgement. The
    // server still ends the query, long before the sleep is over.
    let mut worker = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--ignored", "--exact", "cancel::a_worker_to_kill"])
        .env("KS_CANCEL_WORKER", "1")
        .stdout(std::process::Stdio::null())
        .spawn()
        .unwrap();
    let started = Instant::now();
    while !asleep(&mut observer) {
        assert!(started.elapsed() < SOON * 3);
    }
    worker.kill().unwrap();
    worker.wait().unwrap();
    assert_eq!(sleepers(&mut observer), 1);
    eventually("the server must stop the read", || {
        sleepers(&mut observer) == 0
    });

    // The host dies: nothing is left asleep.
    host.send(&[&["within", "60", "5000", "read"], &sleep("t4.5")[..]].concat());
    eventually("the read must start", || asleep(&mut observer));
    host.input = None;
    eventually("the read must stop", || sleepers(&mut observer) == 0);
    host.ended.recv_timeout(SOON).unwrap();
}

/// Not a test of its own: `cancel_on_postgres` starts this and kills it.
#[test]
#[ignore = "started by the PostgreSQL cancel tests"]
fn a_worker_to_kill() {
    if std::env::var_os("KS_CANCEL_WORKER").is_none() {
        return;
    }
    let mut host = Host::sql(&std::env::var("KSCRIPT_TEST_POSTGRES").unwrap());
    let _ = host.call(&[&["within", "1", "1500", "read"], &sleep("t30")[..]].concat());
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable PostgreSQL database"]
fn postgres_cancel_leaves_no_backend() {
    let url = std::env::var("KSCRIPT_TEST_POSTGRES").unwrap();
    let config = || Config {
        database: Some(url.clone()),
        ..Config::default()
    };
    cancel_on_postgres(config, &url);
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES, KSCRIPT_TEST_POSTGRES_TLS and KSCRIPT_TEST_POSTGRES_CA"]
fn postgres_cancel_over_tls() {
    let [observer, url, ca] = ["", "_TLS", "_CA"]
        .map(|name| std::env::var(format!("KSCRIPT_TEST_POSTGRES{name}")).unwrap());
    let config = || Config {
        database: Some(url.clone()),
        database_ca: Some(ca.clone()),
        ..Config::default()
    };
    cancel_on_postgres(config, &observer);
}

const PUT: &[&str] = &["sql.execute", "INSERT INTO ks_cancel VALUES (7)", "0"];
const COUNT: &[&str] = &["sql.query", "SELECT count(*) AS n FROM ks_cancel", "0"];
const BEGIN: &[&str] = &["held", "sql.begin", "5000"];

fn rows(host: &mut Host) -> String {
    host.call(COUNT).unwrap()[2].clone()
}

#[test]
fn a_transaction_ends_with_the_run_that_began_it() {
    let scratch = Scratch::new("held");
    let mut host = Host::new(Config {
        database: Some(scratch.file()),
        jobs: Some(scratch.0.join("jobs.db").to_str().unwrap().into()),
        crypto: true,
        ..Config::default()
    });
    host.call(TABLE).unwrap();
    // A host that never says `done` would leave it to the next request.
    assert_eq!(host.call(&BEGIN[1..]), Err("host_version"));
    assert_eq!(host.call(&["held", "sql.query"]), Err("operation"));
    assert_eq!(host.call(&["held"]), Err("operation"));
    assert_eq!(host.call(&["done"]), Ok(vec![]));

    host.call(BEGIN).unwrap();
    host.call(PUT).unwrap();
    // No rollback takes a job back. Random bytes need none.
    let job = ["queue.enqueue", "mail", "{}", "0", "3", ""];
    assert_eq!(host.call(&job), Err("transaction_open"));
    assert_ne!(host.call(&["crypto.token"]), Err("transaction_open"));
    assert_eq!(host.call(&["done"]), Ok(vec![]));
    assert_ne!(host.call(&job), Err("transaction_open"));
    assert_eq!(rows(&mut host), "i0");

    // Nobody asks for anything, and the locks still go at the deadline.
    host.call(&["held", "sql.begin", "300"]).unwrap();
    host.call(PUT).unwrap();
    let mut other = Host::sql(&scratch.file());
    let start = Instant::now();
    assert_eq!(other.call(PUT), Ok(vec!["1".into()]));
    assert!(start.elapsed() < SOON);
    assert_eq!(host.call(PUT), Err("transaction_expired"));
    host.call(&["done"]).unwrap();
    assert_eq!(rows(&mut host), "i1");

    // The host is gone.
    host.call(BEGIN).unwrap();
    host.call(PUT).unwrap();
    drop(host);
    assert_eq!(other.call(PUT), Ok(vec!["1".into()]));
    assert_eq!(rows(&mut other), "i2");
}

#[test]
fn an_open_transaction_refuses_every_request_to_an_origin() {
    let scratch = Scratch::new("outside");
    let (origin, sent, _closes) = origin();
    let mut host = Host::new(Config {
        database: Some(scratch.file()),
        origins: vec![origin.clone()],
        ..Config::default()
    });
    host.call(TABLE).unwrap();
    let (counted, fast) = (format!("{origin}/slow"), format!("{origin}/fast"));
    let text = |url| ["http.request", "GET", url, "300", "10", ""];
    let bytes = |url| ["http.requestBytes", "GET", url, "300", "10", ""];
    let file = |id, url| ["stream", id, "300", "http.download", url, "10"];

    let marked = [&["within", "1", "300", "read"], &bytes(&counted)[..]].concat();
    let asks = [
        text(&counted).to_vec(),
        bytes(&counted).to_vec(),
        marked,
        file("2", &counted).to_vec(),
    ];
    for ask in asks {
        host.call(BEGIN).unwrap();
        host.call(PUT).unwrap();
        assert_eq!(host.call(&ask), Err("transaction_open"), "{ask:?}");
        // The program did not get what it asked for, so nothing is kept.
        assert_eq!(host.call(&["sql.commit", "1"]), Err("transaction_open"));
        host.call(&["done"]).unwrap();
        assert_eq!(rows(&mut host), "i0");
    }
    assert_eq!(sent.load(Ordering::SeqCst), 0);
    // Nothing runs that a cancel could stop.
    assert_eq!(host.call(&["cancel", "2"]), Err("not_running"));

    // A file that was asked for before goes on.
    assert_eq!(host.call(&file("3", &fast)).unwrap()[0], "200");
    host.call(BEGIN).unwrap();
    host.call(PUT).unwrap();
    assert_eq!(host.call(&["next", "3"]), Ok(vec![]));
    host.call(&["sql.commit", "1"]).unwrap();
    host.call(&["done"]).unwrap();
    assert_eq!(rows(&mut host), "i1");
    assert_eq!(host.call(&bytes(&fast)).unwrap()[0], "200");
}
