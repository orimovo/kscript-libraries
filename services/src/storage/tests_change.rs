//! `kscript db`: migrations that run, look, undo and refuse, with rows in the
//! tables, and a SQLite file that something else made.
use super::{Scratch, call};
use crate::storage::Storage;

const BOOKS: &str =
    "CREATE TABLE ch_books (id INTEGER PRIMARY KEY, title TEXT NOT NULL, note TEXT)";
const NOTES: &str = "CREATE TABLE ch_notes (id INTEGER PRIMARY KEY, book INTEGER NOT NULL REFERENCES ch_books (id) ON DELETE CASCADE)";
const ONE: &[&str] = &[
    "1",
    "2",
    BOOKS,
    NOTES,
    "2",
    "DROP TABLE ch_notes",
    "DROP TABLE ch_books",
];
const TWO: &[&str] = &[
    "2",
    "1",
    "ALTER TABLE ch_books DROP COLUMN note",
    "1",
    "ALTER TABLE ch_books ADD COLUMN note TEXT",
];
const LOSS: &str = "SELECT 1 AS row FROM ch_books WHERE note IS NOT NULL LIMIT 1";
const FULL: &str = "SELECT 1 AS row FROM ch_books LIMIT 1";

fn join<'a>(parts: &[&[&'a str]]) -> Vec<&'a str> {
    parts.concat()
}

fn rows(db: &mut Storage, table: &str) -> String {
    let text = format!("SELECT count(*) AS n FROM {table}");
    call(db, &["sql.query", &text, "0"]).unwrap()[2].clone()
}

fn put(db: &mut Storage, text: &str) {
    call(db, &["sql.execute", text, "0"]).unwrap();
}

