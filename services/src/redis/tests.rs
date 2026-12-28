//! The connection, its settings and `redis.*`, against a server that the test
//! itself plays or the disposable one of lab.rs. The rows of the two stores
//! are shown as the tables of their SQLite files, so one set of tests reads,
//! changes and compares all stores in the same way.
use super::*;
use crate::Services;
use rusqlite::{Connection, params};
use std::{collections::HashMap, net::TcpListener};

/// A store in Redis as the tables of the file that another host would have.
pub(crate) struct Mirror {
    redis: Redis,
    base: String,
    kind: &'static str,
}

fn words(value: Value) -> Vec<String> {
    match value {
        Value::Text(text) => vec![String::from_utf8(text).unwrap()],
        Value::Number(number) => vec![number.to_string()],
        Value::Nothing => vec![],
        Value::List(items) => items.into_iter().flat_map(words).collect(),
        Value::Fault(text) => panic!("{text}"),
    }
}

impl Mirror {
    pub(crate) fn new(url: &str, ca: Option<&str>, kind: &'static str, name: &str) -> Self {
        let place = Place {
            url,
            ca,
            private: false,
        };
        Self {
            redis: Redis::new(place).unwrap(),
            base: format!("{{kscript_{kind}_{name}}}:"),
            kind,
        }
    }

    pub(crate) fn ask(&mut self, command: &str, key: &str, rest: &[String]) -> Vec<String> {
        self.redis.begin();
        let key = format!("{}{key}", self.base);
        let mut parts = vec![command.as_bytes(), key.as_bytes()];
        parts.extend(rest.iter().map(|part| part.as_bytes()));
        words(self.redis.ask(&parts).unwrap())
    }

    fn map(&mut self, key: &str) -> HashMap<String, String> {
        let pairs = self.ask("HGETALL", key, &[]);
        pairs
            .chunks(2)
            .map(|pair| (pair[0].clone(), pair[1].clone()))
            .collect()
    }

    fn set(&mut self, key: &str) -> HashMap<String, f64> {
        let all = ["0", "-1", "WITHSCORES"].map(String::from);
        let pairs = self.ask("ZRANGE", key, &all);
        pairs
            .chunks(2)
            .map(|pair| (pair[0].clone(), pair[1].parse().unwrap()))
            .collect()
    }

    fn put(&mut self, command: &str, key: &str, pairs: &[[String; 2]]) {
        for some in pairs.chunks(5000) {
            self.ask(command, key, &some.concat());
        }
    }

    pub(crate) fn drop_all(&mut self) {
        let keys = self.ask("KEYS", "*", &[]);
        let base = self.base.clone();
        for key in keys {
            self.ask("DEL", key.strip_prefix(&base).unwrap(), &[]);
        }
    }

    pub(crate) fn number(&mut self, sql: &str) -> i64 {
        let db = self.load();
        db.query_row(sql, [], |row| row.get(0)).unwrap()
    }

    pub(crate) fn sql(&mut self, text: &str) {
        let db = self.load();
        db.execute_batch(text).unwrap();
        self.drop_all();
        self.save(&db);
    }

    fn load(&mut self) -> Connection {
        let db = Connection::open_in_memory().unwrap();
        if self.kind == "shared" {
            self.load_shared(&db);
        } else {
            self.load_jobs(&db);
        }
        db
    }

