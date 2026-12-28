//! `KSCRIPT_TEST_MYSQL=mysql://user:password@127.0.0.1:3306/disposable`,
//! for MySQL and MariaDB, then `cargo test mysql -- --ignored`.
use super::*;
use crate::storage::Storage;

fn call(db: &mut Storage, fields: &[&str]) -> Result<Vec<String>> {
    db.call(&fields.iter().map(|s| s.to_string()).collect::<Vec<_>>())
}

#[test]
fn a_password_leaves_this_machine_without_tls_only_on_a_private_network() {
    let new = |url: &str, private: bool| Target::new(url, None, private);
    for url in [
        "mysql://app:x@database/shop",
        "mariadb://app:x@10.1.2.3:3307/shop",
        "mysql://app:x@localhost/shop",
    ] {
        assert!(new(url, false).is_err(), "{url}");
        let target = new(url, true).unwrap_or_else(|code| panic!("{url} {code}"));
        assert!(target.near.is_some() && !target.local);
    }
    for url in [
        "mysql://app:x@8.8.8.8/shop",
        // A setting in the address could turn a check off.
        "mysql://app:x@127.0.0.1/shop?verify_ca=false",
        "mysql://app:x@127.0.0.1/shop?socket=/tmp/x",
        "mysql://app:x@127.0.0.1/shop#x",
        "mysql://app:x@127.0.0.1",
        "mysql://127.0.0.1/shop",
        "mysql://app:x@/shop",
        "postgresql://app:x@127.0.0.1/shop",
    ] {
        assert!(new(url, true).is_err(), "{url}");
    }
    assert!(new("mysql://app:x@[::1]/shop", false).is_ok_and(|t| t.local));
    assert!(Target::new("mysql://app:x@database/shop", Some("/no/such/ca.pem"), true).is_err());

    let looked = |addresses: &[&str]| {
        let all: Vec<IpAddr> = addresses.iter().map(|a| a.parse().unwrap()).collect();
        nearest(&all).map(|found| found.len())
    };
    assert_eq!(looked(&["172.18.0.2", "fd00::2"]), Ok(2));
    for bad in [&[][..], &["8.8.8.8"], &["172.18.0.2", "8.8.8.8"]] {
        assert_eq!(looked(bad), Err(UNAVAILABLE), "{bad:?}");
    }
}

#[test]
fn numbered_values_become_the_marks_of_mysql() {
    let args = [Value::Int(1), Value::Text("two")];
    let text =
        "SELECT '$1', \"$2\", `$3`, $2, $1, $2 -- $4\n# $5\n/* $6 */ FROM t WHERE a = 'x''$7'";
    let (out, values) = marked(text, &args).unwrap();
    assert_eq!(
        out,
        "SELECT '$1', \"$2\", `$3`, ?, ?, ? -- $4\n# $5\n/* $6 */ FROM t WHERE a = 'x''$7'"
    );
    assert_eq!(values, [args[1], args[0], args[1]]);
    // `--x` is a sign twice, so what follows counts.
    assert_eq!(
        marked("SELECT 1 --$1", &args[..1]).unwrap().0,
        "SELECT 1 --?"
    );
    let (out, values) = marked("SELECT ?, ?", &args).unwrap();
    assert_eq!((out.as_str(), values.len()), ("SELECT ?, ?", 2));
    for (text, args) in [
        ("SELECT $0", &args[..1]),
        ("SELECT $2", &args[..1]),
        ("SELECT $1", &args[..]),
        ("SELECT $99999999999999999999", &args[..1]),
    ] {
        assert_eq!(marked(text, args).unwrap_err(), BIND, "{text}");
    }
}

/// Statements that the provider refuses, to make the tables of a test.
fn prepare(url: &str, statements: &[&str]) {
    let mut mysql = Mysql::open(url, None, false).unwrap();
    let conn = mysql.conn.as_mut().unwrap();
    mysql.runtime.block_on(async {
        for text in statements {
            conn.query_drop(*text).await.unwrap();
        }
    });
}

