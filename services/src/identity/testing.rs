//! The identity tests run on a file. With
//! `KSCRIPT_TEST_IDENTITY=postgresql://…`, a disposable database, they run on
//! a server, each store in a schema of its own. With
//! `KSCRIPT_TEST_SESSIONS=redis` under `tests/redis_server.py` the sessions
//! are in Redis.
use super::{Place, db::Db, digest, token};
use crate::redis::Value;
use rusqlite::Connection;
use std::path::Path;

pub(crate) fn server() -> Option<String> {
    std::env::var("KSCRIPT_TEST_IDENTITY").ok()
}

/// Where the store that a test calls `path` is.
pub(crate) fn place(path: &str) -> Place {
    let mut place = store(path);
    if sessions() && Path::new(path).is_absolute() {
        place.sessions = std::env::var("KSCRIPT_TEST_REDIS").ok();
        place.name = Some(digest(path)[..24].to_owned());
    }
    place
}

/// Whether sessions are in Redis, so that no row of the store holds one.
pub(crate) fn sessions() -> bool {
    std::env::var("KSCRIPT_TEST_SESSIONS").is_ok()
}

fn store(path: &str) -> Place {
    // A relative path and another file stay what they are, for the refusals.
    match server() {
        Some(url) if Path::new(path).is_absolute() && !path.starts_with("postgres") => Place {
            url,
            name: Some(digest(path)[..24].to_owned()),
            ..Place::default()
        },
        _ => Place {
            url: path.to_owned(),
            ..Place::default()
        },
    }
}

/// Another program's look into the store.
pub(crate) fn raw(path: impl AsRef<Path>) -> Db {
    let place = place(path.as_ref().to_str().unwrap());
    if place.on_server() {
        return Db::server(&place.server()).unwrap();
    }
    let file = Connection::open(path).unwrap();
    file.busy_timeout(super::BUSY).unwrap();
    file.into()
}

/// An empty store without its tables of accounts.
pub(crate) fn blank() -> Db {
    let name = token().unwrap();
    match server() {
        Some(_) => raw(Path::new("/").join(name)),
        None => Connection::open_in_memory().unwrap().into(),
    }
}

/// Another program's look into Redis, with every right.
pub(crate) fn redis(path: impl AsRef<Path>, command: &[&str]) -> Value {
    let url = std::env::var("KSCRIPT_TEST_REDIS_ADMIN").unwrap();
    let place = crate::redis::Place {
        url: &url,
        ca: None,
        private: false,
    };
    let mut server = crate::redis::Redis::new(place).unwrap();
    let base = format!(
        "{{kscript_sessions_{}}}:",
        &digest(path.as_ref().to_str().unwrap())[..24]
    );
    // The second word is a key of this store, but for a script, which gets it whole.
    let key = command
        .get(1)
        .filter(|_| command[0] != "EVAL")
        .map(|key| format!("{base}{key}"));
    let mut parts: Vec<&[u8]> = command.iter().map(|word| word.as_bytes()).collect();
    if let Some(key) = &key {
        parts[1] = key.as_bytes();
    }
    server.begin();
    server.ask(&parts).unwrap()
}

pub(crate) fn texts(value: Value) -> Vec<String> {
    let Value::List(all) = value else {
        return Vec::new();
    };
    let text = |value| match value {
        Value::Text(text) => String::from_utf8(text).unwrap(),
        _ => String::new(),
    };
    all.into_iter().map(text).collect()
}

/// The sessions of one kind, under their names without the common start.
pub(crate) fn keys(path: impl AsRef<Path>, pattern: &str) -> Vec<String> {
    let found = texts(redis(path, &["KEYS", pattern]));
    let short = |key: String| key.split_once("}:").unwrap().1.to_owned();
    found.into_iter().map(short).collect()
}

/// What a count of session rows is when they are in Redis.
pub(crate) fn count(path: impl AsRef<Path>, what: &str) -> Option<i64> {
    let path = path.as_ref();
    if !sessions() {
        return None;
    }
    let user = |key: &String| match redis(path, &["HGET", key, "user"]) {
        Value::Text(text) => String::from_utf8(text).ok(),
        _ => None,
    };
    let browsers = || keys(path, "b:*");
    let found = match what {
        "browsers" => browsers().len(),
        "browsers WHERE user_id IS NOT NULL" => browsers().iter().filter_map(user).count(),
        "browsers WHERE user_id=2" => browsers()
            .iter()
            .filter(|key| user(key).as_deref() == Some("2"))
            .count(),
        "sessions" => keys(path, "t:*").len(),
        "session_values" => browsers()
            .iter()
            .flat_map(|key| texts(redis(path, &["HKEYS", key])))
            .filter(|field| field.starts_with("v:"))
            .count(),
        _ => return None,
    };
    Some(found as i64)
}