    fn load_jobs(&mut self, db: &Connection) {
        db.execute_batch(
            "CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, dedup_key TEXT,
                 payload TEXT, available_at REAL, attempts INTEGER NOT NULL DEFAULT 0,
                 max_attempts INTEGER, lease_hash TEXT);",
        )
        .unwrap();
        let (jobs, mut payloads) = (self.map("jobs"), self.map("payloads"));
        let mut queues: HashMap<String, Vec<String>> = HashMap::new();
        for (id, row) in &jobs {
            let mut parts = row.splitn(5, ' ');
            let mut next = || parts.next().unwrap().to_owned();
            let (name, attempts, most, lease, key) = (next(), next(), next(), next(), next());
            let (attempts, most): (i64, i64) = (attempts.parse().unwrap(), most.parse().unwrap());
            let (index, other) = if attempts < most {
                ("open", "spent")
            } else {
                ("spent", "open")
            };
            let member = std::slice::from_ref(id);
            let score = |mirror: &mut Self, set: &str| {
                mirror.ask("ZSCORE", &format!("{set}:{name}"), member).pop()
            };
            // Every job is in exactly one of the two orders, and in its pages.
            let due = score(self, index).expect("a place");
            assert_eq!(score(self, &format!("{index}Ids")).as_ref(), Some(id));
            let held = score(self, &format!("{index}Held"));
            assert_eq!(held.as_ref(), (lease != "-").then_some(&due));
            for set in [
                other.to_owned(),
                format!("{other}Ids"),
                format!("{other}Held"),
            ] {
                assert_eq!(score(self, &set), None);
            }
            if !key.is_empty() {
                let known = self.ask("HGET", &format!("keys:{name}"), std::slice::from_ref(&key));
                assert_eq!(known, [id.as_str()]);
            }
            let due: f64 = due.parse().unwrap();
            db.execute(
                "INSERT INTO jobs VALUES (?1,?2,?3,?4,?5,?6,?7,?8)",
                params![
                    id.parse::<i64>().unwrap(),
                    name,
                    (!key.is_empty()).then_some(key),
                    payloads.remove(id).expect("a payload"),
                    due / 1e6,
                    attempts,
                    most,
                    (lease != "-").then_some(lease),
                ],
            )
            .unwrap();
            queues.entry(name).or_default().push(id.clone());
        }
        assert!(payloads.is_empty(), "a payload without a job");
        for (name, ids) in &queues {
            let count = |mirror: &mut Self, set: &str| {
                mirror.ask("ZCARD", &format!("{set}:{name}"), &[])[0]
                    .parse::<usize>()
                    .unwrap()
            };
            let known = count(self, "openIds") + count(self, "spentIds");
            assert_eq!(known, ids.len());
        }
    }

    fn load_shared(&mut self, db: &Connection) {
        db.execute_batch(
            "CREATE TABLE entries (key TEXT, value BLOB, bytes INTEGER, expires_at INTEGER);
             CREATE TABLE locks (key TEXT, token TEXT, expires_at INTEGER);
             CREATE TABLE limits (key TEXT, per INTEGER, used INTEGER, expires_at INTEGER);
             CREATE TABLE totals (entries INTEGER, bytes INTEGER, locks INTEGER, limits INTEGER);
             BEGIN;",
        )
        .unwrap();
        let tables = [
            ("values", "ends"),
            ("locks", "lockEnds"),
            ("limits", "limitEnds"),
        ];
        let mut counts = vec![];
        let names = self.map("names");
        assert_eq!(self.set("named").len(), names.len());
        for (rows, ends) in tables {
            let (rows, ends) = (self.map(rows), self.set(ends));
            counts.push(ends.len() as i64);
            for (key, value) in rows {
                let until = (ends[&key] / 1000.0) as i64;
                match counts.len() {
                    1 => db.execute(
                        "INSERT INTO entries VALUES (?1,?2,?3,?4)",
                        params![
                            key,
                            value.as_bytes(),
                            (value.len() + names.get(&key).map_or(0, |m| m.len() - key.len() - 2))
                                as i64,
                            until
                        ],
                    ),
                    2 => db.execute(
                        "INSERT INTO locks VALUES (?1,?2,?3)",
                        params![key, value, until],
                    ),
                    _ => {
                        let (key, per) = key.split_once(':').unwrap();
                        db.execute(
                            "INSERT INTO limits VALUES (?1,?2,?3,?4)",
                            params![key, per, value, until],
                        )
                    }
                }
                .unwrap();
            }
        }
        assert_eq!(self.set("limitNames").len() as i64, counts[2]);
        let bytes: i64 = self
            .map("meta")
            .get("bytes")
            .map_or(0, |n| n.parse().unwrap());
        db.execute(
            "INSERT INTO totals VALUES (?1,?2,?3,?4)",
            params![counts[0], bytes, counts[1], counts[2]],
        )
        .unwrap();
        db.execute_batch("COMMIT").unwrap();
    }

    /// What the tests add: jobs that nobody holds, and values.
    fn save(&mut self, db: &Connection) {
        let rows = |sql: &str| -> Vec<[String; 3]> {
            db.prepare(sql)
                .unwrap()
                .query_map([], |row| Ok([row.get(0)?, row.get(1)?, row.get(2)?]))
                .unwrap()
                .collect::<rusqlite::Result<_>>()
                .unwrap()
        };
        if self.kind == "shared" {
            let found =
                rows("SELECT key, CAST(value AS TEXT), CAST(expires_at*1000 AS TEXT) FROM entries");
            let bytes: usize = found.iter().map(|[_, value, _]| value.len()).sum();
            let pair = |[key, value, _]: &[String; 3]| [key.clone(), value.clone()];
            let values: Vec<_> = found.iter().map(pair).collect();
            let ends: Vec<_> = found.into_iter().map(|[key, _, end]| [end, key]).collect();
            self.put("HSET", "values", &values);
            self.put("ZADD", "ends", &ends);
            let meta = [
                ["format".into(), "1".into()],
                ["bytes".into(), bytes.to_string()],
            ];
            return self.put("HSET", "meta", &meta);
        }
        let found = rows(
            "SELECT CAST(id AS TEXT), name || ' 0 ' || max_attempts || ' - ' || coalesce(dedup_key,''), payload
             FROM jobs WHERE attempts=0 AND lease_hash IS NULL",
        );
        let pairs = |at: usize| {
            found
                .iter()
                .map(move |row| [row[0].clone(), row[at].clone()])
        };
        self.put("HSET", "jobs", &pairs(1).collect::<Vec<_>>());
        self.put("HSET", "payloads", &pairs(2).collect::<Vec<_>>());
        let due: Vec<_> = pairs(0).map(|[id, _]| ["1".into(), id]).collect();
        let ids: Vec<_> = pairs(0).collect();
        self.put("ZADD", "open:work", &due);
        self.put("ZADD", "openIds:work", &ids);
    }
}

fn place(url: &str) -> Place<'_> {
    Place {
        url,
        ca: None,
        private: false,
    }
}