#[test]
#[ignore = "requires KSCRIPT_TEST_MYSQL pointing at a disposable database"]
fn statements_and_transactions_on_a_server() {
    let url = std::env::var("KSCRIPT_TEST_MYSQL").unwrap();
    prepare(
        &url,
        &[
            "DROP TABLE IF EXISTS ksql_things",
            "CREATE TABLE ksql_things (id BIGINT AUTO_INCREMENT PRIMARY KEY, \
             name VARCHAR(40) NOT NULL UNIQUE, price DOUBLE, live BOOLEAN, \
             raw VARBINARY(8), amount DECIMAL(8,2)) ENGINE=InnoDB",
        ],
    );
    let mut db = Storage::open(&url).unwrap();
    let insert = "INSERT INTO ksql_things (name, price, live) VALUES (?, ?, ?)";
    assert_eq!(
        call(&mut db, &["sql.execute", insert, "3", "tone", "f1.5", "b1"]).unwrap(),
        ["1"]
    );
    let all = "SELECT id, name, price, live, raw FROM \"ksql_things\" ORDER BY id";
    assert_eq!(
        call(&mut db, &["sql.query", all, "0"]).unwrap(),
        [
            "5", "id", "name", "price", "live", "raw", "i1", "tone", "f1.5", "b1", "n"
        ]
    );
    // Rows that matched count, also when nothing changed in them.
    let update = "UPDATE ksql_things SET price = $1 WHERE name = $2";
    assert_eq!(
        call(&mut db, &["sql.execute", update, "2", "f1.5", "tone"]).unwrap(),
        ["1"]
    );

    for (fields, code) in [
        (
            &["sql.execute", insert, "3", "tone", "n", "n"][..],
            "sql_constraint",
        ),
        (
            &["sql.execute", insert, "3", "n", "n", "n"],
            "sql_constraint",
        ),
        (&["sql.execute", insert, "1", "tx"], "sql_bind"),
        (
            &["sql.query", "SELECT x FROM ksql_things", "0"],
            "sql_no_column",
        ),
        (
            &["sql.query", "SELECT 1 FROM ksql_none", "0"],
            "sql_no_table",
        ),
        (&["sql.query", "SELECT FROM WHERE", "0"], "sql_syntax"),
        (
            &[
                "sql.query",
                "SELECT CAST(1.5 AS DECIMAL(8,2)) AS amount",
                "0",
            ],
            "sql_type",
        ),
        (&["sql.query", "SELECT 1; SELECT 2", "0"], "invalid_sql"),
        (&["sql.query", "SELECT 1 INTO @x", "0"], "invalid_sql"),
        (
            &["sql.execute", "DROP TABLE ksql_things", "0"],
            "invalid_sql",
        ),
    ] {
        assert_eq!(call(&mut db, fields).unwrap_err(), code, "{fields:?}");
    }

    // All of a batch or nothing.
    let add = "INSERT INTO ksql_things (name) VALUES ('two')";
    assert_eq!(
        call(&mut db, &["sql.transaction", add, "0", add, "0"]).unwrap_err(),
        "sql_constraint"
    );
    let counted = &["sql.query", "SELECT COUNT(*) AS n FROM ksql_things", "0"];
    assert_eq!(call(&mut db, counted).unwrap(), ["1", "n", "i1"]);

    // Levels of one open transaction.
    assert_eq!(call(&mut db, &["sql.begin", "10000"]).unwrap(), ["1"]);
    call(&mut db, &["sql.execute", add, "0"]).unwrap();
    assert_eq!(call(&mut db, &["sql.begin", "10000"]).unwrap(), ["2"]);
    let three = "INSERT INTO ksql_things (name) VALUES ('three')";
    call(&mut db, &["sql.execute", three, "0"]).unwrap();
    // A statement that fails is undone alone, the batch with it.
    let four = "INSERT INTO ksql_things (name) VALUES ('four')";
    assert_eq!(
        call(&mut db, &["sql.transaction", four, "0", add, "0"]).unwrap_err(),
        "sql_constraint"
    );
    assert_eq!(call(&mut db, counted).unwrap(), ["1", "n", "i3"]);
    call(&mut db, &["sql.undo", "2"]).unwrap();
    assert_eq!(call(&mut db, &["sql.commit", "1"]).unwrap(), ["0"]);
    assert_eq!(call(&mut db, counted).unwrap(), ["1", "n", "i2"]);

    // A deadline ends the transaction.
    call(&mut db, &["sql.begin", "200"]).unwrap();
    call(&mut db, &["sql.execute", three, "0"]).unwrap();
    std::thread::sleep(Duration::from_millis(300));
    assert_eq!(call(&mut db, counted).unwrap_err(), "transaction_expired");
    call(&mut db, &["sql.undo", "1"]).unwrap();
    assert_eq!(call(&mut db, counted).unwrap(), ["1", "n", "i2"]);

    // Too long: the session ends, and the next request has a new one.
    let before = Instant::now();
    assert_eq!(
        call(&mut db, &["sql.query", "SELECT SLEEP(20) AS x", "0"]).unwrap_err(),
        "sql_limit"
    );
    assert!(before.elapsed() < Duration::from_secs(9));
    assert_eq!(call(&mut db, counted).unwrap(), ["1", "n", "i2"]);

    // A writer that waits for another one gives up, and keeps nothing.
    let mut other = Storage::open(&url).unwrap();
    call(&mut db, &["sql.begin", "10000"]).unwrap();
    let price = "UPDATE ksql_things SET price = 3 WHERE name = 'one'";
    call(&mut db, &["sql.execute", price, "0"]).unwrap();
    assert_eq!(
        call(&mut other, &["sql.execute", price, "0"]).unwrap_err(),
        "sql_busy"
    );
    call(&mut db, &["sql.undo", "1"]).unwrap();
    assert_eq!(
        call(&mut other, &["sql.execute", price, "0"]).unwrap(),
        ["1"]
    );

    // A session lock does not outlive the read that took it.
    let lock = "SELECT GET_LOCK('ksql', 0) AS got";
    assert_eq!(
        call(&mut db, &["sql.query", lock, "0"]).unwrap(),
        ["1", "got", "i1"]
    );
    assert_eq!(
        call(&mut other, &["sql.query", lock, "0"]).unwrap(),
        ["1", "got", "i1"]
    );
    prepare(&url, &["DROP TABLE ksql_things"]);
}

