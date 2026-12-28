use super::{BIND, INVALID, Storage};
use std::path::PathBuf;

#[path = "tests_atomic.rs"]
mod atomic;
#[path = "tests_change.rs"]
mod change;
#[path = "tests_log.rs"]
mod log;
#[path = "tests_schema.rs"]
mod schema_objects;

struct Scratch(PathBuf);

impl Scratch {
    fn new(name: &str) -> Self {
        // macOS can return /var/folders via a symlink. Use the physical
        // test root and keep SQLite's no-follow rule for all databases.
        let dir = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(format!("ksql-{name}-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn path(&self) -> String {
        self.0.join("fixture.db").to_str().unwrap().to_string()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.0).unwrap();
    }
}

fn call(db: &mut Storage, fields: &[&str]) -> super::Result<Vec<String>> {
    db.call(&fields.iter().map(|s| s.to_string()).collect::<Vec<_>>())
}

const UP: &str = "CREATE TABLE ksql_books (id INTEGER PRIMARY KEY, title TEXT NOT NULL UNIQUE, price DOUBLE PRECISION, ref BIGINT)";
const DOWN: &str = "DROP TABLE ksql_books";
const FIRST: &[&str] = &["sql.migrate", "1", "1", UP, "1", DOWN];

fn exercise(url: &str) {
    let mut db = Storage::open(url).unwrap();
    let first = FIRST;
    let mut plan = vec![
        "sql.verify",
        "1",
        "1",
        UP,
        "1",
        DOWN,
        "2",
        "1",
        "CREATE INDEX ksql_price ON ksql_books(price)",
        "1",
        "DROP INDEX ksql_price",
    ];
    assert_eq!(call(&mut db, &plan).unwrap_err(), "stale_schema");
    assert_eq!(call(&mut db, first).unwrap(), ["1"]);
    assert_eq!(call(&mut db, first).unwrap(), ["1"]);
    assert_eq!(call(&mut db, &plan).unwrap_err(), "stale_schema");
    let mut changed = first.to_vec();
    changed[5] = "DROP TABLE IF EXISTS ksql_books";
    assert_eq!(call(&mut db, &changed).unwrap_err(), "stale_schema");
    plan[0] = "sql.migrate";
    assert_eq!(call(&mut db, &plan).unwrap(), ["2"]);
    assert_eq!(call(&mut db, first).unwrap_err(), "stale_schema");
    plan[0] = "sql.verify";
    assert_eq!(call(&mut db, &plan).unwrap(), ["2"]);

    if url.starts_with("postgres") {
        let mut external = postgres::Client::connect(url, postgres::NoTls).unwrap();
        external.batch_execute("DROP INDEX ksql_price").unwrap();
        assert_eq!(call(&mut db, &plan).unwrap_err(), "stale_schema");
        external
            .batch_execute("CREATE INDEX ksql_price ON ksql_books(price)")
            .unwrap();
        assert_eq!(call(&mut db, &plan).unwrap(), ["2"]);
    }

    let put = "INSERT INTO ksql_books(title, id, price, ref) VALUES ($2, $1, $3, $4)";
    let data = "t'雪\n\t'); DROP TABLE ksql_books; --";
    let query = "SELECT title, price, ref FROM ksql_books WHERE id=$1";
    assert_eq!(
        call(
            &mut db,
            &["sql.execute", put, "4", "i42", data, "f2.5", "n"]
        )
        .unwrap(),
        ["1"]
    );
    assert_eq!(
        call(&mut db, &["sql.query", query, "1", "i42"]).unwrap(),
        ["3", "title", "price", "ref", data, "f2.5", "n"]
    );
    assert_eq!(
        call(&mut db, &["sql.execute", put, "1", "i2"]).unwrap_err(),
        BIND
    );
    assert_eq!(
        call(
            &mut db,
            &["sql.query", "SELECT id, id FROM ksql_books", "0"]
        )
        .unwrap_err(),
        "sql_columns"
    );

    let update = "UPDATE ksql_books SET title=$1 WHERE id=$2";
    assert_eq!(
        call(
            &mut db,
            &[
                "sql.transaction",
                update,
                "2",
                "tchanged",
                "i42",
                put,
                "4",
                "i42",
                "tduplicate",
                "n",
                "n"
            ]
        )
        .unwrap_err(),
        "sql_constraint"
    );
    assert_eq!(
        call(&mut db, &["sql.query", query, "1", "i42"]).unwrap()[4],
        data
    );
    assert_eq!(
        call(
            &mut db,
            &[
                "sql.transaction",
                update,
                "2",
                "tchanged",
                "i42",
                put,
                "4",
                "i1",
                "tnew",
                "n",
                "i9223372036854775807"
            ]
        )
        .unwrap(),
        ["2"]
    );
    drop(db);
    let mut db = Storage::open(url).unwrap();
    assert_eq!(
        call(&mut db, &["sql.query", query, "1", "i1"]).unwrap()[4..],
        ["tnew", "n", "i9223372036854775807"]
    );
    assert_eq!(
        call(
            &mut db,
            &[
                "sql.execute",
                "DELETE FROM ksql_books WHERE id=$1",
                "1",
                "i1"
            ]
        )
        .unwrap(),
        ["1"]
    );

    // A failed later statement rolls back the initial DDL and leaves history intact.
    let mut broken = plan.clone();
    broken[0] = "sql.migrate";
    broken.extend([
        "3",
        "2",
        "CREATE TABLE ksql_broken (id INTEGER)",
        "DROP TABLE ksql_nonexistent",
        "1",
        "DROP TABLE ksql_broken",
    ]);
    assert!(call(&mut db, &broken).is_err());
    assert_eq!(call(&mut db, &plan).unwrap(), ["2"]);
    plan[0] = "sql.rollback";
    assert_eq!(call(&mut db, &plan).unwrap(), ["1"]);
    let mut undo = first.to_vec();
    undo[0] = "sql.rollback";
    assert_eq!(call(&mut db, &undo).unwrap(), ["0"]);
}

#[test]
fn sqlite_migrations_binds_and_rollback() {
    let scratch = Scratch::new("sqlite");
    exercise(&scratch.path());
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_migrations_binds_and_rollback() {
    exercise(&std::env::var("KSCRIPT_TEST_POSTGRES").unwrap());
}

// A wrong name and a statement that cannot be read each have a code. The
// database's own text is in neither.
fn mistakes(url: &str) {
    let mut db = Storage::open(url).unwrap();
    for (text, code) in [
        ("SELECT 1 AS one FROM ksql_nowhere", "sql_no_table"),
        ("SELECT absent FROM (SELECT 1 AS one) AS t", "sql_no_column"),
        ("SELECT 1 AS one FROM FROM ksql_nowhere", "sql_syntax"),
        ("SELECT (1", "sql_syntax"),
        ("SELECT ksql_no_function(1) AS one", "sql_error"),
    ] {
        assert_eq!(
            call(&mut db, &["sql.query", text, "0"]).unwrap_err(),
            code,
            "{text}"
        );
    }
}

#[test]
fn sqlite_names_what_is_wrong() {
    let scratch = Scratch::new("mistakes");
    mistakes(&scratch.path());
    let mut db = Storage::open(&scratch.path()).unwrap();
    call(&mut db, FIRST).unwrap();
    let put = "INSERT INTO ksql_books (absent) VALUES (1)";
    assert_eq!(
        call(&mut db, &["sql.execute", put, "0"]).unwrap_err(),
        "sql_no_column"
    );
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_names_what_is_wrong() {
    mistakes(&std::env::var("KSCRIPT_TEST_POSTGRES").unwrap());
}

#[test]
fn sent_statements_are_counted_without_their_values() {
    let scratch = Scratch::new("sent");
    let mut db = Storage::open(&scratch.path()).unwrap();
    call(&mut db, FIRST).unwrap();
    // A migration is not a statement of the program.
    assert_eq!(call(&mut db, &["sql.sent"]).unwrap(), ["0"]);
    let insert = "INSERT INTO ksql_books (title) VALUES ($1)";
    call(&mut db, &["sql.execute", insert, "1", "tsecret"]).unwrap();
    call(&mut db, &["sql.query", "SELECT 1 AS one", "0"]).unwrap();
    let two = ["sql.transaction", insert, "1", "ta", insert, "1", "tb"];
    call(&mut db, &two).unwrap();
    let reply = call(&mut db, &["sql.sent"]).unwrap();
    assert_eq!(reply, ["4", insert, "SELECT 1 AS one", insert, insert]);
    assert!(!reply.concat().contains("secret"));
    // A refused request never reached the database.
    assert!(call(&mut db, &["sql.query", "DROP TABLE ksql_books", "0"]).is_err());
    assert_eq!(call(&mut db, &["sql.sent"]).unwrap()[0], "4");
    assert_eq!(call(&mut db, &["sql.sent", "1"]).unwrap_err(), INVALID);
    // Only the newest are kept, each cut short. The count goes on.
    let long = format!("SELECT '{}' AS é", "é".repeat(400));
    for _ in 0..super::KEPT {
        call(&mut db, &["sql.query", &long, "0"]).unwrap();
    }
    let reply = call(&mut db, &["sql.sent"]).unwrap();
    assert_eq!(reply[0], "104");
    assert_eq!(reply.len(), super::KEPT + 1);
    assert!(reply[1..].iter().all(|text| text.chars().count() == 300));
}

#[test]
fn malformed_or_unsafe_requests_are_rejected() {
    let scratch = Scratch::new("invalid");
    let mut db = Storage::open(&scratch.path()).unwrap();
    for request in [
        &[][..],
        &["sql.query", "SELECT 1", "0", "unused"],
        &["sql.execute", "COMMIT", "0"],
        &["sql.transaction", "INSERT INTO t VALUES(1); COMMIT", "0"],
        &["sql.transaction"],
        &["sql.query", "SELECT * FROM _KSCRIPT_MIGRATIONS", "0"],
        &["sql.query", "ATTACH DATABASE '/tmp/no' AS other", "0"],
        &["sql.query", "PRAGMA application_id=1", "0"],
        &["sql.execute", "VACUUM INTO 'other.db'", "0"],
        &["sql.migrate", "2", "1", UP, "1", DOWN],
        &["sql.migrate", "1", "1", UP, "1", "COMMIT"],
        &[
            "sql.migrate",
            "1",
            "1",
            // fts5 is the one kind a migration makes: tests_schema.rs.
            "CREATE VIRTUAL TABLE blocked USING fts4(a)",
            "1",
            DOWN,
        ],
        &["sql.query", "SELECT load_extension('forbidden')", "0"],
        &["sql.query", "SELECT randomblob(999999999)", "0"],
        &["sql.query", "SELECT $1", "1", "fNaN"],
        &["sql.query", "SELECT $1", "1", "b2"],
        &["sql.query", "SELECT $1", "1", "i9223372036854775808"],
        &["sql.query", "SELECT ?", "1", "tinput"],
    ] {
        assert!(call(&mut db, request).is_err(), "{request:?}");
    }
    assert_eq!(
        call(&mut db, &["sql.query", "SELECT 1 AS one", "0"]).unwrap(),
        ["1", "one", "i1"]
    );
    assert!(matches!(
        Storage::open("relative.db"),
        Err("invalid_database")
    ));
    assert!(matches!(
        Storage::open("postgresql://user@192.0.2.1/db"),
        Err("invalid_database")
    ));
    assert!(matches!(
        Storage::open("postgresql://user@127.0.0.1/db?hostaddr=192.0.2.1"),
        Err("invalid_database")
    ));
}

#[test]
fn schema_drift_and_database_ownership() {
    let scratch = Scratch::new("drift");
    let path = scratch.path();
    let mut db = Storage::open(&path).unwrap();
    call(&mut db, FIRST).unwrap();
    let external = rusqlite::Connection::open(&path).unwrap();
    external
        .execute_batch("ALTER TABLE ksql_books ADD COLUMN new_field TEXT")
        .unwrap();
    assert_eq!(call(&mut db, FIRST).unwrap_err(), "stale_schema");
    drop(db);
    external
        .pragma_update(None, "application_id", i32::from_be_bytes(*b"KSID"))
        .unwrap();
    assert!(matches!(Storage::open(&path), Err("invalid_database")));
    assert_eq!(
        call(
            &mut Storage::open(&scratch.0.join("new.db").to_string_lossy()).unwrap(),
            &["sql.query", "COMMIT", "0"]
        )
        .unwrap_err(),
        INVALID
    );
}

#[test]
fn do_not_adopt_existing_databases() {
    let scratch = Scratch::new("foreign");
    let path = scratch.path();
    let db = rusqlite::Connection::open(&path).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
    }
    db.execute_batch("CREATE TABLE sentinel(v INTEGER); INSERT INTO sentinel VALUES (7)")
        .unwrap();
    let mut storage = Storage::open(&path).unwrap();
    let migrate = call(&mut storage, FIRST);
    assert_eq!(migrate.unwrap_err(), "not_adopted");
    for (sql, expected) in [("PRAGMA application_id", 0), ("SELECT v FROM sentinel", 7)] {
        assert_eq!(
            db.query_row(sql, [], |r| r.get::<_, i32>(0)).unwrap(),
            expected
        );
    }
}

#[test]
fn migrations_can_add_a_column() {
    let scratch = Scratch::new("add-column");
    let mut db = Storage::open(&scratch.path()).unwrap();
    call(&mut db, FIRST).unwrap();
    let two = [
        "sql.migrate",
        "1",
        "1",
        UP,
        "1",
        DOWN,
        "2",
        "1",
        "ALTER TABLE ksql_books ADD COLUMN extra TEXT NOT NULL DEFAULT 'x'",
        "1",
        "ALTER TABLE ksql_books DROP COLUMN extra",
    ];
    assert_eq!(call(&mut db, &two).unwrap(), ["2"]);
    let mut verify = two.to_vec();
    verify[0] = "sql.verify";
    assert_eq!(call(&mut db, &verify).unwrap(), ["2"]);
}

#[test]
fn printf_cannot_build_oversized_text() {
    let scratch = Scratch::new("printf");
    let mut db = Storage::open(&scratch.path()).unwrap();
    let rows = call(
        &mut db,
        &["sql.query", "SELECT printf('%1000000000s', 'x') AS v", "0"],
    );
    // The statement fails or yields NULL, never a gigabyte of text.
    if let Ok(fields) = rows {
        assert!(fields.iter().all(|f| f.len() < (1 << 21)));
    }
}

/// Shared by both databases.
fn returning(url: &str) {
    let mut db = Storage::open(url).unwrap();
    let count = ["sql.query", "SELECT count(*) AS n FROM ksql_returning", "0"];
    let table = [
        "sql.migrate",
        "1",
        "1",
        "CREATE TABLE ksql_returning (id INTEGER PRIMARY KEY, v TEXT)",
        "1",
        "DROP TABLE ksql_returning",
    ];
    call(&mut db, &table).unwrap();
    let insert = "INSERT INTO ksql_returning (id, v) VALUES ($1, $2) RETURNING id, v";
    let args = ["sql.executeReturning", insert, "2", "i1", "ta"];
    assert_eq!(call(&mut db, &args).unwrap(), ["2", "id", "v", "i1", "ta"]);
    assert_eq!(call(&mut db, &args).unwrap_err(), "sql_constraint");

    // The read operation and the row-less one never write.
    let second = "INSERT INTO ksql_returning (id) VALUES (2)";
    for request in [
        &[
            "sql.query",
            "INSERT INTO ksql_returning (id) VALUES (2) RETURNING id",
            "0",
        ][..],
        &[
            "sql.query",
            "WITH x AS (SELECT 2) INSERT INTO ksql_returning (id) SELECT * FROM x RETURNING id",
            "0",
        ],
        &["sql.executeReturning", second, "0"],
        &["sql.executeReturning", "DROP TABLE ksql_returning", "0"],
        &["sql.executeReturning", "SELECT 1 AS one", "0"],
    ] {
        assert_eq!(call(&mut db, request).unwrap_err(), INVALID, "{request:?}");
    }
    assert_eq!(call(&mut db, &count).unwrap(), ["1", "n", "i1"]);

    // A reply over the limit undoes the write that produced it.
    let big = "v".repeat(60_000);
    let param = format!("t{big}");
    // PostgreSQL does not number an integer primary key itself.
    let rows: Vec<_> = (100..120).map(|id| format!("({id}, $1)")).collect();
    let many = format!(
        "INSERT INTO ksql_returning (id, v) VALUES {} RETURNING v",
        rows.join(",")
    );
    let request = ["sql.executeReturning", &many, "1", &param];
    assert_eq!(call(&mut db, &request).unwrap_err(), "sql_limit");
    assert_eq!(call(&mut db, &count).unwrap(), ["1", "n", "i1"]);

    let update = "WITH t AS (SELECT CAST($1 AS TEXT) AS wanted) UPDATE ksql_returning SET v = 'b' \
        WHERE id IN (SELECT CAST(wanted AS INTEGER) FROM t) RETURNING v";
    let request = ["sql.executeReturning", update, "1", "t1"];
    assert_eq!(call(&mut db, &request).unwrap(), ["1", "v", "tb"]);
    let delete = "DELETE FROM ksql_returning RETURNING id";
    let request = ["sql.executeReturning", delete, "0"];
    assert_eq!(call(&mut db, &request).unwrap(), ["1", "id", "i1"]);
}

#[test]
fn sqlite_writes_that_return_rows() {
    let scratch = Scratch::new("returning");
    returning(&scratch.path());
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_writes_that_return_rows() {
    returning(&std::env::var("KSCRIPT_TEST_POSTGRES").unwrap());
}

/// The service binds and returns bool, int, float and text only. These casts are how an
/// application reads and writes `timestamptz` and `bytea` columns.
#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_time_and_bytea_casts() {
    let mut db = Storage::open(&std::env::var("KSCRIPT_TEST_POSTGRES").unwrap()).unwrap();
    let mut table = [
        "sql.migrate",
        "1",
        "1",
        "CREATE TABLE ksql_casts (id INTEGER PRIMARY KEY, at TIMESTAMPTZ, hash BYTEA)",
        "1",
        "DROP TABLE ksql_casts",
    ];
    call(&mut db, &table).unwrap();
    let insert = "INSERT INTO ksql_casts (id, at, hash) VALUES \
                  ($1, to_timestamp($2::int8 / 1000.0), decode($3, 'hex'))";
    let at = "i1796378400123";
    for row in [["i1", at, "tdeadbeef"], ["i2", "n", "n"]] {
        let args = ["sql.execute", insert, "3", row[0], row[1], row[2]];
        assert_eq!(call(&mut db, &args).unwrap(), ["1"]);
    }
    let read = "SELECT floor(extract(epoch FROM at) * 1000)::int8 AS ms, \
                to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"') AS iso, \
                encode(hash, 'hex') AS hex FROM ksql_casts ORDER BY id";
    assert_eq!(
        call(&mut db, &["sql.query", read, "0"]).unwrap(),
        [
            "3",
            "ms",
            "iso",
            "hex",
            at,
            "t2026-12-04T10:00:00.123Z",
            "tdeadbeef",
            "n",
            "n",
            "n"
        ]
    );
    let find = "SELECT id FROM ksql_casts WHERE hash = decode($1, 'hex') \
                AND at <= to_timestamp($2::int8 / 1000.0)";
    assert_eq!(
        call(&mut db, &["sql.query", find, "2", "tdeadbeef", at]).unwrap(),
        ["1", "id", "i1"]
    );
    // Without the casts both directions are refused rather than converted.
    for (query, args, code) in [
        ("SELECT at FROM ksql_casts", &[][..], "sql_type"),
        ("SELECT hash FROM ksql_casts", &[], "sql_type"),
        ("SELECT id FROM ksql_casts WHERE at > $1", &[at], "sql_bind"),
        (
            "SELECT id FROM ksql_casts WHERE hash = $1",
            &["tdeadbeef"],
            "sql_bind",
        ),
    ] {
        let count = args.len().to_string();
        let mut request = vec!["sql.query", query, &count];
        request.extend_from_slice(args);
        assert_eq!(call(&mut db, &request).unwrap_err(), code, "{query}");
    }
    table[0] = "sql.rollback";
    call(&mut db, &table).unwrap();
}

#[test]
fn escaped_identifiers_cannot_hide_the_history_table() {
    let scratch = Scratch::new("escaped");
    let mut db = Storage::open(&scratch.path()).unwrap();
    for sql in [
        r#"SELECT * FROM U&"\005Fkscript_migrations""#,
        r#"SELECT * FROM u&"!005Fkscript_migrations" UESCAPE '!'"#,
    ] {
        let request = ["sql.query", sql, "0"];
        assert_eq!(call(&mut db, &request).unwrap_err(), INVALID, "{sql}");
    }
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_queries_cannot_write() {
    let url = std::env::var("KSCRIPT_TEST_POSTGRES").unwrap();
    // Every step creates one object, so none needs a semicolon.
    let setup = [
        "sql.migrate",
        "1",
        "1",
        "CREATE TABLE ksql_ro (id INTEGER)",
        "1",
        "DROP TABLE ksql_ro",
        "2",
        "1",
        "CREATE SEQUENCE ksql_ro_seq",
        "1",
        "DROP SEQUENCE ksql_ro_seq",
        "3",
        "1",
        "CREATE FUNCTION ksql_ro_write() RETURNS int LANGUAGE sql \
         AS 'INSERT INTO ksql_ro VALUES (1) RETURNING id'",
        "1",
        "DROP FUNCTION ksql_ro_write",
    ];
    // Only an operator migration may create the fixture function. Exercise
    // query restrictions on a fresh application connection.
    assert_eq!(
        call(&mut Storage::open(&url).unwrap(), &setup).unwrap_err(),
        INVALID
    );
    {
        let mut operator = Storage::open(&url).unwrap();
        operator.by_operator();
        call(&mut operator, &setup).unwrap();
    }
    let mut db = Storage::open(&url).unwrap();
    let query = |db: &mut Storage, sql: &str| call(db, &["sql.query", sql, "0"]);

    for sql in [
        "SELECT nextval('ksql_ro_seq')",
        "SELECT setval('ksql_ro_seq', 50)",
        "SELECT ksql_ro_write()",
        "SELECT set_config('transaction_read_only', 'off', true)",
    ] {
        assert!(query(&mut db, sql).is_err(), "{sql}");
    }
    assert_eq!(
        query(&mut db, "SELECT count(*) AS n FROM ksql_ro").unwrap(),
        ["1", "n", "i0"]
    );
    assert_eq!(
        query(&mut db, "SELECT is_called AS used FROM ksql_ro_seq").unwrap(),
        ["1", "used", "b0"]
    );

    // Nor does a session lock, even when the reply itself cannot be read.
    assert!(query(&mut db, "SELECT pg_advisory_lock(7)").is_err());
    let locks = "SELECT count(*) AS n FROM pg_locks \
        WHERE locktype = 'advisory' AND pid = pg_backend_pid()";
    assert_eq!(query(&mut db, locks).unwrap(), ["1", "n", "i0"]);

    // A session setting made by a query does not outlive it.
    for sql in [
        "SELECT set_config('statement_timeout', '0', false) AS v",
        "SELECT set_config('default_transaction_read_only', 'on', false) AS v",
    ] {
        query(&mut db, sql).unwrap();
    }
    let timeout = "SELECT current_setting('statement_timeout') AS v";
    assert_eq!(query(&mut db, timeout).unwrap(), ["1", "v", "t5s"]);
    let insert = ["sql.execute", "INSERT INTO ksql_ro VALUES (2)", "0"];
    assert_eq!(call(&mut db, &insert).unwrap(), ["1"]);
}

// Two guards stop a write in `sql.query`. Each must hold without the other.
#[test]
fn sqlite_query_guards_hold_on_their_own() {
    let db = rusqlite::Connection::open_in_memory().unwrap();
    db.execute_batch("CREATE TABLE t (id INTEGER)").unwrap();
    let write = "INSERT INTO t VALUES (1) RETURNING id";
    assert_eq!(
        super::Driver::query(&mut &db, write, &[]).err(),
        Some(INVALID)
    );
    let rows: i64 = db
        .query_row("SELECT count(*) FROM t", [], |row| row.get(0))
        .unwrap();
    assert_eq!(rows, 0);

    let scratch = Scratch::new("verbs");
    let mut db = Storage::open(&scratch.path()).unwrap();
    let with = "WITH x AS (SELECT 1 AS n) SELECT n FROM x";
    assert_eq!(
        call(&mut db, &["sql.query", with, "0"]).unwrap_err(),
        INVALID
    );
}
