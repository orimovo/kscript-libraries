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
    // A name is the same in any case.
    for on in ["books", "Books"] {
        copy_with_a_trigger_on(on);
    }
}

fn copy_with_a_trigger_on(on: &str) {
    let (_scratch, mut db) = open("schema-rebuild");
    let trigger =
        format!("CREATE TRIGGER r AFTER INSERT ON {on} BEGIN INSERT INTO added VALUES (1); END");
    let up = [BOOKS, LOG, trigger.as_str()];
    let copy = [
        "REBUILD",
        "CREATE TABLE \"_kscript_new\" (id INTEGER PRIMARY KEY, title TEXT)",
        "INSERT INTO \"_kscript_new\" (id, title) SELECT id, title FROM books",
        "DROP TABLE books",
        "ALTER TABLE \"_kscript_new\" RENAME TO \"books\"",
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

/// `from` is one more than the migrations a fresh start runs, and 0 is all of
/// them. The views of all of them go, so that the later ones can make theirs.
#[test]
fn fresh_up_to_a_migration_drops_the_views_of_all() {
    for view in [
        VIEW,
        "CREATE VIEW main.titles AS SELECT title FROM books",
        "CREATE VIEW 'titles' AS SELECT title FROM books",
        "CREATE /* all */ VIEW IF NOT EXISTS \"main\" . [Titles](name) AS SELECT title FROM books",
        "CREATE VIEW -- all\n`titles` AS SELECT title FROM books",
    ] {
        // Run one of the two, and then none.
        for (from, ran) in [("2", "1"), ("1", "0")] {
            let (_scratch, mut db) = open("schema-fresh-part");
            let mut steps = plan("sql.migrate", &[BOOKS], &["DROP TABLE books"]);
            steps.extend(["2", "1", view, "1", "DROP VIEW titles"].map(str::to_owned));
            assert_eq!(db.call(&steps).unwrap(), ["2"], "{view}");
            let mut fields = vec!["sql.apply", "fresh", "0", from, "1", "0"];
            fields.extend(steps[1..].iter().map(String::as_str));
            assert_eq!(call(&mut db, &fields).unwrap(), ["done", ran], "{view}");
            assert_eq!(
                rows(
                    &mut db,
                    "SELECT name FROM sqlite_schema WHERE type = 'view'"
                ),
                ["1", "name"],
                "{view}"
            );
            // The next run makes it again.
            assert_eq!(db.call(&steps).unwrap(), ["2"], "{view}");
        }
    }
}

/// Comparing a file with the migrations runs one statement of each, under the
/// same rules as the file itself.
#[test]
fn a_comparison_keeps_the_rules_of_the_database() {
    let (scratch, mut db) = open("schema-compared");
    let other = format!("{}-other", scratch.path());
    let two = format!(
        "CREATE TRIGGER more AFTER INSERT ON books BEGIN SELECT 1; END; ATTACH '{other}' AS more"
    );
    let module = "CREATE VIRTUAL TABLE more USING fts4(a)";
    for text in [two.as_str(), module] {
        for dry in ["0", "1"] {
            let base = ["sql.change", "baseline", dry, "0", "0", "0"];
            let list = ["1", "2", BOOKS, text, "1", "DROP TABLE books"];
            call(&mut db, &[&base[..], &list].concat()).unwrap_err();
            assert!(!std::path::Path::new(&other).exists(), "{text}");
        }
    }
    // What a migration makes can still be compared.
    let base = ["sql.change", "baseline", "1", "0", "0", "0", "1", "5"];
    let fields = [&base[..], &UP, &["1", "DROP TABLE books"]].concat();
    assert_eq!(call(&mut db, &fields).unwrap()[0], "refused");
}

/// Nothing is made in the database that goes with the connection.
#[test]
fn a_migration_makes_nothing_temporary() {
    for text in [
        "CREATE VIEW temp.more AS SELECT 1 AS one",
        "CREATE VIEW \"TEMP\".more AS SELECT 1 AS one",
        "CREATE TRIGGER temp.more AFTER INSERT ON books BEGIN SELECT 1; END",
        "CREATE TABLE temp.more (id INTEGER)",
        "CREATE VIRTUAL TABLE temp.more USING fts5(a)",
    ] {
        let (_scratch, mut db) = open("schema-temporary");
        let steps = plan("sql.migrate", &[BOOKS, text], &["DROP TABLE books"]);
        assert!(db.call(&steps).is_err(), "{text}");
    }
}

/// PostgreSQL drops a view with the table that it reads. One that reads none is
/// dropped by its name, and one that no migration makes stays.
#[test]
#[ignore = "needs KSCRIPT_TEST_POSTGRES"]
fn fresh_on_postgres_drops_the_views_that_a_migration_makes() {
    let url = std::env::var("KSCRIPT_TEST_POSTGRES").unwrap();
    let mut outside = postgres::Client::connect(&url, postgres::NoTls).unwrap();
    let empty = "DROP SCHEMA public CASCADE; CREATE SCHEMA public";
    outside.batch_execute(empty).unwrap();
    let mut db = Storage::open(&url).unwrap();
    db.by_operator();
    let one = "CREATE VIEW \"One\" AS SELECT 1 AS n";
    let mut steps = plan("sql.migrate", &[BOOKS], &["DROP TABLE books"]);
    steps.extend(["2", "1", one, "1", "DROP VIEW \"One\""].map(str::to_owned));
    assert_eq!(db.call(&steps).unwrap(), ["2"]);
    outside
        .batch_execute("CREATE VIEW theirs AS SELECT 1 AS n")
        .unwrap();
    let mut fields = vec!["sql.apply", "fresh", "0", "2", "1", "0"];
    fields.extend(steps[1..].iter().map(String::as_str));
    assert_eq!(call(&mut db, &fields).unwrap(), ["done", "1"]);
    let left = outside
        .query(
            "SELECT viewname::text FROM pg_views WHERE schemaname = 'public'",
            &[],
        )
        .unwrap();
    let left: Vec<String> = left.iter().map(|row| row.get(0)).collect();
    assert_eq!(left, ["theirs"]);
    assert_eq!(db.call(&steps).unwrap(), ["2"]);
    outside.batch_execute(empty).unwrap();
}

/// A file of another program can call any function in its tables, and can still
/// be compared with the migrations.
#[test]
fn a_comparison_takes_every_function_of_a_table() {
    let (scratch, mut db) = open("schema-functions");
    let table = "CREATE TABLE notes (body TEXT CHECK (json_valid(body) AND instr(body, '{') = 1), \
        title TEXT GENERATED ALWAYS AS (json_extract(body, '$.title')) VIRTUAL)";
    let theirs = rusqlite::Connection::open(scratch.path()).unwrap();
    theirs.execute_batch(table).unwrap();
    let base = ["sql.change", "baseline", "0", "0", "0", "0"];
    let list = ["1", "1", table, "1", "DROP TABLE notes"];
    let fields = [&base[..], &list].concat();
    assert_eq!(call(&mut db, &fields).unwrap(), ["done", "1"]);
}

#[test]
fn only_a_function_that_is_replaced_and_a_trigger_have_bodies() {
    let body = "CREATE OR REPLACE FUNCTION f() RETURNS int LANGUAGE sql AS $$ SELECT 1; $$";
    for text in [body, TRIGGER, &body.to_ascii_lowercase()] {
        assert!(super::super::step(text, &["CREATE"]).is_ok(), "{text}");
    }
    for text in [
        "CREATE FUNCTION f() RETURNS int LANGUAGE sql AS $$ SELECT 1; $$",
        "CREATE OR REPLACE VIEW v AS SELECT 1; DROP TABLE books",
        "CREATE TABLE a (b int); DROP TABLE books",
    ] {
        assert_eq!(
            super::super::step(text, &["CREATE"]),
            Err(INVALID),
            "{text}"
        );
    }
}

#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES pointing at a disposable empty PostgreSQL database"]
fn postgres_takes_a_function_from_the_operator_only() {
    let url = std::env::var("KSCRIPT_TEST_POSTGRES").unwrap();
    let up = [
        "CREATE TABLE step_books (id int PRIMARY KEY, title text NOT NULL, seen int NOT NULL DEFAULT 0)",
        "CREATE OR REPLACE FUNCTION step_seen() RETURNS trigger LANGUAGE plpgsql AS $$ \
            BEGIN NEW.seen := 1; RETURN NEW; END; $$",
        "CREATE TRIGGER step_added BEFORE INSERT ON step_books \
            FOR EACH ROW EXECUTE FUNCTION step_seen()",
    ];
    let down = [
        "DROP TRIGGER step_added ON step_books",
        "DROP FUNCTION step_seen()",
        "DROP TABLE step_books",
    ];
    // Without the mark no function or procedure is made, whatever its body
    // holds and however the words are written.
    let mut unmarked = Storage::open(&url).unwrap();
    for text in [
        "CREATE FUNCTION step_plain() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE FUNCTION step_dollar() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$",
        "CREATE OR REPLACE FUNCTION step_again() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "create /* a /* b */ c */ Function step_comment() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE -- one\n OR\t/**/REPLACE\x0c\n-- two\r FUNCTION step_spaced() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE PROCEDURE step_proc() LANGUAGE sql AS 'SELECT 1'",
    ] {
        assert!(super::super::creates_routine(text), "{text}");
        assert!(
            unmarked
                .call(&plan("sql.migrate", &[text], &["DROP TABLE none"]))
                .is_err(),
            "{text}"
        );
    }
    let left = "SELECT count(*) AS n FROM pg_proc WHERE proname LIKE 'step\\_%'";
    assert_eq!(rows(&mut unmarked, left), ["1", "n", "i0"]);
    // A second statement after the body is refused by the server.
    let two = [
        "CREATE OR REPLACE FUNCTION step_one() RETURNS int LANGUAGE sql AS \
        $$ SELECT 1; $$; CREATE TABLE step_more (a int)",
    ];
    let mut db = Storage::open(&url).unwrap();
    assert!(db.call(&plan("sql.migrate", &up, &down)).is_err());
    db.by_operator();
    assert!(db.call(&plan("sql.migrate", &two, &["SELECT"])).is_err());
    assert!(
        db.call(&plan("sql.migrate", &two, &["DROP TABLE step_more"]))
            .is_err()
    );
    assert_eq!(db.call(&plan("sql.migrate", &up, &down)).unwrap(), ["1"]);
    let add = "INSERT INTO step_books (id, title) VALUES (1, 'a')";
    assert_eq!(call(&mut db, &["sql.execute", add, "0"]).unwrap(), ["1"]);
    assert_eq!(
        rows(&mut db, "SELECT seen FROM step_books"),
        ["1", "seen", "i1"]
    );
    assert_eq!(db.call(&plan("sql.rollback", &up, &down)).unwrap(), ["0"]);
}

#[test]
fn a_routine_is_known_by_its_kind() {
    for text in [
        "CREATE TABLE function (a int)",
        "CREATE VIEW v AS SELECT 'CREATE FUNCTION'",
        "CREATE TRIGGER t BEFORE INSERT ON a FOR EACH ROW EXECUTE FUNCTION f()",
        "CREATE INDEX function ON a (b)",
        "DROP FUNCTION f()",
        "CREATE /* never closed FUNCTION f()",
    ] {
        assert!(!super::super::creates_routine(text), "{text}");
    }
}
