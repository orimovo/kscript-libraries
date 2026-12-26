//! Views, triggers and full-text tables on SQLite: a migration makes them and
//! nothing else does (09-107).
use super::{INVALID, Scratch, Storage, call};

const BOOKS: &str = "CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT NOT NULL)";
const LOG: &str = "CREATE TABLE added (book INTEGER NOT NULL)";
const VIEW: &str = "CREATE VIEW titles AS SELECT title FROM books";
const TRIGGER: &str = "CREATE TRIGGER books_added AFTER INSERT ON books BEGIN \
    INSERT INTO added (book) VALUES (new.id); \
    INSERT INTO found (rowid, title) VALUES (new.id, new.title); END";
const SEARCH: &str =
    "CREATE VIRTUAL TABLE found USING fts5(title, content='books', content_rowid='id')";
const UP: [&str; 5] = [BOOKS, LOG, VIEW, SEARCH, TRIGGER];
const DOWN: [&str; 5] = [
    "DROP TRIGGER books_added",
    "DROP TABLE found",
    "DROP VIEW titles",
    "DROP TABLE added",
    "DROP TABLE books",
];

fn plan<'a>(op: &'a str, up: &[&'a str], down: &[&'a str]) -> Vec<String> {
    let mut fields = vec![op.to_owned(), "1".into(), up.len().to_string()];
    fields.extend(up.iter().map(|text| text.to_string()));
    fields.push(down.len().to_string());
    fields.extend(down.iter().map(|text| text.to_string()));
    fields
}

fn open(name: &str) -> (Scratch, Storage) {
    let scratch = Scratch::new(name);
    let mut db = Storage::open(&scratch.path()).unwrap();
    db.by_operator();
    (scratch, db)
}

fn rows(db: &mut Storage, text: &str) -> Vec<String> {
    call(db, &["sql.query", text, "0"]).unwrap()
}

#[test]
fn a_migration_makes_a_view_a_trigger_and_a_search_table_and_undoes_them() {
    let (_scratch, mut db) = open("schema-made");
    assert_eq!(db.call(&plan("sql.migrate", &UP, &DOWN)).unwrap(), ["1"]);
    let add = "INSERT INTO books (id, title) VALUES (7, 'The quiet river')";
    assert_eq!(call(&mut db, &["sql.execute", add, "0"]).unwrap(), ["1"]);
    assert_eq!(
        rows(&mut db, "SELECT title FROM titles"),
        ["1", "title", "tThe quiet river"]
    );
    assert_eq!(rows(&mut db, "SELECT book FROM added"), ["1", "book", "i7"]);
    let search = "SELECT rowid AS id, snippet(found, 0, '[', ']', '.', 4) AS part, \
        highlight(found, 0, '[', ']') AS marked FROM found WHERE found MATCH $1 ORDER BY bm25(found), rank";
    let found = call(&mut db, &["sql.query", search, "1", "tquiet"]).unwrap();
    assert_eq!(found[4], "i7", "{found:?}");
    assert_eq!(db.call(&plan("sql.verify", &UP, &DOWN)).unwrap(), ["1"]);
    assert_eq!(db.call(&plan("sql.rollback", &UP, &DOWN)).unwrap(), ["0"]);
}

#[test]
fn a_statement_and_a_query_still_make_none_of_them() {
    let (_scratch, mut db) = open("schema-refused");
    assert_eq!(db.call(&plan("sql.migrate", &UP, &DOWN)).unwrap(), ["1"]);
    let trigger = "CREATE TRIGGER other AFTER DELETE ON books BEGIN DELETE FROM added; END";
    for text in [
        "CREATE VIEW other AS SELECT 1 AS one",
        trigger,
        "CREATE VIRTUAL TABLE other USING fts5(a)",
        "DROP VIEW titles",
        "DROP TRIGGER books_added",
        "DROP TABLE found",
        // The tables that the search keeps for itself.
        "DELETE FROM found_data",
    ] {
        for op in [
            "sql.execute",
            "sql.query",
            "sql.executeReturning",
            "sql.transaction",
        ] {
            let fields: &[&str] = &[op, text, "0"];
            assert!(call(&mut db, fields).is_err(), "{op} {text}");
        }
    }
    // A transaction of the host is not a migration either.
    assert!(call(&mut db, &["sql.begin", "1000"]).is_ok());
    assert!(call(&mut db, &["sql.execute", trigger, "0"]).is_err());
    call(&mut db, &["sql.undo", "1"]).unwrap();
    assert_eq!(db.call(&plan("sql.verify", &UP, &DOWN)).unwrap(), ["1"]);
}