#[test]
fn an_address_says_where_and_who() {
    let target = |url: &str, private: bool| {
        Target::new(Place {
            private,
            ..place(url)
        })
        .map(|t| {
            let host = match t.host {
                Host::Address(address) => address.to_string(),
                Host::Name(name) => name,
            };
            let login = (t.user.unwrap_or_default(), t.password.unwrap_or_default());
            (host, t.port, login.0, login.1, t.database, t.tls.is_some())
        })
    };
    let found = |host: &str, port, user: &str, password: &str, database, tls| {
        Ok((
            host.into(),
            port,
            user.into(),
            password.into(),
            database,
            tls,
        ))
    };
    let local = "127.0.0.1";
    for (url, expected) in [
        ("redis://127.0.0.1", found(local, 6379, "", "", 0, false)),
        (
            "redis://localhost:7/",
            found("localhost", 7, "", "", 0, false),
        ),
        ("redis://[::1]:7/15", found("::1", 7, "", "", 15, false)),
        (
            "redis://:s%40%2F%25@127.0.0.1/2",
            found(local, 6379, "", "s@/%", 2, false),
        ),
        (
            "redis://shop:pa@ss@127.0.0.1",
            found(local, 6379, "shop", "pa@ss", 0, false),
        ),
        (
            "rediss://shop:x@cache.example.com:1",
            found("cache.example.com", 1, "shop", "x", 0, true),
        ),
        // As the makers of Valkey write them.
        ("valkey://127.0.0.1", found(local, 6379, "", "", 0, false)),
        (
            "valkeys://:x@cache.example.com",
            found("cache.example.com", 6379, "", "x", 0, true),
        ),
        (
            "rediss://203.0.113.4",
            found("203.0.113.4", 6379, "", "", 0, true),
        ),
    ] {
        assert_eq!(target(url, false), expected, "{url}");
    }
    for url in [
        "redis://",
        "http://127.0.0.1",
        "REDIS://127.0.0.1",
        "redis://127.0.0.1/a",
        "redis://127.0.0.1/01",
        "redis://127.0.0.1/1/2",
        "redis://127.0.0.1/-1",
        "redis://127.0.0.1:0",
        "redis://127.0.0.1:99999",
        "redis://127.0.0.1?db=1",
        "redis://127.0.0.1#1",
        "redis://a b@127.0.0.1",
        "redis://shop@127.0.0.1",
        "redis://shop:@127.0.0.1",
        "redis://:@127.0.0.1",
        "redis://:x%zz@127.0.0.1",
        "redis://:x%f@127.0.0.1",
        "redis://:pa/ss@127.0.0.1",
        "redis://:pa\n@127.0.0.1",
        "rediss://bad%20host",
        // A password must not cross a network in the open.
        "redis://cache.example.com",
        "redis://redis",
        "valkey://redis",
        "redis://10.0.0.1",
        "redis://203.0.113.4",
        "redis://169.254.1.1",
        "redis://[2001:db8::1]",
        "redis://[::ffff:203.0.113.4]",
        "redis://0.0.0.0",
    ] {
        assert_eq!(target(url, false), Err(BAD), "{url}");
    }
    for url in [
        "redis://redis:6379",
        "redis://10.0.0.1",
        "redis://[fd00::1]",
    ] {
        assert!(target(url, true).is_ok(), "{url}");
    }
    for url in [
        "redis://203.0.113.4",
        "redis://[2001:db8::1]",
        "redis://169.254.1.1",
    ] {
        assert_eq!(target(url, true), Err(BAD), "{url}");
    }
    let with_ca = Place {
        ca: Some("/ca.pem"),
        ..place("redis://127.0.0.1")
    };
    assert_eq!(Target::new(with_ca).err(), Some(BAD));
}

#[test]
fn the_configuration_names_a_place_or_an_object() {
    let open = |text: &str| {
        let config = serde_json::from_str(text).map_err(|_| BAD)?;
        Services::open(config).map(drop)
    };
    for text in [
        r#"{"redis":"redis://127.0.0.1"}"#,
        r#"{"redis":{"url":"rediss://cache.example.com","name":"shop"}}"#,
        r#"{"privateNetwork":true,"redis":"redis://redis"}"#,
        r#"{"privateNetwork":true,"jobs":"redis://redis","jobsName":"shop"}"#,
        r#"{"privateNetwork":true,"shared":{"url":"redis://redis","name":"shop"}}"#,
        r#"{"jobs":"redis://127.0.0.1","shared":{"url":"redis://127.0.0.1"},"redis":"redis://127.0.0.1"}"#,
    ] {
        assert_eq!(open(text), Ok(()), "{text}");
    }
    for text in [
        r#"{"redis":""}"#,
        r#"{"redis":null}"#,
        r#"{"redis":["redis://127.0.0.1",null,null]}"#,
        r#"{"redis":{"url":"redis://127.0.0.1","password":"x"}}"#,
        r#"{"redis":{"url":"redis://127.0.0.1","name":"a_b"}}"#,
        r#"{"redis":{"url":"redis://127.0.0.1","ca":"/ca.pem"}}"#,
        r#"{"redis":{"url":"rediss://127.0.0.1","ca":"ca.pem"}}"#,
        r#"{"redis":"postgresql://u:p@127.0.0.1/app"}"#,
        r#"{"redis":"redis://redis"}"#,
        r#"{"jobs":"redis://redis"}"#,
        r#"{"jobs":"redis://127.0.0.1","jobsName":"a_b"}"#,
        r#"{"jobs":"redis://127.0.0.1","jobsCa":"/ca.pem"}"#,
        r#"{"shared":{"url":"redis://redis"}}"#,
        r#"{"shared":{"path":"redis://127.0.0.1"}}"#,
        r#"{"privateNetwork":"yes","redis":"redis://redis"}"#,
    ] {
        assert_eq!(open(text), Err(BAD), "{text}");
    }
}