fn exercise(url: &str) {
    let mut db = Storage::open(url).unwrap();
    let both = join(&[ONE, TWO]);
    let status = |db: &mut Storage, plan: &[&str]| {
        call(db, &join(&[&["sql.status"], plan])).unwrap()[1..].to_vec()
    };
    let change = |db: &mut Storage, about: &[&str], plan: &[&str]| {
        call(db, &join(&[&["sql.change"], about, plan]))
    };
    assert_eq!(status(&mut db, &[]), ["local", "new", "0"]);
    assert_eq!(status(&mut db, &both), ["local", "new", "0"]);

    // A look runs everything and keeps nothing.
    assert_eq!(
        change(&mut db, &["up", "1", "0", "0", "0"], &both).unwrap(),
        ["dry", "2"]
    );
    assert_eq!(status(&mut db, &both), ["local", "new", "0"]);
    assert_eq!(
        change(&mut db, &["up", "0", "0", "0", "0"], ONE).unwrap(),
        ["done", "1"]
    );
    assert_eq!(status(&mut db, &both), ["local", "same", "2", "1"]);

    // The second version drops a column that holds something.
    put(
        &mut db,
        "INSERT INTO ch_books (id, title, note) VALUES (1, 'Dune', 'read')",
    );
    put(&mut db, "INSERT INTO ch_notes (id, book) VALUES (1, 1)");
    let careful = ["up", "0", "0", "0", "1", "2", LOSS];
    assert_eq!(
        change(&mut db, &careful, &both).unwrap(),
        ["refused", "2", "1"]
    );
    assert_eq!(rows(&mut db, "ch_books WHERE note = 'read'"), "i1");
    assert_eq!(status(&mut db, &both), ["local", "same", "2", "1"]);
    assert_eq!(
        change(&mut db, &["up", "0", "0", "0", "0"], &both).unwrap(),
        ["done", "2"]
    );
    assert_eq!(rows(&mut db, "ch_books"), "i1");
    assert_eq!(status(&mut db, &both), ["local", "same", "2", "1", "2"]);

    // One version back, with its rows. The column is empty and in another
    // place, and the next change still understands the tables.
    assert_eq!(
        change(&mut db, &["down", "0", "2", "1", "0"], &both).unwrap(),
        ["done", "1"]
    );
    assert_eq!(rows(&mut db, "ch_books WHERE note IS NULL"), "i1");
    assert_eq!(rows(&mut db, "ch_notes"), "i1");
    assert_eq!(status(&mut db, &both), ["local", "same", "2", "1"]);
    assert_eq!(
        change(&mut db, &["up", "0", "0", "0", "0"], &both).unwrap(),
        ["done", "2"]
    );
    let down = ["down", "0", "2", "2", "1", "1", FULL];
    assert_eq!(
        change(&mut db, &down, &both).unwrap(),
        ["refused", "0", "1"]
    );
    assert_eq!(rows(&mut db, "ch_notes"), "i1");
    assert_eq!(
        change(&mut db, &["down", "0", "2", "3", "0"], &both).unwrap_err(),
        "stale_schema"
    );

    // Versions that fail halfway leave the tables and the history alone.
    let wrong = [
        "3",
        "2",
        "CREATE TABLE ch_more (id INTEGER)",
        BOOKS,
        "1",
        "DROP TABLE ch_more",
    ];
    let three = join(&[ONE, TWO, &wrong]);
    assert!(change(&mut db, &["up", "0", "0", "0", "0"], &three).is_err());
    assert_eq!(status(&mut db, &three), ["local", "same", "2", "1", "2"]);

    // A migration that is not the same any more, and one put before others.
    let first = [
        "1",
        "1",
        "CREATE TABLE ch_first (id INTEGER)",
        "1",
        "DROP TABLE ch_first",
    ];
    let mut later = join(&[ONE, TWO]);
    later[0] = "2";
    later[ONE.len()] = "3";
    let moved = join(&[&first, &later]);
    assert_eq!(status(&mut db, &moved), ["local", "same", "2", "2", "3"]);
    assert_eq!(status(&mut db, &first), ["local", "same", "2", "0", "0"]);
    for about in [["up", "0", "0", "0", "0"], ["down", "0", "2", "1", "0"]] {
        assert_eq!(change(&mut db, &about, &moved).unwrap_err(), "stale_schema");
    }

    // Two people undo the last one, and the second one looked too early.
    let undo = ["down", "0", "2", "1", "0"];
    assert_eq!(change(&mut db, &undo, &both).unwrap(), ["done", "1"]);
    assert_eq!(change(&mut db, &undo, &both).unwrap_err(), "stale_schema");
    assert_eq!(
        change(&mut db, &["up", "0", "2", "0", "0"], &both).unwrap_err(),
        "stale_schema"
    );
    assert_eq!(status(&mut db, &both), ["local", "same", "2", "1"]);
    assert_eq!(
        change(&mut db, &["up", "0", "1", "0", "0"], &both).unwrap(),
        ["done", "2"]
    );

    // The databases do not agree about this character.
    let odd = [
        "sql.query",
        "SELECT title FROM ch_books WHERE title = $1",
        "1",
        "tDu\0ne",
    ];
    assert_eq!(call(&mut db, &odd).unwrap_err(), "sql_bind");

    // A fresh start drops tables that point to each other, and says first
    // which of them hold something.
    let refused = change(&mut db, &["fresh", "0", "0", "0", "0"], &both).unwrap();
    assert_eq!(refused, ["refused", "2", "ch_books", "ch_notes"]);
    assert_eq!(rows(&mut db, "ch_notes"), "i1");
    assert_eq!(
        change(&mut db, &["fresh", "0", "0", "1", "0"], &both).unwrap(),
        ["done", "2"]
    );
    assert_eq!(rows(&mut db, "ch_books"), "i0");
    // Empty tables need no yes.
    assert_eq!(
        change(&mut db, &["fresh", "0", "0", "0", "0"], &both).unwrap(),
        ["done", "2"]
    );
    assert_eq!(
        change(&mut db, &["down", "0", "2", "2", "0"], &both).unwrap(),
        ["done", "0"]
    );
    assert_eq!(status(&mut db, &both), ["local", "same", "0"]);
}