/// A reader who is gone ends the statement, on the server too.
#[test]
#[ignore = "requires KSCRIPT_TEST_MYSQL pointing at a disposable database"]
fn a_cancelled_read_stops_on_the_server() {
    let url = std::env::var("KSCRIPT_TEST_MYSQL").unwrap();
    let mut db = Storage::open(&url).unwrap();
    let flight = crate::flight::Flight::new(1, Duration::from_secs(5));
    let gone = Arc::clone(&flight);
    let cancel = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        assert!(gone.cancel());
    });
    let fields = ["sql.query", "SELECT SLEEP(4) AS ksql_cancel", "0"].map(str::to_owned);
    let before = Instant::now();
    assert_eq!(db.run(&fields, Some(&flight)).unwrap_err(), "cancelled");
    assert!(before.elapsed() < Duration::from_secs(3));
    cancel.join().unwrap();
    let running = "SELECT COUNT(*) AS n FROM information_schema.processlist \
        WHERE info LIKE 'SELECT SLEEP(4) AS ksql\\_cancel%'";
    assert_eq!(
        call(&mut db, &["sql.query", running, "0"]).unwrap(),
        ["1", "n", "i0"]
    );
}

/// `KSCRIPT_TEST_MYSQL_CA`: the authority of the certificate of that server.
#[test]
#[ignore = "requires KSCRIPT_TEST_MYSQL and KSCRIPT_TEST_MYSQL_CA"]
fn a_configured_authority_means_tls() {
    let url = std::env::var("KSCRIPT_TEST_MYSQL").unwrap();
    let Ok(ca) = std::env::var("KSCRIPT_TEST_MYSQL_CA") else {
        return;
    };
    let mut mysql = Mysql::open(&url, Some(&ca), false).unwrap();
    let conn = mysql.conn.as_mut().unwrap();
    let cipher: Option<(String, String)> = mysql
        .runtime
        .block_on(conn.query_first("SHOW SESSION STATUS LIKE 'Ssl_cipher'"))
        .unwrap();
    assert!(cipher.is_some_and(|(_, cipher)| !cipher.is_empty()));
}

