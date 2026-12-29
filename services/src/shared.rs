//! State shared by every worker using one store: a bounded cache, leased
//! locks and fixed-window limits. This checks every field and leaves the rest
//! to a file of one host or a server that many hosts reach. The store owns the
//! clock. Keys and lock tokens are stored as digests only. A value written with
//! a group is the one exception: its key stays readable, so that the group can
//! be listed, until the value goes.
mod pg;
mod redis;
mod sqlite;
#[cfg(test)]
mod tests;

use crate::identity::{bound, digest, token};
use serde::Deserialize;
use std::{
    thread,
    time::{Duration, Instant},
};

type Reply = Result<Vec<String>, &'static str>;
type Result<T, E = &'static str> = std::result::Result<T, E>;

const MAX_KEY_CHARS: usize = 256;
/// Names of one listing.
const MAX_NAMES: i64 = 1_000;
const MAX_VALUE: usize = 1_000_000;
const MAX_TTL_MS: i64 = 604_800_000;
const MAX_LEASE_MS: i64 = 86_400_000;
// Waits stay well inside the host's request deadline.
const MAX_WAIT_MS: i64 = 2_000;
const MAX_LIMIT: i64 = 1_000_000;
// Bounds the work, and so the time, of one write.
const MAX_EVICTIONS: i64 = 8_192;

/// Either `path`, or `url` with the options that belong to it.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Config {
    pub path: Option<String>,
    #[serde(default, deserialize_with = "crate::address::optional")]
    pub url: Option<String>,
    /// The file with the password that `url` leaves out.
    pub password_file: Option<String>,
    ca: Option<String>,
    name: Option<String>,
    #[serde(default = "entries")]
    max_entries: i64,
    #[serde(default = "bytes")]
    max_bytes: i64,
    #[serde(default = "entries")]
    max_keys: i64,
}

fn entries() -> i64 {
    65_536
}

fn bytes() -> i64 {
    64 << 20
}

// Serde also accepts a positional array for a struct. Require an object.
pub fn config<'de, D: serde::Deserializer<'de>>(input: D) -> Result<Option<Config>, D::Error> {
    struct Object;
    impl<'de> serde::de::Visitor<'de> for Object {
        type Value = Config;
        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("a shared state object")
        }
        fn visit_map<M: serde::de::MapAccess<'de>>(self, map: M) -> Result<Config, M::Error> {
            Config::deserialize(serde::de::value::MapAccessDeserializer::new(map))
        }
    }
    input.deserialize_map(Object).map(Some)
}

#[derive(Clone, Copy)]
struct Limits {
    entries: i64,
    bytes: i64,
    keys: i64,
}

struct Entry<'a> {
    key: &'a str,
    data: &'a str,
    ttl: i64,
    /// The group and the key as it was written, only for a listed value.
    named: Option<(&'a str, &'a str)>,
}

impl Entry<'_> {
    /// What it counts against `maxBytes`.
    fn size(&self) -> i64 {
        let named = self
            .named
            .map_or(0, |(group, name)| group.len() + name.len());
        (self.data.len() + named) as i64
    }
}

struct Allowance {
    allowed: bool,
    remaining: i64,
    reset_ms: i64,
}

/// Names and leases arrive as digests, times in milliseconds.
trait Store: Send {
    fn get(&mut self, key: &str) -> Result<Option<String>>;
    /// With `keep`, a live value wins and is returned.
    fn put(&mut self, entry: &Entry<'_>, keep: bool) -> Result<Option<String>>;
    fn forget(&mut self, key: &str) -> Result<bool>;
    /// When the lease ends, or None while somebody else has the lock. May wait
    /// for `left`. The caller began at `since`, and the host counts from there.
    fn acquire(
        &mut self,
        key: &str,
        lease: &str,
        ttl: i64,
        left: Duration,
        since: Instant,
    ) -> Result<Option<i64>>;
    fn unlock(&mut self, key: &str, lease: &str) -> Result<bool>;
    /// Ends a live lease without its token, for a holder that died.
    fn free(&mut self, key: &str) -> Result<bool>;
    /// Milliseconds until the value of a key ends, or None when there is none.
    fn left(&mut self, key: &str) -> Result<Option<i64>>;
    fn extend(&mut self, key: &str, lease: &str, ttl: i64) -> Result<bool>;
    /// Stores the entry in one step with the check that the lease holds.
    fn save(&mut self, lock: &str, lease: &str, entry: &Entry<'_>) -> Result<bool>;
    /// A fixed window from the first counted hit. Refused calls cost nothing.
    fn take(&mut self, key: &str, limit: i64, per: i64, cost: i64) -> Result<Allowance>;
    fn peek(&mut self, key: &str, limit: i64, per: i64) -> Result<Allowance>;
    fn reset(&mut self, key: &str) -> Result<bool>;
    /// The keys of the live values of a group, in the order of their bytes,
    /// after `after` and at most `limit`.
    fn names(&mut self, group: &str, after: &str, limit: i64) -> Result<Vec<String>>;
    /// The process has to end, see `Target::lost`.
    fn lost(&self) -> bool {
        false
    }
}

pub struct Shared(Box<dyn Store>);

fn key(value: &str) -> Result<String, &'static str> {
    if value.is_empty() || value.chars().count() > MAX_KEY_CHARS {
        return Err("input");
    }
    Ok(digest(value))
}

/// A group or a key that is kept as it is. No store takes a NUL in a text.
fn label(text: &str) -> Result<&str, &'static str> {
    if text.is_empty() || text.chars().count() > MAX_KEY_CHARS || text.contains('\0') {
        return Err("input");
    }
    Ok(text)
}