// `sql.apply` says which statement of which version stopped a change, and
// nothing of it is kept. `sql.change` keeps answering with the code alone.
fn stops(url: &str) {
    let mut db = Storage::open(url).unwrap();
    let bad: &[&str] = &[
        "2",
        "2",
        "CREATE TABLE ch_more (id INTEGER PRIMARY KEY)",
        "ALTER TABLE ch_books DROP COLUMN absent",
        "1",
        "DROP TABLE ch_missing",
    ];
    let change = |db: &mut Storage, op: &str, about: &[&str], plan: &[&str]| {
        call(db, &join(&[&[op], about, plan]))
    };
    let up = ["up", "0", "0", "0", "0"];
    let both = join(&[ONE, bad]);
    let failed = ["failed", "2", "2", "sql_no_column"];
    assert_eq!(
        change(&mut db, "sql.apply", &up, ONE).unwrap(),
        ["done", "1"]
    );
    assert_eq!(change(&mut db, "sql.apply", &up, &both).unwrap(), failed);
    assert_eq!(
        change(&mut db, "sql.apply", &["up", "1", "0", "0", "0"], &both).unwrap(),
        failed
    );
    assert_eq!(
        change(&mut db, "sql.change", &up, &both).unwrap_err(),
        "sql_no_column"
    );
    // The table of the first statement went with the rest.
    let more = ["sql.query", "SELECT id FROM ch_more", "0"];
    assert_eq!(call(&mut db, &more).unwrap_err(), "sql_no_table");
    assert_eq!(
        change(&mut db, "sql.apply", &up, ONE).unwrap(),
        ["done", "1"]
    );

    // The way back stops the same way.
    let back: &[&str] = &[
        "2",
        "1",
        "CREATE TABLE ch_more (id INTEGER PRIMARY KEY)",
        "1",
        "DROP TABLE ch_missing",
    ];
    let plan = join(&[ONE, back]);
    assert_eq!(
        change(&mut db, "sql.apply", &up, &plan).unwrap(),
        ["done", "2"]
    );
    let down = ["down", "0", "2", "1", "0"];
    assert_eq!(
        change(&mut db, "sql.apply", &down, &plan).unwrap(),
        ["failed", "2", "1", "sql_no_table"]
    );
    assert_eq!(
        change(&mut db, "sql.apply", &up, &plan).unwrap(),
        ["done", "2"]
    );
}

#[test]
fn a_person_changes_the_tables_on_sqlite() {
    let scratch = Scratch::new("change");
    exercise(&scratch.path());
}

#[test]
fn a_stopped_change_says_where_on_sqlite() {
    let scratch = Scratch::new("stops");
    stops(&scratch.path());
}

#[test]
#[ignore = "needs KSCRIPT_TEST_POSTGRES"]
fn a_person_changes_the_tables_on_postgres() {
    let url = std::env::var("KSCRIPT_TEST_POSTGRES").unwrap();
    let mut outside = postgres::Client::connect(&url, postgres::NoTls).unwrap();
    let empty = "DROP SCHEMA public CASCADE; CREATE SCHEMA public";
    outside.batch_execute(empty).unwrap();
    exercise(&url);
    outside.batch_execute(empty).unwrap();
    stops(&url);
    outside.batch_execute(empty).unwrap();
}

const NEW: &str = "CREATE TABLE \"_kscript_new\" (id INTEGER PRIMARY KEY, title TEXT NOT NULL, note TEXT NOT NULL DEFAULT '')";
const COPY: &str = "INSERT INTO \"_kscript_new\" (id, title, note) SELECT id, title, coalesce(note, '') FROM ch_books";
const REBUILT: &[&str] = &[
    "2",
    "5",
    "REBUILD",
    NEW,
    COPY,
    "DROP TABLE ch_books",
    "ALTER TABLE \"_kscript_new\" RENAME TO \"ch_books\"",
    "1",
    "UPDATE ch_books SET id = id WHERE 1 = 0",
];

