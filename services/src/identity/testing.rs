//! The identity tests run on a file. With
//! `KSCRIPT_TEST_IDENTITY=postgresql://…`, a disposable database, they run on
//! a server, each store in a schema of its own.
use super::{Place, db::Db, digest, token};
use rusqlite::Connection;
use std::path::Path;

pub(crate) fn server() -> Option<String> {
    std::env::var("KSCRIPT_TEST_IDENTITY").ok()
}

/// Where the store that a test calls `path` is.
pub(crate) fn place(path: &str) -> Place {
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