/// A name with one address of the open network is refused, and the address
/// that was looked at is the one that is used.
#[test]
fn a_name_must_lead_to_near_addresses_only() {
    let connect = |url: &str, private: bool, found: &[&str]| {
        let mut redis = Redis::new(Place {
            private,
            ..place(url)
        })
        .unwrap();
        let (done, ready) = mpsc::sync_channel(1);
        done.send(found.iter().map(|ip| ip.parse().unwrap()).collect())
            .unwrap();
        redis.lookup = Some(ready);
        redis.begin();
        redis.ask(&[b"PING"])
    };
    let (port, _) = play(|_, _| "+PONG\r\n".into());
    let local = format!("redis://localhost:{port}");
    let private = format!("redis://redis:{port}");
    assert_eq!(connect(&local, false, &["203.0.113.4"]), Err(BAD));
    assert_eq!(connect(&local, false, &["10.0.0.1"]), Err(BAD));
    assert_eq!(
        connect(&private, true, &["127.0.0.1", "203.0.113.4"]),
        Err(BAD)
    );
    assert_eq!(connect(&private, true, &["169.254.169.254"]), Err(BAD));
    assert_eq!(connect(&private, true, &[]), Err(UNAVAILABLE));
    let pong = Ok(Value::Text(b"PONG".to_vec()));
    assert_eq!(connect(&private, true, &["127.0.0.1"]), pong);
}

/// A server of the test. `answer` gets the number of the connection and the
/// parts of a command. An empty answer closes the connection.
fn play(
    answer: impl Fn(usize, &[String]) -> String + Send + Sync + 'static,
) -> (u16, Arc<std::sync::Mutex<Vec<String>>>) {
    let server = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = server.local_addr().unwrap().port();
    let seen = Arc::new(std::sync::Mutex::new(vec![]));
    let (log, answer) = (Arc::clone(&seen), Arc::new(answer));
    thread::spawn(move || {
        for (index, socket) in server.incoming().enumerate() {
            let socket = socket.unwrap();
            let (log, answer) = (Arc::clone(&log), Arc::clone(&answer));
            thread::spawn(move || {
                let mut link = Link {
                    stream: Stream::Plain(Timed {
                        socket,
                        until: Instant::now() + Duration::from_secs(30),
                    }),
                    buffer: vec![],
                    at: 0,
                };
                while let Ok(command) = link.receive(0, &mut MAX_REPLY.clone()) {
                    let command = words(command);
                    log.lock().unwrap().push(command.join(" "));
                    let reply = answer(index, &command);
                    if reply.is_empty() || link.stream.send(reply.as_bytes()).is_err() {
                        return;
                    }
                }
            });
        }
    });
    (port, seen)
}

fn redis(port: u16) -> Redis {
    Redis::new(place(&format!("redis://127.0.0.1:{port}"))).unwrap()
}

fn ask(redis: &mut Redis, command: &str) -> Result<Value> {
    redis.begin();
    let parts: Vec<&[u8]> = command.split(' ').map(str::as_bytes).collect();
    redis.ask(&parts)
}

#[test]
fn a_reply_is_read_by_its_lengths() {
    let nested = "*4\r\n$4\r\n+O\r\n\r\n:-7\r\n$-1\r\n*1\r\n$0\r\n\r\n";
    let (port, _) = play(move |_, _| nested.into());
    let text = |text: &str| Value::Text(text.into());
    let expected = vec![
        text("+O\r\n"),
        Value::Number(-7),
        Value::Nothing,
        Value::List(vec![text("")]),
    ];
    let mut client = redis(port);
    assert_eq!(ask(&mut client, "X"), Ok(Value::List(expected)));
    for (reply, code) in [
        ("$5\r\nab\r\n", UNAVAILABLE),
        ("$2\r\nabc\r\n", UNAVAILABLE),
        ("$-2\r\n", UNAVAILABLE),
        ("$9999999\r\n", "limit"),
        ("*9999999\r\n", "limit"),
        ("*1\r\n*1\r\n*1\r\n*1\r\n*1\r\n:1\r\n", UNAVAILABLE),
        ("HTTP/1.1 400 Bad Request\r\n\r\n", UNAVAILABLE),
        // The alert of a server that expects TLS.
        ("\u{15}\u{3}\u{3}\0\u{2}\u{2}F", "tls"),
        // The rest would be the answer to the next command.
        ("+a\r\n+b\r\n", UNAVAILABLE),
        ("\r\n", UNAVAILABLE),
    ] {
        let (port, _) = play(move |_, _| reply.into());
        let mut client = redis(port);
        // A server that sends less than it said is given up.
        client.until = Instant::now() + Duration::from_millis(300);
        assert_eq!(client.ask(&[b"X"]), Err(code), "{reply:?}");
        assert!(client.link.is_none());
    }
}