#[test]
fn a_rebuilt_table_keeps_the_rows_that_point_to_it() {
    let scratch = Scratch::new("rebuild");
    let mut db = Storage::open(&scratch.path()).unwrap();
    let up = ["sql.change", "up", "0", "0", "0", "0"];
    call(&mut db, &join(&[&up, ONE])).unwrap();
    put(
        &mut db,
        "INSERT INTO ch_books (id, title) VALUES (1, 'Dune')",
    );
    put(&mut db, "INSERT INTO ch_notes (id, book) VALUES (1, 1)");
    let plan = join(&[ONE, REBUILT]);
    assert_eq!(call(&mut db, &join(&[&up, &plan])).unwrap(), ["done", "2"]);
    assert_eq!(rows(&mut db, "ch_books WHERE note = ''"), "i1");
    assert_eq!(rows(&mut db, "ch_notes"), "i1");
    // The keys count again, also after a change that failed.
    let orphan = [
        "sql.execute",
        "INSERT INTO ch_notes (id, book) VALUES (2, 9)",
        "0",
    ];
    assert_eq!(call(&mut db, &orphan).unwrap_err(), "sql_constraint");
    let empty = format!("{COPY} WHERE id <> 1");
    let lost = [
        "3",
        "5",
        "REBUILD",
        NEW,
        &empty,
        REBUILT[5],
        REBUILT[6],
        "1",
        "UPDATE ch_books SET id = id WHERE 1 = 0",
    ];
    let broken = join(&[&up, &plan, &lost]);
    assert_eq!(call(&mut db, &broken).unwrap_err(), "sql_reference");
    assert_eq!(rows(&mut db, "ch_books"), "i1");
    // A copy that never gets its name.
    let half = join(&[
        &up,
        &plan,
        &["3", "1", "REBUILD", "1", "DROP TABLE ch_books"],
    ]);
    assert_eq!(call(&mut db, &half).unwrap_err(), "invalid_sql");
    assert_eq!(call(&mut db, &orphan).unwrap_err(), "sql_constraint");
    // `sql.migrate` of a program runs the same plan.
    assert_eq!(
        call(&mut db, &join(&[&["sql.migrate"], &plan])).unwrap(),
        ["2"]
    );
}

#[test]
fn a_rebuilt_table_keeps_what_a_statement_made() {
    let scratch = Scratch::new("rebuild_kept");
    let path = scratch.path();
    let mut db = Storage::open(&path).unwrap();
    let up = ["sql.change", "up", "0", "0", "0", "0"];
    let own = [
        "2",
        "2",
        "CREATE UNIQUE INDEX one_title ON ch_books (title) WHERE id > 5",
        "ALTER TABLE ch_books ADD COLUMN extra TEXT",
        "1",
        "DROP INDEX one_title",
    ];
    let begun = join(&[ONE, &own]);
    call(&mut db, &join(&[&up, &begun])).unwrap();
    put(
        &mut db,
        "INSERT INTO ch_books (id, title, extra) VALUES (1, 'Dune', 'mine')",
    );
    let kept = "SELECT sql FROM sqlite_schema WHERE name = 'one_title'";
    let outside = rusqlite::Connection::open(&path).unwrap();
    let index = || {
        outside
            .query_row(kept, [], |row| row.get::<_, String>(0))
            .unwrap()
    };
    let before = index();

    // Nobody said that this column goes.
    let copy = |word: &'static str| {
        let steps = [
            "3",
            "5",
            word,
            NEW,
            COPY,
            REBUILT[5],
            REBUILT[6],
            "1",
            "DROP TABLE ch_notes",
        ];
        join(&[&up, &begun, &steps])
    };
    assert_eq!(call(&mut db, &copy("REBUILD")).unwrap_err(), "sql_column");
    assert_eq!(
        call(&mut db, &copy("REBUILD note")).unwrap_err(),
        "sql_column"
    );
    assert_eq!(rows(&mut db, "ch_books WHERE extra = 'mine'"), "i1");
    assert_eq!(
        call(&mut db, &copy("REBUILD extra")).unwrap(),
        ["done", "3"]
    );
    assert_eq!(index(), before);
    assert_eq!(rows(&mut db, "ch_books"), "i1");
}

