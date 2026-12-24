//! Empty stores for tests. SQLite is always there. Name a disposable
//! PostgreSQL database to check that one too:
//!   KSCRIPT_TEST_POSTGRES=postgresql://… cargo test --locked
//! and with KSCRIPT_TEST_POSTGRES_CA the authority to reach it over TLS.
use crate::{identity::token, storage::pg::Target};
use rusqlite::Connection;
use std::{path::PathBuf, sync::Barrier, thread};

pub(crate) enum Kind {
    File(PathBuf),
    Server(String),
}

/// An empty folder that only this test uses. The test removes it.
pub(crate) fn folder(name: &str) -> PathBuf {
    let name = format!("kscript-{name}-{}", &token().unwrap()[..12]);
    let folder = std::env::temp_dir().canonicalize().unwrap().join(name);
    std::fs::create_dir(&folder).unwrap();
    folder
}

/// One empty store, removed after the test.
pub(crate) struct Lab {
    pub(crate) kind: Kind,
    /// Of its own schema on a server.
    pub(crate) name: String,
    /// `jobs` or `shared`.
    store: &'static str,
}

impl Lab {
    pub(crate) fn file(store: &'static str) -> Self {
        let name = token().unwrap()[..12].to_owned();
        Self {
            kind: Kind::File(folder(store).join("store.db")),
            name,
            store,
        }
    }

    pub(crate) fn server(store: &'static str) -> Option<Self> {
        let url = std::env::var("KSCRIPT_TEST_POSTGRES").ok()?;
        Some(Self {
            kind: Kind::Server(url),
            name: token().unwrap()[..12].to_owned(),
            store,
        })
    }

    pub(crate) fn authority() -> Option<String> {
        std::env::var("KSCRIPT_TEST_POSTGRES_CA").ok()
    }

    pub(crate) fn schema(&self) -> String {
        format!("kscript_{}_{}", self.store, self.name)
    }

    pub(crate) fn sql(&self, text: &str) {
        match &self.kind {
            Kind::File(path) => {
                let db = Connection::open(path).unwrap();
                db.execute_batch(text).unwrap();
            }
            Kind::Server(_) => self.client().batch_execute(text).unwrap(),
        }
    }

    pub(crate) fn number(&self, text: &str) -> i64 {
        match &self.kind {
            Kind::File(path) => {
                let db = Connection::open(path).unwrap();
                db.query_row(text, [], |row| row.get(0)).unwrap()
            }
            Kind::Server(_) => self.client().query_one(text, &[]).unwrap().get(0),
        }
    }

    pub(crate) fn client(&self) -> postgres::Client {
        let Kind::Server(url) = &self.kind else {
            panic!("a file has no client")
        };
        let setup = format!("SET search_path = {}", self.schema());
        let ca = Self::authority();
        let mut target = Target::new(url, ca.as_deref(), &setup).unwrap();
        target.connect(None).unwrap()
    }
}

impl Drop for Lab {
    fn drop(&mut self) {
        match &self.kind {
            Kind::File(path) => drop(std::fs::remove_dir_all(path.parent().unwrap())),
            Kind::Server(_) => {
                self.sql(&format!("DROP SCHEMA IF EXISTS {} CASCADE", self.schema()));
            }
        }
    }
}

pub(crate) fn each(store: &'static str, test: impl Fn(&Lab)) {
    test(&Lab::file(store));
    if let Some(lab) = Lab::server(store) {
        test(&lab);
    }
}

/// `work` with what `open` made, eight times at the same moment.
pub(crate) fn race<S: Send, T: Send>(
    open: impl Fn() -> S,
    work: impl Fn(&mut S, usize) -> T + Sync,
) -> Vec<T> {
    // All of them first: a thread at the gate waits for ever for one that
    // could not open its store.
    let stores: Vec<S> = (0..8).map(|_| open()).collect();
    let gate = Barrier::new(8);
    thread::scope(|scope| {
        let threads: Vec<_> = (stores.into_iter().enumerate())
            .map(|(index, mut store)| {
                let (gate, work) = (&gate, &work);
                scope.spawn(move || {
                    gate.wait();
                    work(&mut store, index)
                })
            })
            .collect();
        threads.into_iter().map(|t| t.join().unwrap()).collect()
    })
}