/// Lines count towards the size of a reply as much as texts with a length do.
#[test]
fn a_reply_of_many_lines_has_a_limit_too() {
    let line = format!("+{}\r\n", "a".repeat(MAX_LINE - 10));
    let reply = format!("*100\r\n{}", line.repeat(100));
    assert!(reply.len() > 5 * MAX_REPLY);
    let (port, _) = play(move |_, _| reply.clone());
    assert_eq!(ask(&mut redis(port), "X").map(drop), Err("limit"));
}

/// What the server says can hold a value, a user or an address.
#[test]
fn an_error_of_the_server_becomes_a_code() {
    for (line, code) in [
        ("WRONGPASS invalid username-password pair", "login"),
        ("NOAUTH Authentication required.", "login"),
        ("DENIED Redis is running in protected mode", "login"),
        (
            "NOPERM User shop has no permissions to run 'get'",
            "permission",
        ),
        ("MOVED 3999 10.0.0.1:6381", "cluster"),
        ("ASK 3999 10.0.0.1:6381", "cluster"),
        (
            "CROSSSLOT Keys in request don't hash to the same slot",
            "cluster",
        ),
        ("CLUSTERDOWN Hash slot not served", "cluster"),
        ("WRONGTYPE Operation against a key", "wrong_type"),
        (
            "ERR Error running script (call to f_1): @user_script:1: WRONGTYPE Operation",
            "wrong_type",
        ),
        ("ERR value is not an integer or out of range", "wrong_type"),
        ("ERR increment or decrement would overflow", "limit"),
        (
            "OOM command not allowed when used memory > 'maxmemory'.",
            "full",
        ),
        (
            "READONLY You can't write against a read only replica.",
            UNAVAILABLE,
        ),
        (
            "LOADING Redis is loading the dataset in memory",
            UNAVAILABLE,
        ),
        ("ERR max number of clients reached", UNAVAILABLE),
        // Inside a script, first as Redis 6.2 says it.
        (
            "ERR Error running script (call to f_1): @user_script:9: @user_script: 9: -READONLY You can't write against a read only replica.",
            UNAVAILABLE,
        ),
        (
            "ERR Error running script (call to f_1): @user_script:9: @user_script: 9: -OOM command not allowed when used memory > 'maxmemory'.",
            "full",
        ),
        (
            "ERR Error running script (call to f_1): @user_script:9: @user_script: 9: The user executing the script can't run this command or subcommand",
            "permission",
        ),
        (
            "ERR ACL failure in script: User shop has no permissions to run the 'time' command script: f_1, on @user_script:9.",
            "permission",
        ),
        ("ERR something new", "refused"),
    ] {
        let (port, _) = play(move |_, _| format!("-{line}\r\n"));
        let mut client = redis(port);
        assert_eq!(ask(&mut client, "GET secret"), Err(code), "{line}");
        // After a failover the name can lead to another server.
        assert_eq!(client.link.is_none(), code == UNAVAILABLE, "{line}");
    }
}

#[test]
fn a_login_and_a_database_come_first() {
    let (port, seen) = play(|_, command| match command[0].as_str() {
        "AUTH" if command.last().unwrap() == "right" => "+OK\r\n".into(),
        "AUTH" => "-WRONGPASS no\r\n".into(),
        "SELECT" if command[1] == "3" => "+OK\r\n".into(),
        "SELECT" if command[1] == "4" => "-ERR SELECT is not allowed in cluster mode\r\n".into(),
        "SELECT" => "-ERR DB index is out of range\r\n".into(),
        _ => "+PONG\r\n".into(),
    });
    let open = |login: &str, database: &str| {
        let url = format!("redis://{login}@127.0.0.1:{port}/{database}");
        ask(&mut Redis::new(place(&url)).unwrap(), "PING")
    };
    assert!(open("shop:right", "3").is_ok());
    assert!(open(":right", "").is_ok());
    assert_eq!(
        *seen.lock().unwrap(),
        ["AUTH shop right", "SELECT 3", "PING", "AUTH right", "PING"]
    );
    assert_eq!(open("shop:wrong", ""), Err("login"));
    assert_eq!(open(":right", "4"), Err("cluster"));
    assert_eq!(open(":right", "99"), Err("database"));
}

/// The server can have counted before it went away.
#[test]
fn a_command_with_an_unknown_outcome_is_not_sent_again() {
    let (port, seen) = play(|index, command| match command[0].as_str() {
        "INCRBY" if index == 0 => String::new(),
        "INCRBY" => ":2\r\n".into(),
        _ => "+PONG\r\n".into(),
    });
    let mut client = redis(port);
    assert!(ask(&mut client, "PING").is_ok());
    assert_eq!(ask(&mut client, "INCRBY n 1"), Err(UNAVAILABLE));
    let sent = |seen: &[String]| seen.iter().filter(|c| c.starts_with("INCRBY")).count();
    assert_eq!(sent(&seen.lock().unwrap()), 1);
    assert_eq!(ask(&mut client, "INCRBY n 1"), Ok(Value::Number(2)));
}