#[test]
fn a_dropped_table_takes_no_rows_of_another_one() {
    let scratch = Scratch::new("drop_parent");
    let mut db = Storage::open(&scratch.path()).unwrap();
    let up = ["sql.change", "up", "0", "0", "0", "0"];
    call(&mut db, &join(&[&up, ONE])).unwrap();
    put(
        &mut db,
        "INSERT INTO ch_books (id, title) VALUES (1, 'Dune'), (2, 'Emma')",
    );
    put(
        &mut db,
        "INSERT INTO ch_notes (id, book) VALUES (1, 1), (2, 2)",
    );
    let parent = ["2", "1", "DROP TABLE ch_books", "1", BOOKS];
    assert_eq!(
        call(&mut db, &join(&[&up, ONE, &parent])).unwrap_err(),
        "sql_reference"
    );
    assert_eq!(rows(&mut db, "ch_notes"), "i2");
    assert_eq!(rows(&mut db, "ch_books"), "i2");

    // A row that a statement deletes takes its own rows along, also when a
    // migration of before made a copy of a table.
    let plan = join(&[ONE, REBUILT]);
    call(&mut db, &join(&[&up, &plan])).unwrap();
    let delete = [
        "3",
        "1",
        "DELETE FROM ch_books WHERE id = 1",
        "1",
        "DELETE FROM ch_books WHERE id = 1",
    ];
    let plan = join(&[&plan, &delete]);
    assert_eq!(call(&mut db, &join(&[&up, &plan])).unwrap(), ["done", "3"]);
    assert_eq!(rows(&mut db, "ch_notes"), "i1");
    // In any order when both go.
    let both = [
        "4",
        "2",
        "DROP TABLE ch_books",
        "DROP TABLE ch_notes",
        "1",
        BOOKS,
    ];
    assert_eq!(
        call(&mut db, &join(&[&up, &plan, &both])).unwrap(),
        ["done", "4"]
    );
}

#[test]
fn a_name_without_a_column_is_never_a_text() {
    let scratch = Scratch::new("quotes");
    let mut db = Storage::open(&scratch.path()).unwrap();
    // A migration of before may rely on it.
    let old = [
        "2",
        "1",
        "INSERT INTO ch_books (id, title) VALUES (1, \"Dune\")",
        "1",
        "DELETE FROM ch_books",
    ];
    call(&mut db, &join(&[&["sql.migrate"], ONE, &old])).unwrap();
    assert_eq!(rows(&mut db, "ch_books WHERE \"title\" = 'Dune'"), "i1");
    for text in [
        "SELECT count(*) AS n FROM ch_books WHERE \"gone\" = 'gone'",
        "DELETE FROM ch_books WHERE \"gone\" = 'gone'",
        "UPDATE ch_books SET title = 'x' WHERE \"gone\" <> ''",
    ] {
        let op = if text.starts_with('S') {
            "sql.query"
        } else {
            "sql.execute"
        };
        assert_eq!(
            call(&mut db, &[op, text, "0"]).unwrap_err(),
            "sql_no_column",
            "{text}"
        );
    }
    assert_eq!(rows(&mut db, "ch_books"), "i1");
}

