//! Further connections by name. A routed frame carries an operation of its own
//! kind and nothing else, and no transaction reaches a named database.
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
    // A mark for a read is not taken in front of a route.
    let read = [
        "read",
        "sql.on",
        "reports",
        "sql.query",
        "SELECT 1 AS one",
        "0",
    ];
    assert_eq!(ask(&mut services, &read), Err("read_only"));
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

#[test]
fn no_transaction_reaches_a_named_database() {
    let place = Place::new("atomic");
    let mut services = place.services();
    for op in ["sql.begin", "sql.commit", "sql.undo"] {
        let frame = ["sql.on", "reports", op, "5000"];
        assert_eq!(ask(&mut services, &frame), Err("named_transaction"));
    }
    let held = ["held", "sql.on", "reports", "sql.begin", "5000"];
    assert_eq!(ask(&mut services, &held), Err("operation"));
    // While the database of `database` has one open, nothing goes to another.
    ask(&mut services, &["held", "sql.begin", "5000"]).unwrap();
    let write = ["sql.on", "reports", "sql.execute", WRITE, "0"];
    assert_eq!(ask(&mut services, &write), Err("transaction_open"));
    let read = ["sql.on", "reports", "sql.query", "SELECT id FROM made", "0"];
    assert_eq!(ask(&mut services, &read), Err("transaction_open"));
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
