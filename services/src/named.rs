//! Further databases, Redis servers and job stores, each by the name that the
//! settings give it. No name, address or setting comes from anywhere else.
//!
//! A frame is `[KIND.on, NAME, OPERATION, ..]`. The first field says the kind,
//! and only an operation of that kind follows. The host and the compiler guard
//! SQL by the start of the first field, so another kind must never carry it.
use crate::{Reply, Services, flight};
use std::{collections::BTreeMap, sync::Arc};

/// Of one kind.
const MOST: usize = 16;

/// What a named database answers. A transaction is not among them: the host
/// ends one only for the database of `database`.
const SQL: [&str; 13] = [
    "sql.adopt",
    "sql.apply",
    "sql.change",
    "sql.describe",
    "sql.execute",
    "sql.executeReturning",
    "sql.migrate",
    "sql.query",
    "sql.rollback",
    "sql.sent",
    "sql.status",
    "sql.transaction",
    "sql.verify",
];

/// Refuses names that a setting may not have, and too many of them.
pub(crate) fn settled<T>(map: &BTreeMap<String, T>) -> Result<(), &'static str> {
    let plain =
        |byte: u8| byte.is_ascii_lowercase() || byte.is_ascii_digit() || b"_-".contains(&byte);
    let fine = |name: &String| (1..=64).contains(&name.len()) && name.bytes().all(plain);
    match map.len() <= MOST && map.keys().all(fine) {
        true => Ok(()),
        false => Err("configuration"),
    }
}

impl Services {
    /// `queue.held` and `queue.holding` without fields. A store keeps the job
    /// that runs when it came from that store, and the caller does not know
    /// which: the first that has one answers, and all of them let go.
    pub(crate) fn running(&mut self, args: &[String]) -> Reply {
        let mut found = None;
        for store in self.jobs.iter_mut().chain(self.jobs_named.values_mut()) {
            let reply = store.call(args)?;
            if found.as_ref().is_none_or(Vec::is_empty) {
                found = Some(reply);
            }
        }
        found.ok_or("denied")
    }

    pub(crate) fn named(&mut self, args: &[String], flight: Option<&Arc<flight::Flight>>) -> Reply {
        let [route, name, rest @ ..] = args else {
            return Err("operation");
        };
        let op = rest.first().ok_or("operation")?.as_str();
        match route.as_str() {
            "sql.on" => {
                // One transaction is in one database.
                self.outside("sql.on")?;
                if ["sql.begin", "sql.commit", "sql.undo"].contains(&op) {
                    return Err("named_transaction");
                }
                if !SQL.contains(&op) {
                    return Err("operation");
                }
                let found = self.databases.get_mut(name).ok_or("no_connection")?;
                found.run(rest, flight)
            }
            "redis.on" if op.starts_with("redis.") && op != "redis.on" => {
                let found = self.redis_named.get_mut(name).ok_or("no_connection")?;
                found.call(rest)
            }
            "queue.on" if op.starts_with("queue.") && op != "queue.on" => {
                let found = self.jobs_named.get_mut(name).ok_or("no_connection")?;
                found.call(rest)
            }
            _ => Err("operation"),
        }
    }
}

#[cfg(test)]
#[path = "../../tests/service_named.rs"]
mod tests;