const OLD: &str = "
    CREATE TABLE \"users\" (\"id\" INTEGER PRIMARY KEY AUTOINCREMENT, \"email\" TEXT NOT NULL COLLATE NOCASE, \"admin\" INTEGER DEFAULT 0 NOT NULL);
    CREATE UNIQUE INDEX \"ux_users_email\" ON \"users\" (\"email\");
    CREATE TABLE \"posts\" (\"id\" TEXT PRIMARY KEY, \"user_id\" INTEGER NOT NULL,
        CONSTRAINT \"fk_posts_user_id\" FOREIGN KEY (\"user_id\") REFERENCES \"users\" (\"id\") ON DELETE CASCADE);
    CREATE TABLE kscript_migrations (name TEXT PRIMARY KEY, batch INTEGER);
    CREATE VIEW mails AS SELECT email FROM users;
    INSERT INTO users (email) VALUES ('ada@example.com'), ('Joan@example.com');
    INSERT INTO posts VALUES ('a', 1);";

fn old(scratch: &Scratch, sql: &str) -> (String, rusqlite::Connection) {
    let path = scratch.path();
    let db = rusqlite::Connection::open(&path).unwrap();
    db.execute_batch(sql).unwrap();
    mode(&path, 0o600);
    (path, db)
}

#[cfg(unix)]
fn mode(path: &str, mode: u32) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
}

#[cfg(not(unix))]
fn mode(_: &str, _: u32) {}

#[test]
fn a_file_with_tables_opens_only_after_somebody_adopts_it() {
    let scratch = Scratch::new("adopt");
    let (path, outside) = old(&scratch, OLD);
    let dump = |db: &rusqlite::Connection| {
        let mut all = db
            .prepare("SELECT name || coalesce(sql, '') FROM sqlite_schema UNION ALL SELECT email FROM users UNION ALL SELECT id || user_id FROM posts")
            .unwrap();
        let rows = all.query_map([], |row| row.get::<_, String>(0)).unwrap();
        rows.collect::<Result<Vec<_>, _>>().unwrap()
    };
    let before = dump(&outside);
    let mut db = Storage::open(&path).unwrap();
    let mut other = Storage::open(&path).unwrap();
    let look = ["sql.query", "SELECT email FROM users", "0"];
    for fields in [
        &look[..],
        &["sql.describe"],
        &["sql.status"],
        &["sql.begin", "10"],
    ] {
        assert_eq!(call(&mut db, fields).unwrap_err(), "not_adopted");
    }
    for name in ["", "../x", ".x", "a/b"] {
        assert_eq!(
            call(&mut db, &["sql.adopt", name]).unwrap_err(),
            "invalid_sql"
        );
    }
    let first = ["sql.change", "up", "0", "0", "0", "0"];
    assert_eq!(
        call(&mut db, &join(&[&first, ONE])).unwrap_err(),
        "not_adopted"
    );
    #[cfg(unix)]
    {
        mode(&path, 0o644);
        assert_eq!(call(&mut db, &look).unwrap_err(), "file_mode");
        assert_eq!(
            call(&mut db, &["sql.adopt", "copy.db"]).unwrap_err(),
            "file_mode"
        );
        mode(&path, 0o600);
    }

    call(&mut db, &["sql.adopt", "copy.db"]).unwrap();
    assert_eq!(dump(&outside), before);
    let copy = scratch.0.join("fixture.db.copy.db");
    assert_eq!(dump(&rusqlite::Connection::open(&copy).unwrap()), before);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let meta = std::fs::metadata(&copy).unwrap();
        assert_eq!(meta.permissions().mode() & 0o777, 0o600);
    }
    // The other worker sees it too, and nobody adopts it twice.
    assert_eq!(call(&mut other, &look).unwrap()[2], "tada@example.com");
    assert_eq!(
        call(&mut db, &["sql.adopt", "more.db"]).unwrap_err(),
        "adopted"
    );
    assert_eq!(
        call(&mut db, &["sql.status"]).unwrap(),
        ["sqlite", "local", "new", "3"]
    );

    // The first migration describes tables that are there.
    let described = call(&mut db, &["sql.describe"]).unwrap();
    assert!(described.contains(&"tux_users_email".into()));
    let made: Vec<&str> = OLD.split(';').take(3).map(str::trim).collect();
    let history =
        "CREATE TABLE \"kscript_migrations\" (\"name\" VARCHAR(255) PRIMARY KEY, \"batch\" BIGINT)";
    let base = ["sql.change", "baseline", "0", "0", "0", "0"];
    let plan = |third| {
        let list = [
            "1",
            "4",
            made[0],
            made[1],
            third,
            history,
            "1",
            "DROP TABLE posts",
        ];
        [&base[..], &list].concat()
    };
    let wrong = plan("CREATE TABLE posts (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL)");
    assert_eq!(call(&mut db, &wrong).unwrap(), ["refused", "1", "posts"]);
    let good = plan(made[2]);
    assert_eq!(call(&mut db, &good).unwrap(), ["done", "1"]);
    assert_eq!(call(&mut db, &good).unwrap_err(), "stale_schema");
    let status = [&["sql.status"], &good[6..]].concat();
    let status = call(&mut db, &status).unwrap();
    assert_eq!(status[2..], ["same", "3", "1"]);
    // And the next one runs.
    let more = [
        "2",
        "1",
        "ALTER TABLE users ADD COLUMN name TEXT",
        "1",
        "ALTER TABLE users DROP COLUMN name",
    ];
    let next = [&first[..], &good[6..], &more].concat();
    assert_eq!(call(&mut db, &next).unwrap(), ["done", "2"]);
    assert_eq!(rows(&mut db, "posts"), "i1");
    // A view that reads the table does not stop a copy of it.
    let copy = [
        "3",
        "5",
        "REBUILD name",
        "CREATE TABLE \"_kscript_new\" (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT, admin INTEGER)",
        "INSERT INTO \"_kscript_new\" SELECT id, email, admin FROM users",
        "DROP TABLE users",
        "ALTER TABLE \"_kscript_new\" RENAME TO \"users\"",
        "1",
        "DROP TABLE posts",
    ];
    let last = [&next[..], &copy].concat();
    assert_eq!(call(&mut db, &last).unwrap(), ["done", "3"]);
    assert_eq!(rows(&mut db, "mails"), "i2");
    assert_eq!(rows(&mut db, "posts"), "i1");
}

