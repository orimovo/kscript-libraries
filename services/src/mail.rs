//! Letters. A program names one mailer and never a server, an address of one
//! or a key: those are the operator's, in the private configuration. While the
//! default is `log` or `fake`, no letter leaves this machine, whatever mailer
//! a program names.
mod mime;
mod note;
mod plain;
mod reports;
mod sendgrid;
mod smtp;
mod store;

pub(crate) use note::{Note, Person, hides};

use crate::{
    Reply,
    identity::{bound, digest, token},
    jobs::Jobs,
    state::State,
    tasks::{Stop, Tasks},
};
use note::Senders;
use rusqlite::Connection;
use serde::Deserialize;
use std::{
    collections::BTreeMap,
    sync::Arc,
    thread,
    time::{Duration, Instant},
};

const MAX_WAIT: i64 = 300_000;

fn log() -> String {
    "log".into()
}

fn sixty() -> u32 {
    60
}

fn seven() -> u32 {
    7
}

/// `mail` in the configuration.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    /// `log`, `fake` or the name of one of the `mailers`.
    #[serde(default = "log")]
    default: String,
    from: Option<Person>,
    #[serde(default)]
    allow_from: Vec<String>,
    #[serde(default = "sixty")]
    max_per_minute: u32,
    #[serde(default = "seven")]
    keep_days: u32,
    keep_bytes: Option<i64>,
    #[serde(default)]
    mailers: BTreeMap<String, Transport>,
    errors: Option<reports::Settings>,
}

#[derive(Deserialize)]
#[serde(tag = "transport", rename_all = "lowercase")]
enum Transport {
    Smtp(smtp::Settings),
    Sendgrid(sendgrid::Settings),
}

#[derive(PartialEq, Debug)]
pub(crate) enum Outcome {
    Accepted,
    /// With the status of the server.
    Refused(u16),
}

pub(crate) enum Mailer {
    Smtp(smtp::Server),
    Sendgrid(sendgrid::Api),
}

impl Mailer {
    fn new(transport: Transport) -> Result<Self, &'static str> {
        Ok(match transport {
            Transport::Smtp(settings) => Self::Smtp(smtp::Server::new(settings)?),
            Transport::Sendgrid(settings) => Self::Sendgrid(sendgrid::Api::new(settings)?),
        })
    }

    /// `timeout` and `cancelled` mean that nothing was sent. `unknown` means
    /// that the connection ended before the server said whether it was.
    pub(crate) fn send(
        &self,
        note: &Note,
        until: Instant,
        stop: &Stop,
    ) -> Result<Outcome, &'static str> {
        match self {
            Self::Smtp(server) => server.send(note, until, stop),
            Self::Sendgrid(api) => api.send(note, until, stop),
        }
    }
}

/// What happens to a letter in this environment.
#[derive(Clone, Copy, PartialEq)]
enum Mode {
    /// Shown by the program instead of sent, or caught after `mail.fake`.
    Log,
    Fake,
    Send,
}

/// Shared with the threads that send.
struct Office {
    mode: Mode,
    default: String,
    /// Without a `mail` section any name of a mailer will do.
    configured: bool,
    senders: Senders,
    mailers: BTreeMap<String, Arc<Mailer>>,
    per_minute: u32,
    limits: store::Limits,
    errors: Option<reports::Settings>,
    state: State,
}

pub(crate) struct Mail {
    office: Arc<Office>,
    db: Option<Connection>,
}

fn name(text: &str) -> bool {
    crate::jobs::slug(text, 32)
}