/// A quiet connection is asked first, so that a server which went away is
/// noticed before anything depends on it.
#[test]
fn a_quiet_connection_is_tried_before_it_is_used() {
    let (port, seen) = play(|index, command| match command[0].as_str() {
        "PING" if index == 0 => String::new(),
        _ => format!(":{index}\r\n"),
    });
    let mut client = redis(port);
    assert_eq!(ask(&mut client, "INCRBY n 1"), Ok(Value::Number(0)));
    client.heard = Instant::now() - RECENT;
    assert_eq!(ask(&mut client, "INCRBY n 1"), Ok(Value::Number(1)));
    assert_eq!(*seen.lock().unwrap(), ["INCRBY n 1", "PING", "INCRBY n 1"]);
}

#[test]
fn nothing_takes_longer_than_the_host_waits() {
    let silent = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = silent.local_addr().unwrap().port();
    for scheme in ["redis", "rediss"] {
        let url = format!("{scheme}://127.0.0.1:{port}");
        let mut client = Redis::new(place(&url)).unwrap();
        let started = Instant::now();
        assert_eq!(ask(&mut client, "PING"), Err(UNAVAILABLE));
        assert!(started.elapsed() < Duration::from_millis(4_600));
    }
    // One byte at a time does not earn more.
    let (port, _) = play(|_, _| "$1000\r\nabc".into());
    let mut client = redis(port);
    let started = Instant::now();
    assert_eq!(ask(&mut client, "PING"), Err(UNAVAILABLE));
    assert!(started.elapsed() < Duration::from_millis(4_600));
}