fn value(text: &str) -> Result<&str, &'static str> {
    if text.len() > MAX_VALUE {
        return Err("limit");
    }
    Ok(text)
}

fn flag(changed: bool) -> Reply {
    Ok(vec![u8::from(changed).to_string()])
}

fn window(allowance: Allowance) -> Reply {
    Ok(vec![
        u8::from(allowance.allowed).to_string(),
        allowance.remaining.to_string(),
        allowance.reset_ms.to_string(),
    ])
}

fn entry<'a>(key: &'a str, data: &'a str, ttl: &str) -> Result<Entry<'a>> {
    let (data, ttl) = (value(data)?, bound(ttl, 1, MAX_TTL_MS)?);
    Ok(Entry {
        key,
        data,
        ttl,
        named: None,
    })
}

impl Shared {
    #[cfg(test)]
    fn open(config: Config) -> Result<Self> {
        Self::open_with(config, false)
    }

    /// `private` is `privateNetwork` of the configuration.
    pub fn open_with(config: Config, private: bool) -> Result<Self> {
        if !(1..=1_048_576).contains(&config.max_entries)
            || !(1..=1 << 30).contains(&config.max_bytes)
            || !(1..=1_048_576).contains(&config.max_keys)
        {
            return Err("configuration");
        }
        let limits = Limits {
            entries: config.max_entries,
            bytes: config.max_bytes,
            keys: config.max_keys,
        };
        let (ca, name) = (config.ca.as_deref(), config.name.as_deref());
        Ok(Self(match (config.path, config.url) {
            (Some(path), None) if ca.is_none() && name.is_none() && !path.contains("://") => {
                Box::new(sqlite::Sqlite::open(&path, limits)?)
            }
            (None, Some(url)) if crate::redis::named(&url) => {
                let place = crate::redis::Place {
                    url: &url,
                    ca,
                    private,
                };
                Box::new(redis::Redis::open(place, name, limits)?)
            }
            (None, Some(url)) => Box::new(pg::Postgres::open(&url, (ca, private), name, limits)?),
            _ => return Err("configuration"),
        }))
    }

    pub fn lost(&self) -> bool {
        self.0.lost()
    }

    pub fn call(&mut self, fields: &[String]) -> Reply {
        let (op, rest) = fields.split_first().ok_or("operation")?;
        let store = &mut self.0;
        match (op.strip_prefix("shared.").ok_or("operation")?, rest) {
            ("get", [name]) => Ok(store.get(&key(name)?)?.into_iter().collect()),
            (op @ ("put" | "add"), [name, data, ttl, group @ ..]) if group.len() <= 1 => {
                let digest = key(name)?;
                let mut entry = entry(&digest, data, ttl)?;
                if let [group] = group {
                    entry.named = Some((label(group)?, label(name)?));
                }
                let winner = store.put(&entry, op == "add")?;
                Ok(vec![winner.unwrap_or_else(|| data.to_owned())])
            }
            ("keys", [group, after, limit]) => {
                let after = match after.as_str() {
                    "" => "",
                    after => label(after)?,
                };
                store.names(label(group)?, after, bound(limit, 1, MAX_NAMES)?)
            }
            ("forget", [name]) => flag(store.forget(&key(name)?)?),
            ("timeLeft", [name]) => Ok(store
                .left(&key(name)?)?
                .into_iter()
                .map(|millis| millis.to_string())
                .collect()),
            ("free", [name]) => flag(store.free(&key(name)?)?),
            ("lock", [name, ttl, wait]) => {
                let (ttl, wait) = (bound(ttl, 1, MAX_LEASE_MS)?, bound(wait, 0, MAX_WAIT_MS)?);
                self.lock(&key(name)?, ttl, wait)
            }
            ("unlock", [name, lease]) => flag(store.unlock(&key(name)?, &digest(lease))?),
            ("extend", [name, lease, ttl]) => {
                let ttl = bound(ttl, 1, MAX_LEASE_MS)?;
                flag(store.extend(&key(name)?, &digest(lease), ttl)?)
            }
            ("save", [lock, lease, name, data, ttl]) => {
                let (lock, name) = (key(lock)?, key(name)?);
                flag(store.save(&lock, &digest(lease), &entry(&name, data, ttl)?)?)
            }
            ("take", [name, limit, per, cost]) => window(store.take(
                &key(name)?,
                bound(limit, 1, MAX_LIMIT)?,
                bound(per, 1, MAX_TTL_MS)?,
                bound(cost, 1, MAX_LIMIT)?,
            )?),
            ("peek", [name, limit, per]) => window(store.peek(
                &key(name)?,
                bound(limit, 1, MAX_LIMIT)?,
                bound(per, 1, MAX_TTL_MS)?,
            )?),
            ("reset", [name]) => flag(store.reset(&key(name)?)?),
            _ => Err("operation"),
        }
    }

    fn lock(&mut self, name: &str, ttl: i64, wait: i64) -> Reply {
        let lease = token()?;
        let since = Instant::now();
        let until = since + Duration::from_millis(wait as u64);
        let left = || until.saturating_duration_since(Instant::now());
        let mut pause = Duration::from_millis(2);
        loop {
            let found = self.0.acquire(name, &digest(&lease), ttl, left(), since)?;
            if let Some(expires) = found {
                return Ok(vec![lease, expires.to_string()]);
            }
            let left = left();
            if left.is_zero() {
                return Err("busy");
            }
            // No transaction or database lock is held while sleeping.
            thread::sleep(pause.min(left));
            pause = (pause * 2).min(Duration::from_millis(50));
        }
    }
}