impl Mail {
    /// Without settings every letter is only shown.
    pub(crate) fn open(settings: Option<Settings>, state: State) -> Result<Self, &'static str> {
        const BAD: &str = "configuration";
        let configured = settings.is_some();
        let settings = match settings {
            Some(settings) => settings,
            None => serde_json::from_str("{}").map_err(|_| BAD)?,
        };
        let mut from = settings.from;
        if let Some(from) = &mut from {
            from.check().map_err(|_| BAD)?;
        }
        let allowed = settings.allow_from;
        let sound = |one: &String| {
            let whole = if one.starts_with('@') {
                format!("a{one}")
            } else {
                one.clone()
            };
            crate::identity::address(&whole).is_ok()
        };
        let reserved = |name: &str| ["log", "fake"].contains(&name);
        let mode = match settings.default.as_str() {
            "log" => Mode::Log,
            "fake" => Mode::Fake,
            _ => Mode::Send,
        };
        // Whoever really sends says as whom. Otherwise an imported package
        // could write in any name that the server lets through.
        let unsigned = mode == Mode::Send && from.is_none() && allowed.is_empty();
        let small = if configured { 256 << 20 } else { 64 << 20 };
        let bytes = settings.keep_bytes.unwrap_or(small);
        if unsigned
            || allowed.len() > 64
            || !allowed.iter().all(sound)
            || !(1..=100_000).contains(&settings.max_per_minute)
            || !(1..=30).contains(&settings.keep_days)
            || !(1 << 20..=64 << 30).contains(&bytes)
            || settings.mailers.len() > 32
            || !settings
                .mailers
                .keys()
                .all(|key| name(key) && !reserved(key))
            || (mode == Mode::Send && !settings.mailers.contains_key(&settings.default))
        {
            return Err(BAD);
        }
        if let Some(errors) = &settings.errors {
            errors.check(from.is_some())?;
        }
        let mut mailers = BTreeMap::new();
        for (name, transport) in settings.mailers {
            mailers.insert(name, Arc::new(Mailer::new(transport)?));
        }
        let office = Arc::new(Office {
            mode,
            default: settings.default,
            configured,
            senders: Senders {
                default: from,
                allowed,
            },
            mailers,
            per_minute: settings.max_per_minute,
            limits: store::Limits {
                days: settings.keep_days.into(),
                bytes,
            },
            errors: settings.errors,
            state,
        });
        // A state file that cannot be used is found now, not with the first
        // letter.
        let db = match mode {
            Mode::Log => None,
            _ => Some(office.state.open()?),
        };
        if office.errors.is_some() && mode != Mode::Log {
            reports::watch(&office)?;
        }
        Ok(Self { office, db })
    }

    /// For the letters of the accounts. `None` where nothing leaves this
    /// machine, so they wait in the outbox.
    pub(crate) fn sender(&self, name: &str) -> Result<Option<Arc<Mailer>>, &'static str> {
        let mailer = self.office.mailers.get(name).ok_or("configuration")?;
        Ok((self.office.mode == Mode::Send).then(|| Arc::clone(mailer)))
    }

    /// `jobs` is the queue of this provider, if it has one.
    pub(crate) fn call(
        &mut self,
        fields: &[String],
        tasks: &mut Tasks,
        jobs: Option<&mut Jobs>,
    ) -> Reply {
        let office = Arc::clone(&self.office);
        let (op, rest) = fields.split_first().ok_or("operation")?;
        match (op.as_str(), rest) {
            // mailer, milliseconds, the fields of the letter
            ("mail.send", [mailer, limit, letter @ ..]) => {
                let limit = wait(limit)?;
                let note = Note::parse(letter, &office.senders)?;
                let Some((name, route)) = office.route(mailer)? else {
                    return self.show(mailer, &note);
                };
                if crate::state::take(self.db()?, "mail", office.per_minute)?.is_err() {
                    return Err("limit");
                }
                tasks.start(limit, move |stop| {
                    let until = Instant::now() + limit;
                    outcome(&name, route.send(&note, until, stop)?)
                })
            }
            // mailer, queue, seconds to wait, attempts, key, the fields of the letter
            ("mail.queue", [mailer, queue, delay, attempts, key, letter @ ..]) => {
                let jobs = jobs.ok_or("denied")?;
                let note = Note::parse(letter, &office.senders)?;
                office.route(mailer)?;
                let body = note.json()?;
                let due = bound(delay, 0, crate::jobs::MONTH)? * 1000;
                // With a key the same letter gets the same name, so that the
                // queue sees that it has it already.
                let id = if key.is_empty() {
                    token()?
                } else {
                    digest(&format!(
                        "kscript.mail.kept.v1\0{queue}\0{key}\0{mailer}\0{body}"
                    ))
                };
                let limits = office.limits;
                let new = store::keep(self.db()?, &id, mailer, &note, &body, due, limits)?;
                let payload = format!("mail:{id}");
                let job = ["queue.enqueue", queue, &payload, delay, attempts, key];
                let reply = jobs.call(&job.map(str::to_owned));
                // After any other failure the queue may have the job.
                if new && matches!(reply, Err("conflict" | "input")) {
                    store::forget(self.db()?, &id)?;
                }
                reply
            }
            // id, milliseconds
            ("mail.deliver", [id, limit]) => {
                let limit = wait(limit)?;
                let Some(claim) = store::claim(self.db()?, id, limit)? else {
                    // A worker stopped after sending it and before it could
                    // say so.
                    return Ok(vec!["sent".into(), String::new()]);
                };
                self.deliver(tasks, claim, limit)
            }
            ("mail.fake", []) => {
                self.testing()?;
                store::catch(self.db()?)?;
                Ok(vec![])
            }
            // `sent` or `queued`, an address or nothing, after which one
            ("mail.next", [which, address, after]) => {
                self.testing()?;
                let after = bound(after, 0, i64::MAX)?;
                store::next(self.db()?, which, address, after)
            }
            // type, code, place, message, and how long the first answer may
            // take in milliseconds
            ("mail.report", [kind, code, place, message, rest @ ..]) if rest.len() <= 1 => {
                let longest = crate::tasks::LONGEST_WAIT;
                let first = match rest.first() {
                    Some(millis) => {
                        let millis = bound(millis, 0, longest.as_millis() as i64)?;
                        Duration::from_millis(millis as u64)
                    }
                    None => longest,
                };
                let Some(errors) = &office.errors else {
                    return Ok(vec!["off".into()]);
                };
                let report = reports::Report::new(kind, code, place, message)?;
                if office.mode == Mode::Log && !self.catching()? {
                    let note = errors.letter(&office.senders, &[report.alone()])?;
                    return Ok(shown(&note));
                }
                let every = errors.every_seconds();
                let groups = reports::add_and_claim(self.db()?, &report, every)?;
                // Counted, and goes with the next letter. No task for nothing:
                // a burst would take every slot that other mail needs.
                if groups.is_empty() {
                    return Ok(vec!["reported".into()]);
                }
                // Long enough for a program that ends with this failure, and
                // short enough for a page that shows it.
                let started = tasks.start_waiting(Duration::from_secs(30), first, move |stop| {
                    reports::deliver(&office, &groups, stop).map(|()| vec!["reported".into()])
                });
                match started {
                    // The failure is stored, and a later pass sends it.
                    Err("busy") => {
                        reports::release(self.db()?)?;
                        Ok(vec!["kept".into()])
                    }
                    other => other,
                }
            }
            _ => Err("operation"),
        }
    }

    fn db(&mut self) -> Result<&mut Connection, &'static str> {
        if self.db.is_none() {
            self.db = Some(self.office.state.open()?);
        }
        self.db.as_mut().ok_or("storage")
    }

    /// Caught letters and those on their way are for tests, never for a
    /// program that runs where real letters are sent.
    fn testing(&self) -> Result<(), &'static str> {
        match self.office.mode {
            Mode::Send => Err("real"),
            _ => Ok(()),
        }
    }

    fn catching(&mut self) -> Result<bool, &'static str> {
        match self.office.mode {
            Mode::Send => Ok(false),
            Mode::Fake => Ok(true),
            // Without a state file nobody asked for it.
            Mode::Log if self.db.is_none() && !self.office.state.exists() => Ok(false),
            Mode::Log => store::catching(self.db()?),
        }
    }

    /// In place of sending: caught for a test, or shown by the program.
    fn show(&mut self, mailer: &str, note: &Note) -> Reply {
        if self.catching()? {
            store::caught(self.db()?, mailer, note)?;
            return Ok(vec!["caught".into()]);
        }
        Ok(shown(note))
    }

    fn deliver(&mut self, tasks: &mut Tasks, claim: store::Claim, limit: Duration) -> Reply {
        let office = Arc::clone(&self.office);
        let ready = Note::stored(&claim.body, &office.senders)
            .and_then(|note| office.route(&claim.mailer).map(|route| (note, route)));
        let (note, (name, route)) = match ready {
            Ok((note, Some(route))) => (note, route),
            // Nothing leaves this machine.
            Ok((note, None)) => match self.show(&claim.mailer, &note) {
                Ok(reply) => return store::sent(self.db()?, &claim.id).map(|()| reply),
                Err(code) => return claim.release(self.db()?).and(Err(code)),
            },
            Err(code) => return claim.release(self.db()?).and(Err(code)),
        };
        let claim = Arc::new(claim);
        let mine = Arc::clone(&claim);
        let reply = tasks.start(limit, move |stop| {
            let until = Instant::now() + limit;
            let mut db = office.state.open()?;
            let result = turn(&mut db, office.per_minute, until, stop)
                .and_then(|()| route.send(&note, until, stop));
            // Kept unless a server took it. After `unknown` it can come twice,
            // which is better than never.
            // A file that cannot be written now changes nothing about how the
            // send ended: a queue that hears of a failure sends it again.
            let _ = match result {
                Ok(Outcome::Accepted) => store::sent(&db, &mine.id),
                _ => mine.release(&db),
            };
            outcome(&name, result?)
        });
        // Nobody works on it, or a resolver never answers.
        if matches!(reply, Err("busy" | "timeout" | "unavailable")) {
            claim.release(self.db()?)?;
        }
        reply
    }
}

