//! Further connections by name. A routed frame carries an operation of its own
//! kind and nothing else, and a transaction is in one database only.
use crate::{Config, Services};
use std::path::PathBuf;

struct Place(PathBuf);

impl Place {
    fn new(name: &str) -> Self {
        // The physical root: SQLite follows no links.
        let root = std::env::temp_dir().canonicalize().unwrap();
        let dir = root.join(format!("knamed-{name}-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    fn file(&self, name: &str) -> String {
        self.0.join(name).to_str().unwrap().to_owned()
    }

    fn services(&self) -> Services {
        let mut services = open(serde_json::json!({
            "database": self.file("main.db"),
            "databases": {"reports": self.file("reports.db")},
            "redisNamed": {"stats": "redis://127.0.0.1:1"},
            "jobsNamed": {"slow": self.file("slow.db")},
        }))
        .unwrap();
        // The table `made` in the database of `database` and in `reports`.
        let made = ["sql.migrate", "1", "1", MADE, "1", "DROP TABLE made"];
        ask(&mut services, &made).unwrap();
        ask(&mut services, &[&["sql.on", "reports"][..], &made].concat()).unwrap();
        services
    }
}

impl Drop for Place {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn open(settings: serde_json::Value) -> Result<Services, &'static str> {
    Services::open(serde_json::from_value::<Config>(settings).map_err(|_| "configuration")?)
}

fn ask(services: &mut Services, fields: &[&str]) -> Result<Vec<String>, &'static str> {
    let fields: Vec<String> = fields.iter().map(|field| (*field).to_owned()).collect();
    services.call(&fields, None)
}

const MADE: &str = "CREATE TABLE made(id INTEGER)";
const WRITE: &str = "INSERT INTO made(id) VALUES (1)";

/// How many rows each database has, the one of `database` first.
fn rows(place: &Place) -> [i64; 2] {
    ["main.db", "reports.db"].map(|database| {
        let db = rusqlite::Connection::open(place.file(database)).unwrap();
        db.query_row("SELECT count(*) FROM made", [], |row| row.get(0))
            .unwrap()
    })
}

#[test]
fn a_routed_frame_reaches_only_its_own_kind() {
    let place = Place::new("kinds");
    let mut services = place.services();
    let refused: [&[&str]; 8] = [
        &["redis.on", "stats", "sql.execute", WRITE, "0"],
        &["queue.on", "slow", "sql.execute", WRITE, "0"],
        &[
            "redis.on",
            "stats",
            "sql.on",
            "reports",
            "sql.execute",
            WRITE,
            "0",
        ],
        &["queue.on", "slow", "queue.on", "slow", "queue.now"],
        &["sql.on", "reports", "redis.ping"],
        &[
            "sql.on",
            "reports",
            "sql.on",
            "reports",
            "sql.execute",
            WRITE,
            "0",
        ],
        &["sql.on", "reports"],
        &["shared.on", "stats", "shared.get", "a"],
    ];
    for frame in refused {
        assert!(ask(&mut services, frame).is_err(), "{frame:?}");
    }
    assert_eq!(rows(&place), [0, 0]);
    // A mark for a read is taken only in front of a named database's query.
    let read = [
        "read",
        "sql.on",
        "reports",
        "sql.query",
        "SELECT 1 AS one",
        "0",
    ];
    assert!(ask(&mut services, &read).is_ok());
    for frame in [
        &["read", "sql.on", "reports", "sql.execute", WRITE, "0"][..],
        &["read", "sql.on", "reports", "sql.begin", "5000"],
        &["read", "redis.on", "stats", "sql.query", "SELECT 1", "0"],
    ] {
        assert_eq!(ask(&mut services, frame), Err("read_only"), "{frame:?}");
    }
    assert_eq!(rows(&place), [0, 0]);
}

#[test]
fn a_named_database_is_its_own() {
    let place = Place::new("own");
    let mut services = place.services();
    ask(
        &mut services,
        &["sql.on", "reports", "sql.execute", WRITE, "0"],
    )
    .unwrap();
    assert_eq!(rows(&place), [0, 1]);
    let count = ["sql.query", "SELECT count(*) AS n FROM made", "0"];
    assert_eq!(ask(&mut services, &count).unwrap().last().unwrap(), "i0");
    for [route, op] in [
        ["sql.on", "sql.query"],
        ["redis.on", "redis.ping"],
        ["queue.on", "queue.now"],
    ] {
        let frame = [route, "other", op];
        assert_eq!(
            ask(&mut services, &frame),
            Err("no_connection"),
            "{frame:?}"
        );
    }
    ask(&mut services, &["queue.on", "slow", "queue.now"]).unwrap();
}

const BEGIN: [&str; 5] = ["held", "sql.on", "reports", "sql.begin", "5000"];

fn on(services: &mut Services, fields: &[&str]) -> Result<Vec<String>, &'static str> {
    ask(services, &[&["sql.on", "reports"][..], fields].concat())
}