/// The wait for a lock and the last try for it are one operation of the host.
#[test]
fn a_wait_for_a_lock_leaves_no_time_for_a_silent_server() {
    let begun = Instant::now();
    let (port, _) = play(move |_, command| {
        let info = "redis_version:7.0.0\r\nmaxmemory_policy:noeviction\r\n";
        match command[0].as_str() {
            "INFO" => format!("${}\r\n{info}\r\n", info.len()),
            "HGET" => "$1\r\n1\r\n".into(),
            _ => {
                if begun.elapsed() > Duration::from_millis(1_500) {
                    thread::sleep(Duration::from_secs(9));
                }
                "*2\r\n$0\r\n\r\n$-1\r\n".into()
            }
        }
    });
    let config = format!(r#"{{"shared":{{"url":"redis://127.0.0.1:{port}"}}}}"#);
    let mut services = Services::open(serde_json::from_str(&config).unwrap()).unwrap();
    let fields = ["shared.lock", "k", "1000", "2000"].map(String::from);
    let started = Instant::now();
    assert_eq!(services.call(&fields, None).err(), Some(UNAVAILABLE));
    assert!(started.elapsed() < Duration::from_millis(4_600));
}

/// A queue or a shared state in a server that can lose its keys, or that
/// somebody else changed, is refused at its first use.
#[test]
fn a_store_checks_the_server_first() {
    let case = |server: &'static str, memory: &'static str, format: &'static str| {
        let (port, seen) = play(move |_, command| {
            let bulk = |text: &str| {
                if text.starts_with('-') {
                    format!("{text}\r\n")
                } else {
                    format!("${}\r\n{text}\r\n", text.len())
                }
            };
            match (command[0].as_str(), command.get(1).map(String::as_str)) {
                ("INFO", Some("server")) => bulk(server),
                ("INFO", _) => bulk(memory),
                ("HSETNX", _) => ":0\r\n".into(),
                ("HGET", _) => bulk(format),
                _ => "*2\r\n$0\r\n\r\n:1\r\n".into(),
            }
        });
        let config = format!(r#"{{"jobs":"redis://127.0.0.1:{port}"}}"#);
        let mut services = Services::open(serde_json::from_str(&config).unwrap()).unwrap();
        let reply = services.call(&["queue.now".into()], None);
        let ran = seen.lock().unwrap().iter().any(|c| c.starts_with("EVAL"));
        assert_eq!(ran, reply.is_ok());
        reply.err()
    };
    let (new, keeps) = (
        "# Server\r\nredis_version:7.4.1\r\n",
        "maxmemory_policy:noeviction\r\n",
    );
    assert_eq!(case(new, keeps, "1"), None);
    assert_eq!(case(new, "maxmemory_policy:volatile-lru\r\n", "1"), None);
    // Valkey says that it is an old Redis, for programs that look.
    let valkey = "redis_version:5.0.0\r\nvalkey_version:8.1.0\r\n";
    assert_eq!(case(valkey, keeps, "1"), None);
    for (server, memory, format, code) in [
        ("redis_version:6.0.16\r\n", keeps, "1", "store_version"),
        (
            new,
            "maxmemory_policy:allkeys-lru\r\n",
            "1",
            "store_eviction",
        ),
        (new, "used_memory:1\r\n", "1", "store_info"),
        (
            "-NOPERM this user has no permissions",
            keeps,
            "1",
            "store_info",
        ),
        (new, keeps, "2", "store_format"),
        (new, keeps, "-WRONGTYPE Operation", "storage"),
        ("-NOAUTH Authentication required", keeps, "1", "login"),
    ] {
        assert_eq!(case(server, memory, format), Some(code));
    }
}

/// The disposable server of lab.rs, for `redis.*`.
fn real(name: &str) -> Option<(Keys, String)> {
    let url = std::env::var("KSCRIPT_TEST_REDIS_ADMIN").ok()?;
    let name = format!("{name}-{}", &crate::identity::token().unwrap()[..12]);
    let settings = serde_json::json!({"url": url, "ca": crate::lab::redis_ca(), "name": name});
    let settings: Settings = serde_json::from_value(settings).unwrap();
    Some((Keys::open(&settings, false).unwrap(), url))
}

fn run(keys: &mut Keys, fields: &[&str]) -> Result<Vec<String>> {
    let fields: Vec<String> = fields.iter().map(|f| f.to_string()).collect();
    keys.call(&fields)
}

#[test]
fn values_counters_and_lists_keep_what_they_are_given() {
    let Some((mut keys, _)) = real("keys") else {
        return;
    };
    let mut ask = |fields: &[&str]| run(&mut keys, fields);
    assert_eq!(ask(&["redis.ping"]).unwrap(), ["1"]);
    let odd = "né\r\n*3\r\n$3\r\nSET\r\n\0{x}";
    let large = "é".repeat(500_000);
    for value in ["", odd, &large] {
        assert_eq!(ask(&["redis.set", odd, value, "0", "0"]).unwrap(), ["1"]);
        assert!(ask(&["redis.get", odd]).unwrap() == [value]);
    }
    assert!(ask(&["redis.timeLeft", odd]).unwrap().is_empty());
    assert_eq!(ask(&["redis.set", odd, "x", "0", "1"]).unwrap(), ["0"]);
    assert_eq!(ask(&["redis.exists", odd]).unwrap(), ["1"]);
    assert_eq!(ask(&["redis.expire", odd, "60000"]).unwrap(), ["1"]);
    let left: i64 = ask(&["redis.timeLeft", odd]).unwrap()[0].parse().unwrap();
    assert!((50_000..=60_000).contains(&left));
    assert_eq!(ask(&["redis.delete", odd]).unwrap(), ["1"]);
    for op in ["redis.delete", "redis.exists"] {
        assert_eq!(ask(&[op, odd]).unwrap(), ["0"]);
    }
    assert_eq!(ask(&["redis.expire", odd, "60000"]).unwrap(), ["0"]);
    for op in ["redis.get", "redis.timeLeft", "redis.takeFirst"] {
        assert!(ask(&[op, odd]).unwrap().is_empty());
    }
    // Held for a minute, so that a slow machine cannot lose it between two calls.
    assert_eq!(
        ask(&["redis.set", "lock", "1", "60000", "1"]).unwrap(),
        ["1"]
    );
    // The lifetime that `set` was given is the one that the key has.
    let held: i64 = ask(&["redis.timeLeft", "lock"]).unwrap()[0]
        .parse()
        .unwrap();
    assert!((50_000..=60_000).contains(&held));
    assert_eq!(
        ask(&["redis.set", "lock", "2", "60000", "1"]).unwrap(),
        ["0"]
    );
    assert_eq!(ask(&["redis.expire", "lock", "50"]).unwrap(), ["1"]);
    thread::sleep(Duration::from_millis(80));
    assert_eq!(ask(&["redis.set", "lock", "2", "50", "1"]).unwrap(), ["1"]);

    assert_eq!(ask(&["redis.increment", "n", "5"]).unwrap(), ["5"]);
    assert_eq!(ask(&["redis.increment", "n", "-7"]).unwrap(), ["-2"]);
    ask(&["redis.set", "n", "9223372036854775807", "0", "0"]).unwrap();
    assert_eq!(ask(&["redis.increment", "n", "1"]), Err("limit"));
    let many = ask(&["redis.getMany", "n", "none", "n"]).unwrap();
    assert_eq!(
        many,
        [
            "1",
            "9223372036854775807",
            "0",
            "",
            "1",
            "9223372036854775807"
        ]
    );

    for (value, length) in [("a", "1"), ("", "2"), ("c", "3")] {
        assert_eq!(ask(&["redis.append", "list", value]).unwrap(), [length]);
    }
    assert_eq!(
        ask(&["redis.items", "list", "1", "1000"]).unwrap(),
        ["", "c"]
    );
    assert_eq!(ask(&["redis.items", "list", "0", "1"]).unwrap(), ["a"]);
    assert_eq!(ask(&["redis.takeFirst", "list"]).unwrap(), ["a"]);
    for fields in [
        &["redis.get", "list"][..],
        &["redis.append", "n", "x"],
        &["redis.takeFirst", "n"],
        &["redis.items", "n", "0", "1"],
        &["redis.increment", "list", "1"],
    ] {
        assert_eq!(ask(fields), Err("wrong_type"), "{fields:?}");
    }
    // Too much for one answer, and the connection goes on.
    for _ in 0..3 {
        ask(&["redis.append", "big", &large]).unwrap();
    }
    assert_eq!(ask(&["redis.items", "big", "0", "3"]), Err("limit"));
    assert_eq!(
        ask(&["redis.takeFirst", "big"]).unwrap()[0].len(),
        1_000_000
    );
    for key in ["big", "list", "n", "lock"] {
        ask(&["redis.delete", key]).unwrap();
    }
}

#[test]
fn malformed_operations_are_refused_without_a_server() {
    let open = |name: Option<&str>| {
        let settings = serde_json::json!({"url": "redis://127.0.0.1:9", "name": name});
        Keys::open(&serde_json::from_value(settings).unwrap(), false).unwrap()
    };
    let mut keys = open(None);
    let (long, large) = ("k".repeat(1_025), "v".repeat(1_000_001));
    for (fields, code) in [
        (&["redis.get", ""][..], "input"),
        (&["redis.get", &long], "input"),
        (&["redis.set", "k", &large, "0", "0"], "limit"),
        (&["redis.append", "k", &large], "limit"),
        (&["redis.set", "k", "v", "-1", "0"], "input"),
        (&["redis.set", "k", "v", "0", "2"], "input"),
        (&["redis.expire", "k", "0"], "input"),
        (&["redis.increment", "k", "1.5"], "input"),
        (&["redis.items", "k", "0", "1001"], "input"),
        (&["redis.getMany"], "limit"),
        (&["redis.get"], "operation"),
        (&["redis.ping", "x"], "operation"),
        (&["redis.EVAL", "return 1", "0"], "operation"),
        (&["redis.flushall", "k"], "operation"),
        // The keys of the queue and the shared state.
        (&["redis.get", "{kscript_jobs}:payloads"], "denied"),
        (&["redis.delete", "{kscript_shared_shop}:locks"], "denied"),
        (&["redis.getMany", "k", "{kscript_jobs}:jobs"], "denied"),
        (&["redis.ping"], UNAVAILABLE),
    ] {
        assert_eq!(run(&mut keys, fields), Err(code), "{:?}", fields[0]);
    }
    // Behind a name every key is its own.
    let mut mine = open(Some("shop"));
    let key = "{kscript_jobs}:jobs";
    assert_eq!(run(&mut mine, &["redis.get", key]), Err(UNAVAILABLE));
}

/// Real certificates of a peer that plays Redis behind TLS.
#[test]
#[ignore = "requires Python 3, the OpenSSL CLI and a private loopback listener"]
fn redis_certificate_validation() {
    use std::io::{BufRead, BufReader};
    let mut server = std::process::Command::new("python3")
        .args(["-I", "-B", "../tests/redis_tls.py"])
        .current_dir(env!("CARGO_MANIFEST_DIR"))
        .stdout(std::process::Stdio::piped())
        .spawn()
        .unwrap();
    let mut line = String::new();
    BufReader::new(server.stdout.take().unwrap())
        .read_line(&mut line)
        .unwrap();
    let (port, ca, other): (u16, String, String) = serde_json::from_str(&line).unwrap();
    let folder = std::env::temp_dir().join(crate::identity::token().unwrap());
    std::fs::create_dir(&folder).unwrap();
    let file = |name: &str, text: &str| {
        let path = folder.join(name);
        std::fs::write(&path, text).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        path.to_str().unwrap().to_owned()
    };
    let (ca, other) = (file("ca.pem", &ca), file("other.pem", &other));
    let open = |host: &str, ca: Option<&str>| {
        let url = format!("rediss://shop:disposable@{host}:{port}");
        let place = Place { ca, ..place(&url) };
        let result = ask(&mut Redis::new(place).unwrap(), "PING");
        result.map(words)
    };
    // The order matches the fixture's cases.
    let accepted = [open("localhost", Some(&ca)), open("127.0.0.1", Some(&ca))];
    let refused = [
        ("unknown authority", open("127.0.0.1", Some(&other))),
        ("public roots", open("127.0.0.1", None)),
        ("wrong name", open("127.0.0.1", Some(&ca))),
        ("expired", open("127.0.0.1", Some(&ca))),
        ("not yet valid", open("127.0.0.1", Some(&ca))),
        ("no TLS", open("127.0.0.1", Some(&ca))),
    ];
    assert!(server.wait().unwrap().success(), "TLS fixture failed");
    std::fs::remove_dir_all(&folder).unwrap();
    assert_eq!(accepted, [Ok(vec!["PONG".into()]), Ok(vec!["PONG".into()])]);
    for (case, result) in refused {
        assert_eq!(result, Err("tls"), "{case}");
    }
}

#[test]
fn an_address_comes_from_a_variable_that_is_passed() {
    let of = |url: &str, variable: Option<&str>, passed: &[&str], value: Option<&str>| {
        let mut found: Settings = serde_json::from_value(match variable {
            Some(name) => serde_json::json!({"url": url, "variable": name}),
            None => serde_json::json!({"url": url}),
        })
        .unwrap();
        let passed: Vec<String> = passed.iter().map(|name| name.to_string()).collect();
        found
            .address(&passed, |name| {
                value.filter(|_| name == "REDIS_URL").map(str::to_owned)
            })
            .map(|()| found.url)
    };
    let server = "redis://127.0.0.1:6379";
    let from = Some("REDIS_URL");
    assert_eq!(of("", from, &["REDIS_URL"], Some(server)).unwrap(), server);
    assert_eq!(of(server, None, &[], None).unwrap(), server);
    // Not passed, not there, empty, both, and neither.
    for refused in [
        of("", from, &[], Some(server)),
        of("", from, &["OTHER_URL"], Some(server)),
        of("", from, &["REDIS_URL"], None),
        of("", from, &["REDIS_URL"], Some("")),
        of(server, from, &["REDIS_URL"], Some(server)),
        of("", None, &[], None),
    ] {
        assert_eq!(refused, Err("configuration"));
    }
}