/// Waits for a free slot of the minute. Whoever takes a letter from a queue
/// has the time.
fn turn(
    db: &mut Connection,
    per_minute: u32,
    until: Instant,
    stop: &Stop,
) -> Result<(), &'static str> {
    while let Err(wait) = crate::state::take(db, "mail", per_minute)? {
        if stop.stopped() {
            return Err("cancelled");
        }
        let left = until.saturating_duration_since(Instant::now());
        let wait = Duration::from_millis(wait.max(1) as u64);
        if wait >= left {
            return Err("limit");
        }
        thread::sleep(wait.min(Duration::from_millis(500)));
    }
    Ok(())
}

fn wait(millis: &str) -> Result<Duration, &'static str> {
    bound(millis, 1000, MAX_WAIT).map(|millis| Duration::from_millis(millis as u64))
}

fn outcome(mailer: &str, outcome: Outcome) -> Reply {
    let mailer = mailer.to_owned();
    Ok(match outcome {
        Outcome::Accepted => vec!["sent".into(), mailer],
        Outcome::Refused(status) => vec!["refused".into(), mailer, status.to_string()],
    })
}

fn shown(note: &Note) -> Vec<String> {
    let mut reply = vec!["logged".to_owned()];
    reply.extend(note.shown());
    reply
}

impl Office {
    /// The mailer for a name, or `None` where nothing leaves this machine. A
    /// wrong name is wrong there too.
    fn route(&self, mailer: &str) -> Result<Option<(String, Arc<Mailer>)>, &'static str> {
        let mailer = if mailer.is_empty() {
            &self.default
        } else {
            mailer
        };
        match self.mailers.get(mailer) {
            Some(found) if self.mode == Mode::Send => {
                Ok(Some((mailer.to_owned(), Arc::clone(found))))
            }
            Some(_) => Ok(None),
            None if mailer == self.default => Ok(None),
            None if !self.configured && name(mailer) => Ok(None),
            None => Err("mailer"),
        }
    }
}

#[cfg(test)]
#[path = "../../tests/mail_service.rs"]
mod tests;