#[test]
fn a_migration_makes_nothing_else() {
    let (_scratch, mut db) = open("schema-limits");
    for text in [
        "CREATE VIRTUAL TABLE other USING fts4(a)",
        "CREATE VIRTUAL TABLE other USING fts5vocab(a, row)",
        "CREATE TEMP VIEW other AS SELECT 1 AS one",
        "CREATE TEMP TRIGGER other AFTER INSERT ON books BEGIN SELECT 1; END",
        // One statement, also when it has a body.
        "CREATE TRIGGER other AFTER INSERT ON books BEGIN SELECT 1; END; DROP TABLE books",
        "CREATE VIEW other AS SELECT 1 AS one; DROP TABLE books",
        "CREATE TABLE other (a INT); DROP TABLE books",
        "CREATE TRIGGER other AFTER INSERT ON books BEGIN ATTACH DATABASE 'x' AS x; END",
        "CREATE TRIGGER other AFTER INSERT ON books BEGIN PRAGMA foreign_keys=OFF; END",
    ] {
        let up = [BOOKS, text];
        let made = db.call(&plan("sql.migrate", &up, &["DROP TABLE books"]));
        assert!(made.is_err(), "{text}");
        // Nothing of the migration stays.
        assert_eq!(
            rows(
                &mut db,
                "SELECT name FROM sqlite_schema WHERE name = 'books'"
            ),
            ["1", "name"],
            "{text}"
        );
    }
}

#[test]
fn a_trigger_loads_no_extension_and_reads_no_file() {
    let (_scratch, mut db) = open("schema-files");
    for (at, call_of) in [
        "load_extension('forbidden')",
        "readfile('/etc/hosts')",
        "writefile('/tmp/kscript-never', 'x')",
    ]
    .into_iter()
    .enumerate()
    {
        let table = format!("CREATE TABLE t{at} (a INT)");
        let trigger =
            format!("CREATE TRIGGER r{at} AFTER INSERT ON t{at} BEGIN SELECT {call_of}; END");
        let drop = format!("DROP TABLE t{at}");
        // It may be refused when it is made. It must be refused when it fires.
        if db
            .call(&plan("sql.migrate", &[&table, &trigger], &[&drop]))
            .is_ok()
        {
            let add = format!("INSERT INTO t{at} VALUES (1)");
            assert!(
                call(&mut db, &["sql.execute", &add, "0"]).is_err(),
                "{call_of}"
            );
            assert_eq!(
                db.call(&plan("sql.rollback", &[&table, &trigger], &[&drop]))
                    .unwrap(),
                ["0"]
            );
        }
    }
}

/// A program sends the same requests as `kscript db`. Only the mark differs.
#[test]
fn a_migration_that_a_program_runs_makes_none_of_them() {
    let scratch = Scratch::new("schema-program");
    let mut db = Storage::open(&scratch.path()).unwrap();
    for text in [
        VIEW,
        SEARCH,
        "CREATE TRIGGER r AFTER INSERT ON books BEGIN SELECT 1; END",
    ] {
        let up = [BOOKS, text];
        let fields = plan("sql.migrate", &up, &["DROP TABLE books"]);
        assert_eq!(db.call(&fields).unwrap_err(), INVALID, "{text}");
        // As `sql.change` of kscript/sql sends it.
        let mut change = vec!["sql.apply", "up", "0", "0", "0", "0"];
        change.extend(fields[1..].iter().map(String::as_str));
        let said = call(&mut db, &change).unwrap();
        assert_eq!(
            (said[0].as_str(), said[3].as_str()),
            ("failed", INVALID),
            "{text}"
        );
    }
    assert_eq!(
        rows(&mut db, "SELECT name FROM sqlite_schema"),
        ["1", "name"]
    );
    // What the operator made, a program neither drops nor undoes.
    db.by_operator();
    assert_eq!(db.call(&plan("sql.migrate", &UP, &DOWN)).unwrap(), ["1"]);
    drop(db);
    let mut db = Storage::open(&scratch.path()).unwrap();
    assert_eq!(
        db.call(&plan("sql.rollback", &UP, &DOWN)).unwrap_err(),
        INVALID
    );
    assert_eq!(db.call(&plan("sql.migrate", &UP, &DOWN)).unwrap(), ["1"]);
}