#[test]
#[ignore = "requires KSCRIPT_TEST_MYSQL pointing at a disposable empty database"]
fn migrations_are_saved_version_by_version() {
    let url = std::env::var("KSCRIPT_TEST_MYSQL").unwrap();
    let clean = [
        "DROP VIEW IF EXISTS ksql_titles",
        "DROP TABLE IF EXISTS ksql_notes, ksql_books, _kscript_migrations",
    ];
    prepare(&url, &clean);
    let mut db = Storage::open(&url).unwrap();
    const BOOKS: &str = "CREATE TABLE ksql_books (id INTEGER PRIMARY KEY, \
        title VARCHAR(80) NOT NULL UNIQUE, price DOUBLE CHECK (price >= 0))";
    const NOTES: &str = "CREATE TABLE ksql_notes (id INTEGER PRIMARY KEY, book INTEGER, \
        FOREIGN KEY (book) REFERENCES ksql_books (id) ON DELETE CASCADE)";
    const VIEW: &str = "CREATE VIEW ksql_titles AS SELECT title FROM ksql_books";
    let one: &[&str] = &["1", "1", BOOKS, "1", "DROP TABLE ksql_books"];
    let two: &[&str] = &[
        "2",
        "2",
        NOTES,
        VIEW,
        "2",
        "DROP VIEW ksql_titles",
        "DROP TABLE ksql_notes",
    ];
    let plan = |op: &'static str| [&[op][..], one, two].concat();
    let status = |db: &mut Storage| call(db, &plan("sql.status")).unwrap();

    assert_eq!(status(&mut db), ["mysql", "local", "new", "0"]);
    assert_eq!(
        call(&mut db, &plan("sql.verify")).unwrap_err(),
        "stale_schema"
    );
    assert_eq!(call(&mut db, &plan("sql.migrate")).unwrap(), ["2"]);
    assert_eq!(call(&mut db, &plan("sql.migrate")).unwrap(), ["2"]);
    assert_eq!(call(&mut db, &plan("sql.verify")).unwrap(), ["2"]);
    assert_eq!(status(&mut db), ["mysql", "local", "same", "2", "1", "2"]);
    assert_eq!(call(&mut db, &plan("sql.rollback")).unwrap(), ["1"]);

    let change = |action, dry, from, take, losses: &[&'static str]| {
        let count = if losses.is_empty() { "0" } else { "1" };
        let head = ["sql.change", action, dry, from, take, count];
        [&head[..], losses, one, two].concat()
    };
    // A dry run changes nothing.
    let up = change("up", "1", "1", "0", &[]);
    assert_eq!(call(&mut db, &up).unwrap(), ["dry", "2"]);
    assert_eq!(status(&mut db), ["mysql", "local", "same", "1", "1"]);
    // Data that would be lost stops the change before it runs.
    prepare(&url, &["INSERT INTO ksql_books VALUES (1, 'Emma', 1)"]);
    let kept = ["1", "SELECT 1 AS found FROM ksql_books LIMIT 1"];
    let down = change("down", "0", "1", "1", &kept);
    assert_eq!(call(&mut db, &down).unwrap(), ["refused", "1", "1"]);
    let fresh = change("fresh", "0", "0", "0", &[]);
    assert_eq!(
        call(&mut db, &fresh).unwrap(),
        ["refused", "0", "ksql_books"]
    );
    assert_eq!(status(&mut db), ["mysql", "local", "same", "1", "1"]);
    let agreed = change("fresh", "0", "0", "1", &[]);
    assert_eq!(call(&mut db, &agreed).unwrap(), ["done", "2"]);
    assert_eq!(status(&mut db), ["mysql", "local", "same", "2", "1", "2"]);
    let all = change("down", "0", "2", "2", &[]);
    assert_eq!(call(&mut db, &all).unwrap(), ["done", "0"]);
    assert_eq!(status(&mut db), ["mysql", "local", "same", "0"]);

    // A statement that fails is named, and what ran before it stays.
    let broken = [
        "sql.apply",
        "up",
        "0",
        "0",
        "0",
        "0",
        "1",
        "2",
        BOOKS,
        "CREATE TABLE ksql_books (id INTEGER)",
        "1",
        "DROP TABLE ksql_books",
    ];
    let reply = call(&mut db, &broken).unwrap();
    assert_eq!(reply[..3], ["failed", "1", "2"]);
    assert_eq!(status(&mut db)[2..], ["changed", "1"]);
    prepare(&url, &["DROP TABLE ksql_books"]);
    assert_eq!(call(&mut db, &plan("sql.migrate")).unwrap(), ["2"]);
    prepare(&url, &clean);
}