#[test]
fn a_named_database_holds_a_transaction_of_its_own() {
    let place = Place::new("atomic");
    let mut services = place.services();
    // Only a host that says `done` may have one.
    let bare = ["sql.on", "reports", "sql.begin", "5000"];
    assert_eq!(ask(&mut services, &bare), Err("host_version"));
    for commit in [true, false] {
        let level = ask(&mut services, &BEGIN).unwrap().remove(0);
        on(&mut services, &["sql.execute", WRITE, "0"]).unwrap();
        match commit {
            true => on(&mut services, &["sql.commit", &level]).unwrap(),
            false => on(&mut services, &["sql.undo", &level]).unwrap(),
        };
        assert_eq!(rows(&place), [0, 1]);
    }
    // What the run or request left open is rolled back when it ends.
    ask(&mut services, &BEGIN).unwrap();
    on(&mut services, &["sql.execute", WRITE, "0"]).unwrap();
    ask(&mut services, &["done"]).unwrap();
    assert_eq!(rows(&place), [0, 1]);
}

#[test]
fn a_transaction_stays_in_one_database() {
    let place = Place::new("mixed");
    let mut services = place.services();
    let write = ["sql.on", "reports", "sql.execute", WRITE, "0"];
    let read = ["sql.query", "SELECT id FROM made", "0"];
    let count = ["sql.on", "other", "sql.query", "SELECT 1", "0"];
    // While the database of `database` has one open, nothing goes to another.
    let level = ask(&mut services, &["held", "sql.begin", "5000"]).unwrap().remove(0);
    for frame in [&write[..], &count, &BEGIN, &["sql.on", "reports", "sql.commit", "1"]] {
        assert_eq!(ask(&mut services, frame), Err("transaction_open"), "{frame:?}");
    }
    // Nothing of it is saved, and the answer names the call.
    ask(&mut services, &["sql.execute", WRITE, "0"]).unwrap();
    ask(&mut services, &["sql.commit", &level]).unwrap_err();
    let undone = ask(&mut services, &["sql.undo", &level]).unwrap();
    assert_eq!(undone[2], "sql.on");
    // While a named one has it open, nothing goes to the first or elsewhere.
    ask(&mut services, &BEGIN).unwrap();
    for frame in [
        &read[..],
        &["sql.execute", WRITE, "0"],
        &["held", "sql.begin", "5000"],
        &["sql.commit", "1"],
        &count,
        &["queue.on", "slow", "queue.now"],
    ] {
        assert_eq!(ask(&mut services, frame), Err("transaction_open"), "{frame:?}");
    }
    ask(&mut services, &["sql.sent"]).unwrap();
    ask(&mut services, &["done"]).unwrap();
    assert_eq!(rows(&place), [0, 0]);
}

#[test]
fn names_and_files_are_checked_at_the_start() {
    let place = Place::new("start");
    let same = place.file("same.db");
    for settings in [
        serde_json::json!({"database": same, "databases": {"reports": same}}),
        serde_json::json!({"databases": {"a": same, "b": same}}),
        serde_json::json!({"jobs": same, "databases": {"reports": same}}),
        serde_json::json!({"database": same, "jobsNamed": {"slow": same}}),
        serde_json::json!({"databases": {"Not A Name": same}}),
        serde_json::json!({"databases": {"": same}}),
        serde_json::json!({"databases": ["x"]}),
    ] {
        assert!(open(settings.clone()).is_err(), "{settings}");
    }
    // One database behind two spellings of its URL, refused before any connection.
    let short = "postgresql://app@127.0.0.1/shop";
    let long = "postgresql://app@127.0.0.1:5432/shop";
    for settings in [
        serde_json::json!({"database": short, "databases": {"reports": long}}),
        serde_json::json!({"databases": {"a": short, "b": long}}),
        serde_json::json!({"jobs": short, "jobsNamed": {"slow": long}}),
        serde_json::json!({"jobsNamed": {"a": short, "b": long}}),
    ] {
        assert_eq!(
            open(settings.clone()).err(),
            Some("configuration"),
            "{settings}"
        );
    }
}
