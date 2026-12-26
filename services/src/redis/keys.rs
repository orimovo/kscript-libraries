//! What an application may do with Redis: text values with an end, counters
//! and lists. No raw command and no script, so that a name keeps applications
//! apart, and one server can hold the queue and the shared state as well.
use super::{BAD, Place, Redis, Result, Value};
use crate::{identity::bound, jobs::slug};
use serde::Deserialize;

type Reply = Result<Vec<String>>;

const MAX_KEY: usize = 1_024;
const MAX_VALUE: usize = 1_000_000;
/// Ten years.
const MAX_TTL_MS: i64 = 315_360_000_000;
const MAX_KEYS: usize = 1_000;
const PAGE: i64 = 1_000;
/// Of the queue and the shared state.
const OWN: &str = "{kscript_";

/// The address alone, or an object with it.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Settings {
    pub url: String,
    ca: Option<String>,
    name: Option<String>,
}

impl Settings {
    /// An address by itself, with no file of its own.
    pub fn at(url: String) -> Self {
        Self {
            url,
            ca: None,
            name: None,
        }
    }
}

pub fn settings<'de, D: serde::Deserializer<'de>>(
    input: D,
) -> std::result::Result<Option<Settings>, D::Error> {
    let found = match serde_json::Value::deserialize(input)? {
        serde_json::Value::String(url) => Settings {
            url,
            ca: None,
            name: None,
        },
        value @ serde_json::Value::Object(_) => {
            serde_json::from_value(value).map_err(serde::de::Error::custom)?
        }
        _ => return Err(serde::de::Error::custom("an address or an object")),
    };
    Ok(Some(found))
}

pub struct Keys {
    redis: Redis,
    prefix: String,
}

fn flag(changed: bool) -> Reply {
    Ok(vec![u8::from(changed).to_string()])
}

fn text(value: Value) -> Result<String> {
    match value {
        Value::Text(text) => String::from_utf8(text).map_err(|_| "encoding"),
        _ => Err("refused"),
    }
}

fn maybe(value: Value) -> Reply {
    match value {
        Value::Nothing => Ok(vec![]),
        value => Ok(vec![text(value)?]),
    }
}

fn number(value: Value) -> Result<i64> {
    match value {
        Value::Number(number) => Ok(number),
        _ => Err("refused"),
    }
}

fn data(value: &str) -> Result<&[u8]> {
    if value.len() > MAX_VALUE {
        return Err("limit");
    }
    Ok(value.as_bytes())
}

impl Keys {
    pub fn open(settings: &Settings, private: bool) -> Result<Self> {
        let redis = Redis::new(Place {
            url: &settings.url,
            ca: settings.ca.as_deref(),
            private,
        })?;
        let prefix = match &settings.name {
            Some(name) if !slug(name, 32) => return Err(BAD),
            Some(name) => format!("{name}:"),
            None => String::new(),
        };
        Ok(Self { redis, prefix })
    }

    fn key(&self, name: &str) -> Result<Vec<u8>> {
        if name.is_empty() || name.len() > MAX_KEY {
            return Err("input");
        }
        if self.prefix.is_empty() && name.starts_with(OWN) {
            return Err("denied");
        }
        Ok(format!("{}{name}", self.prefix).into_bytes())
    }

    pub fn call(&mut self, fields: &[String]) -> Reply {
        let (op, rest) = fields.split_first().ok_or("operation")?;
        let op = op.strip_prefix("redis.").ok_or("operation")?;
        self.redis.begin();
        if op == "getMany" {
            return self.many(rest);
        }
        let (name, rest) = match rest {
            [] if op == "ping" => {
                return match self.redis.ask(&[b"PING"])? {
                    Value::Text(text) => flag(text == b"PONG"),
                    _ => Err("refused"),
                };
            }
            [name, rest @ ..] => (self.key(name)?, rest),
            [] => return Err("operation"),
        };
        let key = name.as_slice();
        let redis = &mut self.redis;
        match (op, rest) {
            ("get", []) => maybe(redis.ask(&[b"GET", key])?),
            // Without an end the value stays, whatever it had before.
            ("set", [value, ttl, absent]) => {
                let (value, ttl) = (data(value)?, bound(ttl, 0, MAX_TTL_MS)?);
                let millis = ttl.to_string();
                let mut parts: Vec<&[u8]> = vec![b"SET", key, value];
                if ttl > 0 {
                    parts.extend([b"PX".as_slice(), millis.as_bytes()]);
                }
                if bound(absent, 0, 1)? == 1 {
                    parts.push(b"NX");
                }
                flag(redis.ask(&parts)? != Value::Nothing)
            }
            ("delete", []) => flag(number(redis.ask(&[b"DEL", key])?)? > 0),
            ("exists", []) => flag(number(redis.ask(&[b"EXISTS", key])?)? > 0),
            ("expire", [ttl]) => {
                let ttl = bound(ttl, 1, MAX_TTL_MS)?.to_string();
                flag(number(redis.ask(&[b"PEXPIRE", key, ttl.as_bytes()])?)? > 0)
            }
            // Nothing for a key that is not there or has no end.
            ("timeLeft", []) => match number(redis.ask(&[b"PTTL", key])?)? {
                ..0 => Ok(vec![]),
                left => Ok(vec![left.max(1).to_string()]),
            },
            ("increment", [by]) => {
                let by = bound(by, i64::MIN, i64::MAX)?.to_string();
                let total = number(redis.ask(&[b"INCRBY", key, by.as_bytes()])?)?;
                Ok(vec![total.to_string()])
            }
            ("append", [value]) => {
                let length = number(redis.ask(&[b"RPUSH", key, data(value)?])?)?;
                Ok(vec![length.to_string()])
            }
            ("takeFirst", []) => maybe(redis.ask(&[b"LPOP", key])?),
            ("items", [from, limit]) => {
                let from = bound(from, 0, i64::from(u32::MAX))?;
                let last = (from + bound(limit, 1, PAGE)? - 1).to_string();
                let from = from.to_string();
                match redis.ask(&[b"LRANGE", key, from.as_bytes(), last.as_bytes()])? {
                    Value::List(items) => items.into_iter().map(text).collect(),
                    _ => Err("refused"),
                }
            }
            _ => Err("operation"),
        }
    }

    /// For each key whether it is there, and its value.
    fn many(&mut self, names: &[String]) -> Reply {
        if names.is_empty() || names.len() > MAX_KEYS {
            return Err("limit");
        }
        let keys = names
            .iter()
            .map(|name| self.key(name))
            .collect::<Result<Vec<_>>>()?;
        let mut parts: Vec<&[u8]> = vec![b"MGET"];
        parts.extend(keys.iter().map(Vec::as_slice));
        let Value::List(values) = self.redis.ask(&parts)? else {
            return Err("refused");
        };
        let mut reply = Vec::with_capacity(values.len() * 2);
        for value in values {
            let found = maybe(value)?;
            reply.push(found.len().to_string());
            reply.push(found.into_iter().next().unwrap_or_default());
        }
        Ok(reply)
    }
}
