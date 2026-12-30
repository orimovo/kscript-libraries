//! One transaction over many requests (`atomic` in kscript/sql).
use super::{Scratch, call};
use crate::storage::Storage;
use std::{thread::sleep, time::Duration};

const TABLE: &[&str] = &[
    "sql.migrate",
    "1",
    "1",
    "CREATE TABLE ksql_atomic (id INTEGER PRIMARY KEY, v INTEGER NOT NULL)",
    "1",
    "DROP TABLE ksql_atomic",
];

fn put(db: &mut Storage, id: &str) -> crate::storage::Result<Vec<String>> {
    let text = "INSERT INTO ksql_atomic (id, v) VALUES ($1, 0)";
    call(db, &["sql.execute", text, "1", id])
}

fn rows(db: &mut Storage) -> String {
    let text = "SELECT count(*) AS n FROM ksql_atomic";
    call(db, &["sql.query", text, "0"]).unwrap()[2].clone()
}

fn begin(db: &mut Storage, limit: &str) -> crate::storage::Result<Vec<String>> {
    call(db, &["sql.begin", limit])
}

fn exercise(url: &str) {
    let mut db = Storage::open(url).unwrap();
    let mut other = Storage::open(url).unwrap();
    call(&mut db, TABLE).unwrap();

    // Read, decide and write, seen by nobody else until the commit.
    assert_eq!(begin(&mut db, "5000").unwrap(), ["1"]);
    put(&mut db, "i1").unwrap();
    assert_eq!(rows(&mut db), "i1");
    assert_eq!(rows(&mut other), "i0");
    // A statement that fails takes nothing else with it.
    assert_eq!(put(&mut db, "i1").unwrap_err(), "sql_constraint");
    let batch = "INSERT INTO ksql_atomic (id, v) VALUES ($1, 0)";
    let two = ["sql.transaction", batch, "1", "i7", batch, "1", "i1"];
    assert_eq!(call(&mut db, &two).unwrap_err(), "sql_constraint");
    let write = [
        "sql.query",
        "INSERT INTO ksql_atomic (id, v) VALUES (9, 0) RETURNING id",
        "0",
    ];
    assert!(call(&mut db, &write).is_err());
    assert_eq!(rows(&mut db), "i1");
    assert_eq!(call(&mut db, &["sql.commit", "1"]).unwrap(), ["0"]);
    assert_eq!(rows(&mut other), "i1");

    // An inner one that fails loses only its own writes.
    begin(&mut db, "5000").unwrap();
    put(&mut db, "i2").unwrap();
    assert_eq!(begin(&mut db, "5000").unwrap(), ["2"]);
    put(&mut db, "i3").unwrap();
    assert_eq!(
        call(&mut db, &["sql.commit", "1"]).unwrap_err(),
        "invalid_sql"
    );
    assert_eq!(call(&mut db, &["sql.undo", "2"]).unwrap(), ["1", "", ""]);
    begin(&mut db, "5000").unwrap();
    put(&mut db, "i4").unwrap();
    assert_eq!(call(&mut db, &["sql.commit", "2"]).unwrap(), ["1"]);
    call(&mut db, &["sql.commit", "1"]).unwrap();
    assert_eq!(rows(&mut other), "i3");

    // Undone as a whole, and by a run that ended without a word.
    begin(&mut db, "5000").unwrap();
    put(&mut db, "i5").unwrap();
    begin(&mut db, "5000").unwrap();
    put(&mut db, "i6").unwrap();
    call(&mut db, &["sql.commit", "2"]).unwrap();
    assert_eq!(call(&mut db, &["sql.undo", "1"]).unwrap(), ["0", "", ""]);
    // What cannot be undone is refused, and hiding that saves nothing.
    begin(&mut db, "5000").unwrap();
    begin(&mut db, "5000").unwrap();
    put(&mut db, "i5").unwrap();
    assert_eq!(call(&mut db, TABLE).unwrap_err(), "transaction_open");
    assert_eq!(
        call(&mut db, &["sql.commit", "2"]).unwrap_err(),
        "transaction_open"
    );
    let undone = call(&mut db, &["sql.undo", "2"]).unwrap();
    assert_eq!(undone, ["1", "", "sql.migrate"]);
    assert_eq!(
        call(&mut db, &["sql.commit", "1"]).unwrap_err(),
        "transaction_open"
    );
    call(&mut db, &["sql.undo", "1"]).unwrap();
    begin(&mut db, "5000").unwrap();
    begin(&mut db, "5000").unwrap();
    put(&mut db, "i5").unwrap();
    db.done();
    assert!(db.deadline().is_none());
    assert_eq!(rows(&mut db), "i3");
    assert_eq!(rows(&mut other), "i3");

    // Out of time: everything after it says so, and the next one is new.
    begin(&mut db, "200").unwrap();
    begin(&mut db, "200").unwrap();
    put(&mut db, "i5").unwrap();
    sleep(Duration::from_millis(250));
    db.expire();
    assert_eq!(put(&mut db, "i6").unwrap_err(), "transaction_expired");
    assert_eq!(
        call(&mut db, &["sql.commit", "2"]).unwrap_err(),
        "transaction_expired"
    );
    let undone = call(&mut db, &["sql.undo", "2"]).unwrap();
    assert_eq!(undone, ["1", "transaction_expired", ""]);
    assert_eq!(
        call(&mut db, &["sql.commit", "1"]).unwrap_err(),
        "transaction_expired"
    );
    let undone = call(&mut db, &["sql.undo", "1"]).unwrap();
    assert_eq!(undone, ["0", "transaction_expired", ""]);
    assert_eq!(rows(&mut other), "i3");

    // Limits, and words that no program sends.
    for bad in ["", "0", "30001", "-1", "x", "+5"] {
        assert_eq!(begin(&mut db, bad).unwrap_err(), "invalid_sql", "{bad}");
    }
    for depth in 1..=8 {
        assert_eq!(begin(&mut db, "5000").unwrap(), [depth.to_string()]);
    }
    assert_eq!(begin(&mut db, "5000").unwrap_err(), "transaction_depth");
    db.done();
    for word in ["sql.commit", "sql.undo"] {
        assert_eq!(call(&mut db, &[word, "1"]).unwrap_err(), "invalid_sql");
        assert_eq!(call(&mut db, &[word, "0"]).unwrap_err(), "invalid_sql");
    }
    let mut drop = TABLE.to_vec();
    drop[0] = "sql.rollback";
    call(&mut db, &drop).unwrap();
}