/// A change that copies a table would drop its triggers, so it stops.
#[test]
fn a_table_with_a_trigger_is_not_copied() {
    let (_scratch, mut db) = open("schema-rebuild");
    let up = [
        BOOKS,
        LOG,
        "CREATE TRIGGER r AFTER INSERT ON books BEGIN INSERT INTO added VALUES (1); END",
    ];
    let copy = [
        "REBUILD",
        "CREATE TABLE copy (id INTEGER PRIMARY KEY, title TEXT)",
        "INSERT INTO copy (id, title) SELECT id, title FROM books",
        "DROP TABLE books",
        "ALTER TABLE \"copy\" RENAME TO \"books\"",
    ];
    let mut fields = plan(
        "sql.migrate",
        &up,
        &["DROP TABLE added", "DROP TABLE books"],
    );
    assert_eq!(db.call(&fields).unwrap(), ["1"]);
    fields.extend(["2".into(), copy.len().to_string()]);
    fields.extend(copy.iter().map(|text| text.to_string()));
    fields.extend(["1".into(), "DROP TABLE books".into()]);
    assert_eq!(db.call(&fields).unwrap_err(), INVALID);
    let made = rows(
        &mut db,
        "SELECT count(*) AS n FROM sqlite_schema WHERE type = 'trigger'",
    );
    assert_eq!(made, ["1", "n", "i1"]);
}

#[test]
fn fresh_starts_again_with_a_view_and_a_search_table() {
    let (_scratch, mut db) = open("schema-fresh");
    let steps = plan("sql.migrate", &UP, &DOWN);
    assert_eq!(db.call(&steps).unwrap(), ["1"]);
    let add = "INSERT INTO books (id, title) VALUES (7, 'The quiet river')";
    call(&mut db, &["sql.execute", add, "0"]).unwrap();
    // Without `take`, the tables that have rows are named and nothing goes.
    let mut fields = vec!["sql.apply", "fresh", "0", "0", "0", "0"];
    fields.extend(steps[1..].iter().map(String::as_str));
    let said = call(&mut db, &fields).unwrap();
    assert_eq!(said[0], "refused", "{said:?}");
    // The tables that the search keeps for itself are not named.
    assert_eq!(said[2..], ["added", "books", "found"]);
    fields[4] = "1";
    assert_eq!(call(&mut db, &fields).unwrap(), ["done", "1"]);
    assert_eq!(
        rows(&mut db, "SELECT count(*) AS n FROM books"),
        ["1", "n", "i0"]
    );
    call(&mut db, &["sql.execute", add, "0"]).unwrap();
    assert_eq!(rows(&mut db, "SELECT book FROM added"), ["1", "book", "i7"]);
}

/// A view that no migration makes, as in an adopted file, stays.
#[test]
fn fresh_keeps_a_view_of_somebody_else() {
    let scratch = Scratch::new("schema-theirs");
    let mut db = Storage::open(&scratch.path()).unwrap();
    db.by_operator();
    let up = [BOOKS];
    let steps = plan("sql.migrate", &up, &["DROP TABLE books"]);
    assert_eq!(db.call(&steps).unwrap(), ["1"]);
    let theirs = rusqlite::Connection::open(scratch.path()).unwrap();
    theirs
        .execute_batch("CREATE VIEW theirs AS SELECT 1 AS one")
        .unwrap();
    let mut fields = vec!["sql.apply", "fresh", "0", "0", "1", "0"];
    fields.extend(steps[1..].iter().map(String::as_str));
    assert_eq!(call(&mut db, &fields).unwrap(), ["done", "1"]);
    assert_eq!(rows(&mut db, "SELECT one FROM theirs"), ["1", "one", "i1"]);
}
