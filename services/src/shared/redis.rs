//! One Redis or Valkey server for the workers of many hosts. The rows mean the
//! same as in the file of one host, see sqlite.rs, and redis.lua does the work.
//!
//! | Key | Holds |
//! | --- | --- |
//! | `meta` | The format, and the bytes of all values |
//! | `values`, `ends` | By key: a value, and when it ends |
//! | `names`, `named` | By key: `group NUL name NUL key`, and those members in order |
//! | `locks`, `lockEnds` | By key: the lease, and when it ends |
//! | `limits`, `limitEnds`, `limitNames` | By `key:window`: what was counted, when it ends, and the names in order |
//!
//! None of them has an end of its own in Redis, which would leave the counts
//! wrong, so all three stores keep the same bounds.
use super::{Allowance, Entry, Limits, Result, Store};
use crate::redis::{Place, Row, Tables};
use std::time::{Duration, Instant};

const SCRIPT: &str = include_str!("redis.lua");
const KEYS: [&str; 10] = [
    "meta",
    "values",
    "ends",
    "locks",
    "lockEnds",
    "limits",
    "limitEnds",
    "limitNames",
    "names",
    "named",
];
const FULL: &str = "full";
/// Of making room for one value, a thousand others in each.
const ROUNDS: usize = 8;

pub(super) struct Redis {
    tables: Tables,
    keys: Vec<String>,
    max: Limits,
}

impl Redis {
    pub(super) fn open(place: Place<'_>, name: Option<&str>, max: Limits) -> Result<Self> {
        Ok(Self {
            tables: Tables::new(place, "shared", name, SCRIPT)?,
            keys: KEYS.map(str::to_owned).to_vec(),
            max,
        })
    }

    fn step(&mut self, args: &[&str]) -> Result<Row> {
        let mut row = self.tables.run(&self.keys, args)?;
        match row.code(&[FULL])? {
            Some(code) => Err(code),
            None => Ok(row),
        }
    }

    fn run(&mut self, args: &[&str]) -> Result<Row> {
        self.tables.begin();
        self.step(args)
    }

    fn change(&mut self, args: &[&str]) -> Result<bool> {
        self.run(args)?.flag()
    }

    /// `last` are the arguments behind those of every write.
    fn write(&mut self, op: &str, entry: &Entry<'_>, last: &[&str]) -> Result<Row> {
        if entry.size() > self.max.bytes {
            return Err("limit");
        }
        let (rows, bytes) = (self.max.entries.to_string(), self.max.bytes.to_string());
        let ttl = entry.ttl.to_string();
        let mut args = vec![op, entry.key, entry.data, &ttl, &rows, &bytes];
        args.extend(last);
        self.tables.begin();
        for _ in 0..ROUNDS {
            match self.step(&args) {
                Err(FULL) if self.tables.early() => {}
                Err(FULL) => break,
                other => return other,
            }
        }
        Err("limit")
    }

    fn window(&mut self, args: &[&str]) -> Result<Allowance> {
        let mut row = self.run(args)?;
        Ok(Allowance {
            allowed: row.flag()?,
            remaining: row.number()?,
            reset_ms: row.number()?,
        })
    }
}

impl Store for Redis {
    fn get(&mut self, key: &str) -> Result<Option<String>> {
        self.run(&["get", key])?.maybe()
    }

    fn put(&mut self, entry: &Entry<'_>, keep: bool) -> Result<Option<String>> {
        let (group, name) = entry.named.unwrap_or_default();
        self.write("put", entry, &[if keep { "1" } else { "0" }, group, name])?
            .maybe()
    }

    fn names(&mut self, group: &str, after: &str, limit: i64) -> Result<Vec<String>> {
        self.run(&["names", group, after, &limit.to_string()])?
            .texts()
    }

    fn forget(&mut self, key: &str) -> Result<bool> {
        self.change(&["forget", key])
    }

    fn acquire(
        &mut self,
        key: &str,
        lease: &str,
        ttl: i64,
        _: Duration,
        since: Instant,
    ) -> Result<Option<i64>> {
        let (ttl, most) = (ttl.to_string(), self.max.keys.to_string());
        self.tables.begin_at(since);
        self.step(&["acquire", key, lease, &ttl, &most])?.end()
    }

    fn free(&mut self, key: &str) -> Result<bool> {
        self.change(&["free", key])
    }

    fn left(&mut self, key: &str) -> Result<Option<i64>> {
        let millis = self.run(&["left", key])?.maybe()?;
        millis
            .map(|millis| millis.parse().map_err(|_| "storage"))
            .transpose()
    }

    fn unlock(&mut self, key: &str, lease: &str) -> Result<bool> {
        self.change(&["unlock", key, lease])
    }

    fn extend(&mut self, key: &str, lease: &str, ttl: i64) -> Result<bool> {
        self.change(&["extend", key, lease, &ttl.to_string()])
    }

    fn save(&mut self, lock: &str, lease: &str, entry: &Entry<'_>) -> Result<bool> {
        self.write("save", entry, &[lock, lease])?.flag()
    }

    fn take(&mut self, key: &str, limit: i64, per: i64, cost: i64) -> Result<Allowance> {
        let numbers = [per, limit, cost, self.max.keys].map(|number| number.to_string());
        let [per, limit, cost, most] = &numbers;
        self.window(&["take", key, per, limit, cost, most])
    }

    fn peek(&mut self, key: &str, limit: i64, per: i64) -> Result<Allowance> {
        self.window(&["peek", key, &per.to_string(), &limit.to_string()])
    }

    fn reset(&mut self, key: &str) -> Result<bool> {
        self.tables.begin();
        let mut found = false;
        // A key can have many windows, one for each length.
        while self.step(&["reset", key])?.flag()? {
            found = true;
            if !self.tables.early() {
                break;
            }
        }
        Ok(found)
    }
}