#[test]
fn sqlite_one_transaction_over_many_requests() {
    let scratch = Scratch::new("atomic");
    exercise(&scratch.path());
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_one_transaction_over_many_requests() {
    exercise(&std::env::var("KSCRIPT_TEST_POSTGRES").unwrap());
}

/// Two that read the same row and write it. One of them has to run again.
#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_two_that_decide_on_the_same_row() {
    let url = std::env::var("KSCRIPT_TEST_POSTGRES").unwrap();
    let mut one = Storage::open(&url).unwrap();
    let mut two = Storage::open(&url).unwrap();
    call(&mut one, TABLE).unwrap();
    put(&mut one, "i1").unwrap();
    let read = ["sql.query", "SELECT v FROM ksql_atomic WHERE id = 1", "0"];
    let write = [
        "sql.execute",
        "UPDATE ksql_atomic SET v = v + 1 WHERE id = 1",
        "0",
    ];
    begin(&mut one, "5000").unwrap();
    begin(&mut two, "5000").unwrap();
    call(&mut one, &read).unwrap();
    call(&mut two, &read).unwrap();
    call(&mut one, &write).unwrap();
    call(&mut one, &["sql.commit", "1"]).unwrap();
    assert_eq!(call(&mut two, &write).unwrap_err(), "sql_busy");
    // The program caught that and goes on. It still cannot commit.
    assert_eq!(call(&mut two, &read).unwrap_err(), "sql_busy");
    assert_eq!(
        call(&mut two, &["sql.commit", "1"]).unwrap_err(),
        "sql_busy"
    );
    assert_eq!(
        call(&mut two, &["sql.undo", "1"]).unwrap(),
        ["0", "sql_busy", ""]
    );
    assert_eq!(call(&mut two, &read).unwrap()[2], "i1");

    // The server ends a session: nothing of it is kept, and that is said.
    begin(&mut two, "5000").unwrap();
    call(&mut two, &write).unwrap();
    let mut admin = postgres::Client::connect(&url, postgres::NoTls).unwrap();
    admin
        .execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity
             WHERE state = 'idle in transaction' AND datname = current_database()",
            &[],
        )
        .unwrap();
    assert_eq!(call(&mut two, &write).unwrap_err(), "transaction_lost");
    assert_eq!(
        call(&mut two, &["sql.undo", "1"]).unwrap(),
        ["0", "transaction_lost", ""]
    );
    assert_eq!(call(&mut two, &read).unwrap()[2], "i1");
    let mut drop = TABLE.to_vec();
    drop[0] = "sql.rollback";
    call(&mut one, &drop).unwrap();
}
