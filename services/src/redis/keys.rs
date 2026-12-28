//! What an application may do with Redis: text values with an end, counters
//! and lists. No raw command, so that a name keeps applications apart, and one
//! server can hold the queue and the shared state as well. A script of the
//! application's own gets past all of that, so it is off unless the settings
//! file turns it on.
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
const MAX_SCRIPT: usize = 64 << 10;
/// Of the queue and the shared state.
const OWN: &str = "{kscript_";

/// The address alone, or an object with it or with the variable that has it.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Settings {
    #[serde(default)]
    pub url: String,
    /// The environment variable with the address, such as `REDIS_URL` of a
    /// platform. The host passes it only when `passVariables` names it.
    variable: Option<String>,
    ca: Option<String>,
    name: Option<String>,
    #[serde(default)]
    scripts: bool,
}

impl Settings {
    pub fn scripts(&self) -> bool {
        self.scripts
    }

    /// Gives the address its value, when a variable has it. It takes one of
    /// the two, and a variable that `passed` names.
    pub fn address(
        &mut self,
        passed: &[String],
        read: impl Fn(&str) -> Option<String>,
    ) -> Result<()> {
        let Some(name) = &self.variable else {
            return if self.url.is_empty() {
                Err(BAD)
            } else {
                Ok(())
            };
        };
        if !self.url.is_empty() || !passed.contains(name) {
            return Err(BAD);
        }
        self.url = read(name).filter(|url| !url.is_empty()).ok_or(BAD)?;
        Ok(())
    }

    /// An address by itself, with no file of its own.
    pub fn at(url: String) -> Self {
        Self {
            url,
            variable: None,
            ca: None,
            name: None,
            scripts: false,
        }
    }
}

pub fn settings<'de, D: serde::Deserializer<'de>>(
    input: D,
) -> std::result::Result<Option<Settings>, D::Error> {
    let found = match serde_json::Value::deserialize(input)? {
        serde_json::Value::String(url) => Settings {
            url,
            variable: None,
            ca: None,
            name: None,
            scripts: false,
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
    scripts: bool,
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

/// What a script gave back, which can hold lists in lists.
fn json(value: Value) -> Result<serde_json::Value> {
    Ok(match value {
        Value::Nothing => serde_json::Value::Null,
        Value::Number(number) => number.into(),
        Value::List(items) => items
            .into_iter()
            .map(json)
            .collect::<Result<Vec<_>>>()?
            .into(),
        Value::Fault(_) => return Err("script_failed"),
        value => text(value)?.into(),
    })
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
        Ok(Self {
            redis,
            prefix,
            scripts: settings.scripts,
        })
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
        if op == "run" {
            return self.script(rest);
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

    /// A script of the application's own: the text, how many keys follow, the
    /// keys and then its arguments. The keys are checked like every other, but
    /// the script itself reaches every key that the user of the address may.
    fn script(&mut self, fields: &[String]) -> Reply {
        if !self.scripts {
            return Err("scripts_off");
        }
        let [script, count, rest @ ..] = fields else {
            return Err("operation");
        };
        let count = bound(count, 0, MAX_KEYS as i64)? as usize;
        if count > rest.len() {
            return Err("input");
        }
        let (names, args) = rest.split_at(count);
        if script.is_empty()
            || script.len() > MAX_SCRIPT
            || args.len() > MAX_KEYS
            || args.iter().map(String::len).sum::<usize>() > MAX_VALUE
        {
            return Err("limit");
        }
        let keys = names
            .iter()
            .map(|name| self.key(name))
            .collect::<Result<Vec<_>>>()?;
        let count = count.to_string();
        let mut parts: Vec<&[u8]> = vec![b"EVAL", script.as_bytes(), count.as_bytes()];
        parts.extend(keys.iter().map(Vec::as_slice));
        parts.extend(args.iter().map(String::as_bytes));
        // What the server says about a script stays here, as for every command.
        let answer = self.redis.ask(&parts).map_err(|code| match code {
            "refused" => "script_failed",
            code => code,
        })?;
        Ok(vec![json(answer)?.to_string()])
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