#[test]
fn a_file_that_is_damaged_or_of_another_program_is_left_alone() {
    let broken = "CREATE TABLE a (id INTEGER PRIMARY KEY); CREATE TABLE b (a INTEGER REFERENCES a (id)); INSERT INTO b VALUES (1);";
    for (sql, code) in [
        (broken, "sql_constraint"),
        ("PRAGMA application_id = 7; CREATE TABLE a (id INTEGER)", ""),
    ] {
        let scratch = Scratch::new("refuse");
        let (path, _) = old(&scratch, &format!("PRAGMA foreign_keys = OFF; {sql}"));
        let Ok(mut db) = Storage::open(&path) else {
            assert_eq!(code, "");
            continue;
        };
        assert_eq!(call(&mut db, &["sql.adopt", "copy.db"]).unwrap_err(), code);
        assert!(!scratch.0.join("fixture.db.copy.db").exists());
    }
    let scratch = Scratch::new("again");
    let (path, _) = old(&scratch, OLD);
    std::fs::write(scratch.0.join("fixture.db.copy.db"), "mine").unwrap();
    let mut db = Storage::open(&path).unwrap();
    assert_eq!(
        call(&mut db, &["sql.adopt", "copy.db"]).unwrap_err(),
        "copy_exists"
    );
    assert_eq!(
        std::fs::read(scratch.0.join("fixture.db.copy.db")).unwrap(),
        b"mine"
    );
    assert_eq!(call(&mut db, &["sql.status"]).unwrap_err(), "not_adopted");
}
