//! Frames marked `read` (kscript-lang docs/security.md, "Reads in parallel
//! blocks"). `hostService` can send the mark too, so nothing here may rely on
//! the host having checked the operation.
use super::*;
use std::{io::Write, net::TcpListener, path::PathBuf, sync::mpsc, thread, time::Duration};

struct Scratch(PathBuf);

impl Scratch {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(format!("ks-reads-{name}-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    fn services(&self) -> Services {
        open(self.0.join("app.db").to_str().unwrap())
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn open(database: &str) -> Services {
    Services::open(Config {
        database: Some(database.into()),
        ..Config::default()
    })
    .unwrap()
}

fn call(services: &mut Services, fields: &[&str]) -> Reply {
    let fields: Vec<_> = fields.iter().map(|s| (*s).to_owned()).collect();
    services.call(&fields, None)
}

const TABLE: &[&str] = &[
    "sql.migrate",
    "1",
    "1",
    "CREATE TABLE ks_reads (id INTEGER)",
    "1",
    "DROP TABLE ks_reads",
];
const COUNT: &str = "SELECT count(*) AS n FROM ks_reads";
const INSERT: &str = "INSERT INTO ks_reads VALUES (1)";

/// Text that is not one SELECT, or that writes. Both databases refuse all of it.
const WRITES: &[&str] = &[
    INSERT,
    "DELETE FROM ks_reads",
    "DROP TABLE ks_reads",
    "BEGIN",
    "COMMIT",
    "INSERT INTO ks_reads VALUES (1) RETURNING id",
    "WITH x AS (SELECT 1) INSERT INTO ks_reads SELECT * FROM x",
    "WITH x AS (INSERT INTO ks_reads VALUES (1) RETURNING id) SELECT id FROM x",
    "SELECT id FROM (WITH x AS (INSERT INTO ks_reads VALUES (1) RETURNING id) SELECT id FROM x) y",
    "SELECT id FROM (INSERT INTO ks_reads VALUES (1) RETURNING id) x",
    "SELECT 1 AS n; INSERT INTO ks_reads VALUES (1)",
    "SELECT 1 AS n; COMMIT; INSERT INTO ks_reads VALUES (1)",
    "SELECT 1 AS n /*;*/; INSERT INTO ks_reads VALUES (1)",
    "SELECT 1 AS n --\n; INSERT INTO ks_reads VALUES (1)",
    "/**/ INSERT INTO ks_reads VALUES (1)",
    "SELECT id FROM ks_reads FOR UPDATE",
    "SELECT id INTO ks_copy FROM ks_reads",
];

fn refuse_writes(services: &mut Services) {
    for sql in WRITES {
        for frame in [
            &["read", "sql.query", sql, "0"][..],
            &["sql.query", sql, "0"],
        ] {
            assert!(call(services, frame).is_err(), "{frame:?}");
        }
    }
    assert_eq!(
        call(services, &["read", "sql.query", COUNT, "0"]).unwrap(),
        ["1", "n", "i0"]
    );
}

#[test]
fn a_mark_admits_only_listed_reads() {
    let scratch = Scratch::new("listed");
    let mut services = scratch.services();
    call(&mut services, TABLE).unwrap();
    let mut migrate = vec!["read"];
    migrate.extend(TABLE);
    for frame in [
        &["read"][..],
        &["read", ""],
        &["read", "read"],
        &["read", "read", "sql.query", COUNT, "0"],
        &["read", "SQL.QUERY", COUNT, "0"],
        &["read", "sql.query ", COUNT, "0"],
        &["read", "sql.execute", INSERT, "0"],
        &["read", "sql.executeReturning", INSERT, "0"],
        &["read", "sql.transaction", INSERT, "0"],
        &["read", "sql.verify"],
        &migrate,
        &["read", "http.request"],
        &["read", "http.request", "get"],
        &["read", "http.request", "POST", "GET"],
        &["read", "http.request", "PUT"],
        &["read", "http.request", "PATCH"],
        &["read", "http.request", "DELETE"],
        &["read", "http.request", "OPTIONS"],
        &["read", "http.jsonString", "{}", ""],
        &["read", "auth.user", "x"],
        &["read", "queue.claim"],
        &["read", "shared.get", "x"],
        &["read", "crypto.token"],
    ] {
        assert_eq!(call(&mut services, frame), Err("read_only"), "{frame:?}");
    }
    // The mark counts only as the first field.
    assert!(call(&mut services, &["sql.query", "read", COUNT, "0"]).is_err());
    assert_eq!(
        call(&mut services, &["sql.query", COUNT, "0"]).unwrap(),
        ["1", "n", "i0"]
    );
}

#[test]
fn of_a_further_database_only_a_query_is_a_read() {
    let marked = |frame: &[&str]| {
        let fields: Vec<String> = frame.iter().map(|field| (*field).to_owned()).collect();
        read(&fields).map(|_| ())
    };
    assert_eq!(
        marked(&["sql.on", "reports", "sql.query", "SELECT 1", "0"]),
        Ok(())
    );
    for frame in [
        &["sql.on", "reports", "sql.execute", "x", "0"][..],
        &["sql.on", "reports", "sql.executeReturning", "x", "0"],
        &["sql.on", "reports", "sql.transaction", "x", "0"],
        &["sql.on", "reports", "sql.migrate"],
        &["sql.on", "reports"],
        &["sql.on", "sql.query"],
        &["redis.on", "reports", "redis.get", "x"],
    ] {
        assert_eq!(marked(frame), Err("read_only"), "{frame:?}");
    }
}

#[test]
fn a_mark_grants_nothing() {
    let mut services = Services::open(Config::default()).unwrap();
    for frame in [
        &["read", "sql.query", "SELECT 1 AS n", "0"][..],
        &[
            "read",
            "http.request",
            "GET",
            "https://example.org",
            "1",
            "1",
            "",
        ],
    ] {
        assert_eq!(call(&mut services, frame), Err("denied"));
        assert_eq!(call(&mut services, &frame[1..]), Err("denied"));
    }
    let origins = Config {
        origins: vec!["https://example.org".into()],
        ..Config::default()
    };
    let other = [
        "read",
        "http.request",
        "GET",
        "https://other.test",
        "1",
        "1",
        "",
    ];
    let mut services = Services::open(origins).unwrap();
    assert_eq!(call(&mut services, &other), Err("denied"));
}

#[test]
fn sqlite_marked_queries_cannot_write() {
    let scratch = Scratch::new("sqlite");
    let mut services = scratch.services();
    call(&mut services, TABLE).unwrap();
    refuse_writes(&mut services);
    // The connection still writes when asked to.
    assert_eq!(
        call(&mut services, &["sql.execute", INSERT, "0"]).unwrap(),
        ["1"]
    );
    let bound = "SELECT id FROM ks_reads WHERE id = $1";
    assert_eq!(
        call(&mut services, &["read", "sql.query", bound, "1", "i1"]).unwrap(),
        ["1", "id", "i1"]
    );
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_marked_queries_cannot_write() {
    let url = std::env::var("KSCRIPT_TEST_POSTGRES").unwrap();
    let mut services = open(&url);
    let mut plan = TABLE.to_vec();
    plan.extend([
        "2",
        "1",
        "CREATE FUNCTION ks_reads_write() RETURNS int LANGUAGE sql \
         AS 'INSERT INTO ks_reads VALUES (1) RETURNING id'",
        "1",
        "DROP FUNCTION ks_reads_write",
        "3",
        "1",
        "CREATE SEQUENCE ks_reads_seq",
        "1",
        "DROP SEQUENCE ks_reads_seq",
    ]);
    assert_eq!(call(&mut services, &plan).unwrap_err(), "invalid_sql");
    services.database.as_mut().unwrap().by_operator();
    call(&mut services, &plan).unwrap();
    drop(services);
    let mut services = open(&url);
    let query =
        |services: &mut Services, sql: &str| call(services, &["read", "sql.query", sql, "0"]);

    // The database itself says the transaction is read-only.
    let state = "SELECT current_setting('transaction_read_only') AS v";
    assert_eq!(query(&mut services, state).unwrap(), ["1", "v", "ton"]);
    for sql in [
        "SELECT ks_reads_write() AS n",
        "SELECT n FROM ks_reads_write() AS n",
        "SELECT (WITH x AS (SELECT ks_reads_write() AS n) SELECT n FROM x) AS n",
        "SELECT nextval('ks_reads_seq') AS n",
        "SELECT set_config('transaction_read_only', 'off', true) AS v",
        "SELECT set_config('transaction_read_only', 'off', true) AS v, ks_reads_write() AS n",
        "SELECT id FROM ks_reads FOR SHARE",
        "SELECT id FROM ks_reads FOR NO KEY UPDATE",
    ] {
        assert!(query(&mut services, sql).is_err(), "{sql}");
    }
    refuse_writes(&mut services);
    // The same function writes outside a read, so the database refused it above.
    let mut external = postgres::Client::connect(&url, postgres::NoTls).unwrap();
    external.query_one("SELECT ks_reads_write()", &[]).unwrap();
    assert_eq!(query(&mut services, COUNT).unwrap(), ["1", "n", "i1"]);

    // The transaction is over: a setting is gone and a later write works.
    let setting = "SELECT set_config('app.reads', 'kept', false) AS v";
    assert_eq!(query(&mut services, setting).unwrap(), ["1", "v", "tkept"]);
    let after = "SELECT coalesce(current_setting('app.reads', true), '') AS v";
    assert_eq!(query(&mut services, after).unwrap(), ["1", "v", "t"]);
    assert_eq!(
        call(&mut services, &["sql.execute", INSERT, "0"]).unwrap(),
        ["1"]
    );
}

#[test]
fn a_marked_request_reaches_the_origin_only_as_get_or_head() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let origin = format!("http://{}", listener.local_addr().unwrap());
    let (seen, methods) = mpsc::channel();
    thread::spawn(move || {
        for stream in listener.incoming() {
            let mut stream = stream.unwrap();
            let mut request = Vec::new();
            let mut byte = [0];
            while !request.ends_with(b"\r\n\r\n") && stream.read(&mut byte).unwrap() == 1 {
                request.push(byte[0]);
            }
            let method = request.split(|b| *b == b' ').next().unwrap();
            seen.send(String::from_utf8(method.to_vec()).unwrap())
                .unwrap();
            let reply = b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
            stream.write_all(reply).unwrap();
        }
    });
    let mut services = Services::open(Config {
        origins: vec![origin.clone()],
        ..Config::default()
    })
    .unwrap();
    for method in ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"] {
        let frame = ["read", "http.request", method, &origin, "3000", "10", ""];
        assert_eq!(call(&mut services, &frame), Err("read_only"));
    }
    for method in ["GET", "HEAD"] {
        let frame = ["read", "http.request", method, &origin, "3000", "10", ""];
        assert_eq!(call(&mut services, &frame).unwrap()[0], "200");
        // Nothing queued before it, so no refused method was sent.
        let sent = methods.recv_timeout(Duration::from_secs(3)).unwrap();
        assert_eq!(sent, method);
        for name in [
            "X-HTTP-Method-Override",
            "x-http-method",
            "X-Method-Override",
        ] {
            let mut other = frame.to_vec();
            other.extend(["X-Trace", "a", name, "DELETE"]);
            assert_eq!(call(&mut services, &other), Err("read_only"), "{name}");
        }
        let body = ["read", "http.request", method, &origin, "3000", "10", "x"];
        assert_eq!(call(&mut services, &body), Err("input"));
    }
}