#[test]
#[ignore = "requires KSCRIPT_TEST_MYSQL pointing at a disposable database"]
fn a_session_that_is_lost_is_replaced() {
    let url = std::env::var("KSCRIPT_TEST_MYSQL").unwrap();
    let mut db = Storage::open(&url).unwrap();
    let own = ["sql.query", "SELECT CONNECTION_ID() AS id", "0"];
    let one = ["sql.query", "SELECT 1 AS n", "0"];
    // How many `KILL`s the server has been sent.
    let kills = || {
        let mut mysql = Mysql::open(&url, None, false).unwrap();
        let conn = mysql.conn.as_mut().unwrap();
        let row: Option<(String, String)> = mysql
            .runtime
            .block_on(conn.query_first("SHOW GLOBAL STATUS LIKE 'Com_kill'"))
            .unwrap();
        row.unwrap().1.parse::<u64>().unwrap()
    };
    let id = call(&mut db, &own).unwrap()[2][1..].to_owned();
    // Ended by the server: an idle limit and a restart look the same.
    prepare(&url, &[&format!("KILL CONNECTION {id}")]);
    let before = kills();
    assert!(call(&mut db, &one).is_err());
    assert_eq!(call(&mut db, &one).unwrap(), ["1", "n", "i1"]);
    // A row over the 4 MiB that a packet may have.
    let large = ["sql.query", "SELECT REPEAT('x', 5000000) AS x", "0"];
    assert!(call(&mut db, &large).is_err());
    assert_eq!(call(&mut db, &one).unwrap(), ["1", "n", "i1"]);
    // Neither session was left running, so no number was sent to be killed.
    assert_eq!(kills(), before);
    let slow = ["sql.query", "SELECT SLEEP(20) AS x", "0"];
    assert_eq!(call(&mut db, &slow).unwrap_err(), "sql_limit");
    assert_eq!(kills(), before + 1);
}

#[test]
#[ignore = "requires KSCRIPT_TEST_MYSQL pointing at a disposable database"]
fn writes_that_return_rows_need_mariadb() {
    let url = std::env::var("KSCRIPT_TEST_MYSQL").unwrap();
    prepare(
        &url,
        &[
            "DROP TABLE IF EXISTS ksql_back",
            "CREATE TABLE ksql_back (id BIGINT AUTO_INCREMENT PRIMARY KEY, n VARCHAR(8) UNIQUE)",
        ],
    );
    let mut db = Storage::open(&url).unwrap();
    let insert = [
        "sql.executeReturning",
        "INSERT INTO ksql_back (n) VALUES ($1) RETURNING id, n",
        "1",
        "ta",
    ];
    let maria = call(
        &mut db,
        &["sql.query", "SELECT VERSION() LIKE '%MariaDB%' AS m", "0"],
    )
    .unwrap()[2]
        .ends_with('1');
    if maria {
        assert_eq!(
            call(&mut db, &insert).unwrap(),
            ["2", "id", "n", "i1", "ta"]
        );
        assert_eq!(call(&mut db, &insert).unwrap_err(), "sql_constraint");
        // Without a row to give back the write is taken back.
        let plain = ["sql.executeReturning", "UPDATE ksql_back SET n = 'b'", "0"];
        assert_eq!(call(&mut db, &plain).unwrap_err(), "invalid_sql");
    } else {
        assert_eq!(call(&mut db, &insert).unwrap_err(), "sql_syntax");
    }
    let held = call(&mut db, &["sql.query", "SELECT n FROM ksql_back", "0"]).unwrap();
    assert_eq!(held.len(), if maria { 3 } else { 2 });
    assert!(!maria || held[2] == "ta");
    prepare(&url, &["DROP TABLE ksql_back"]);
}
