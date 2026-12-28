//! Questions to a model. A program names an entry of the configuration and
//! never a server or a key. A question is answered on a thread of its own and
//! kept in the state file, so that a later request, also in another process,
//! finds the answer.
mod claude;
mod completions;
mod fake;
mod ollama;
mod send;
mod settings;
mod shape;
mod store;
mod talk;

pub use settings::Settings;

use crate::{
    Reply,
    identity::bound,
    state::{State, now_ms, take},
    tasks::LONGEST_WAIT,
};
use rusqlite::Connection;
use serde_json::{Value, json};
use settings::{Entry, Models, TOKENS};
use std::{
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering::SeqCst},
    },
    thread,
    time::{Duration, Instant},
};
use store::Look;
use talk::{Answer, END, Failure, Outcome, Request, SCHEMA, TOOL, Talk, Turn};

const MAX_RUNNING: usize = 8;
const MAX_WAIT: i64 = 900_000;
const LOOK_AGAIN: Duration = Duration::from_millis(40);

struct Office {
    /// Without an `ai` section only a test has answers.
    models: Option<Models>,
    state: State,
    running: AtomicUsize,
}

pub(crate) struct Ai {
    office: Arc<Office>,
    db: Option<Connection>,
}

/// One of the few that run at the same time in this process.
struct Place(Arc<Office>);

impl Place {
    fn new(office: &Arc<Office>) -> Result<Self, &'static str> {
        // Counted first, so that two at the same moment do not take one place.
        let place = Self(Arc::clone(office));
        if office.running.fetch_add(1, SeqCst) < MAX_RUNNING {
            Ok(place)
        } else {
            Err("busy")
        }
    }
}

impl Drop for Place {
    fn drop(&mut self) {
        self.0.running.fetch_sub(1, SeqCst);
    }
}

impl Ai {
    pub(crate) fn open(settings: Option<Settings>, state: State) -> Result<Self, &'static str> {
        let models = settings.map(Models::new).transpose()?;
        let office = Office {
            models,
            state,
            running: AtomicUsize::new(0),
        };
        Ok(Self {
            office: Arc::new(office),
            db: None,
        })
    }

    pub(crate) fn call(&mut self, fields: &[String]) -> Reply {
        let office = Arc::clone(&self.office);
        // Nobody finds a file who asked nothing.
        if self.db.is_none() {
            if office.models.is_none()
                && fields.first().is_none_or(|op| op != "ai.fake")
                && !office.state.exists()
            {
                return Err("notConfigured");
            }
            let db = office.state.open()?;
            store::forget(&db, now_ms())?;
            self.db = Some(db);
        }
        let db = self.db.as_mut().ok_or("storage")?;
        match fields {
            [op, entry, timeout, retries, request] if op == "ai.start" => {
                let timeout = bound(timeout, 1000, MAX_WAIT)?;
                let retries = bound(retries, 0, 5)? as u32;
                let request: Request = serde_json::from_str(request).map_err(|_| "input")?;
                if !request.sound() {
                    return Err("input");
                }
                let mut talk = office.talk(db, entry, request)?;
                talk.timeout_ms = timeout;
                let most = office
                    .entry(&talk.entry)
                    .map_or(retries, |entry| entry.retries);
                talk.retries = retries.min(most);
                let place = Place::new(&office)?;
                office.slot(db)?;
                let (id, holder) = store::add(db, &talk)?;
                office.work(place, id.clone(), holder)?;
                Ok(vec!["running".into(), id])
            }
            [op, id, results @ ..] if op == "ai.continue" => {
                let results = results.chunks(3).map(|one| match one {
                    [id, text, error] if matches!(error.as_str(), "true" | "false") => {
                        Ok((id, text, error == "true"))
                    }
                    _ => Err("input"),
                });
                let results: Vec<_> = results.collect::<Result<_, _>>()?;
                if !store::waits(db, id)? {
                    return Ok(vec!["running".into(), id.clone()]);
                }
                let (mut talk, _) = store::talk(db, id)?;
                if results.len() != talk.calls.len()
                    || !results
                        .iter()
                        .zip(&talk.calls)
                        .all(|((id, ..), call)| **id == call.id)
                {
                    return Err("input");
                }
                let calls = std::mem::take(&mut talk.calls);
                let one =
                    |((id, text, error), call): ((&String, &String, bool), talk::Call)| Outcome {
                        id: id.clone(),
                        name: call.name,
                        text: text.clone(),
                        error,
                    };
                talk.turns.push(Turn::Results(
                    results.into_iter().zip(calls).map(one).collect(),
                ));
                // The next caller tries it again when there is no room now.
                let ready = Place::new(&office).and_then(|place| office.slot(db).map(|()| place));
                let place = match ready {
                    Ok(place) => place,
                    Err(code) => {
                        store::release(db, id)?;
                        return Err(code);
                    }
                };
                if let Some(holder) = store::go_on(db, id, &talk)? {
                    office.work(place, id.clone(), holder)?;
                }
                Ok(vec!["running".into(), id.clone()])
            }
            [op, id, millis] if op == "ai.wait" => {
                let millis = bound(millis, 0, LONGEST_WAIT.as_millis() as i64)?;
                let until = Instant::now() + Duration::from_millis(millis as u64);
                loop {
                    match store::look(db, id)? {
                        Look::Ready(state, reply) => return Ok(vec![state, reply]),
                        Look::Taken(holder) => {
                            // Without room it waits until this hold is over.
                            if let Ok(place) = Place::new(&office) {
                                office.work(place, id.clone(), holder)?;
                            }
                        }
                        Look::Running => {}
                    }
                    if Instant::now() >= until {
                        return Ok(vec!["running".into(), id.clone()]);
                    }
                    thread::sleep(LOOK_AGAIN);
                }
            }
            [op, id] if op == "ai.cancel" => {
                store::remove(db, id)?;
                Ok(vec![])
            }
            [op, what, rest] if op == "ai.fake" => {
                if office.models.as_ref().is_some_and(|models| !models.fake()) {
                    return Err("real");
                }
                match what.as_str() {
                    "script" => {
                        let answers: Vec<Value> =
                            serde_json::from_str(rest).map_err(|_| "input")?;
                        if !answers.iter().all(fake::sound) {
                            return Err("input");
                        }
                        store::script(db, &answers)?;
                        Ok(vec![])
                    }
                    "add" => {
                        let answer: Value = serde_json::from_str(rest).map_err(|_| "input")?;
                        if !fake::sound(&answer) {
                            return Err("input");
                        }
                        store::one_more(db, &answer)?;
                        Ok(vec![])
                    }
                    "asked" => store::asked(db, bound(rest, 0, i64::MAX)?),
                    _ => Err("operation"),
                }
            }
            _ => Err("operation"),
        }
    }
}

impl Office {
    fn entry(&self, name: &str) -> Option<&Entry> {
        self.models.as_ref()?.entries.get(name)
    }

    fn faking(&self, db: &Connection) -> Result<bool, &'static str> {
        match &self.models {
            Some(models) => Ok(models.fake()),
            None => store::faking(db),
        }
    }

    /// The question with everything that the operator decides.
    fn talk(&self, db: &Connection, name: &str, request: Request) -> Result<Talk, &'static str> {
        let fake = self.faking(db)?;
        let default = self
            .models
            .as_ref()
            .and_then(|models| models.default.clone());
        let name = match name {
            "" if fake => default.unwrap_or_else(|| "fake".into()),
            "" => default.ok_or("notConfigured")?,
            name => name.to_owned(),
        };
        let entry = self.entry(&name);
        // Where nothing is configured a test may name any entry.
        if entry.is_none() && !(fake && (self.models.is_none() || name == "fake")) {
            return Err(if self.models.is_none() {
                "notConfigured"
            } else {
                "denied"
            });
        }
        let model = match (request.model.as_str(), entry) {
            ("", entry) => entry.map_or_else(|| "fake".into(), |entry| entry.model.clone()),
            (model, Some(entry)) if !entry.allows(model) => return Err("denied"),
            (model, _) => model.to_owned(),
        };
        let most = entry.map_or(128_000, |entry| entry.max_tokens);
        let tokens = request.max_tokens.unwrap_or(TOKENS.min(most));
        if tokens == 0 || tokens > 128_000 {
            return Err("input");
        }
        if tokens > most {
            return Err("denied");
        }
        Ok(request.talk(name, model, tokens))
    }

    /// One of the questions of this minute, for all workers together.
    fn slot(&self, db: &mut Connection) -> Result<(), &'static str> {
        match &self.models {
            Some(models) if !models.fake() => {
                take(db, "ai", models.per_minute)?.map_err(|_| "rateLimit")
            }
            _ => Ok(()),
        }
    }

    fn work(
        self: &Arc<Self>,
        place: Place,
        id: String,
        holder: String,
    ) -> Result<(), &'static str> {
        let office = Arc::clone(self);
        let work = move || {
            let _place = place;
            // When the file fails there is nobody to tell. The hold runs out.
            let _ = office.step(&id, &holder);
        };
        thread::Builder::new()
            .spawn(work)
            .map(|_| ())
            .map_err(|_| "unavailable")
    }

    fn step(&self, id: &str, holder: &str) -> Result<(), &'static str> {
        let mut db = self.state.open()?;
        let (mut talk, until) = store::talk(&db, id)?;
        let left = Duration::from_millis((until - now_ms()).clamp(0, talk.timeout_ms) as u64);
        let until = Instant::now() + left;
        let result = self.answer(&mut db, &mut talk, until, id, holder);
        let (state, talk, reply) = match result {
            Ok(answer) if answer.stop == TOOL && !answer.calls.is_empty() => {
                let steps = talk.steps + 1;
                let reply =
                    json!({"calls": answer.calls, "steps": steps, "text": answer.text}).to_string();
                talk.steps = steps;
                talk.turns.push(Turn::Model {
                    text: answer.text,
                    raw: answer.raw,
                });
                talk.calls = answer.calls;
                ("tools", Some(&talk), reply)
            }
            Ok(answer) => (
                "done",
                None,
                serde_json::to_string(&answer).map_err(|_| "storage")?,
            ),
            Err(failure) => (
                "failed",
                None,
                serde_json::to_string(&failure).map_err(|_| "storage")?,
            ),
        };
        let large = || {
            let failure = Failure::new("tooLarge");
            serde_json::to_string(&failure).unwrap_or_default()
        };
        let kept = if reply.len() > send::MOST_TEXT {
            store::end(&db, id, holder, "failed", None, &large())
        } else {
            store::end(&db, id, holder, state, talk, &reply)
        };
        match kept {
            Err("tooLarge") => store::end(&db, id, holder, "failed", None, &large()),
            kept => kept,
        }
    }

    /// One answer. When it does not have the form that was asked for, the model
    /// hears so once.
    fn answer(
        &self,
        db: &mut Connection,
        talk: &mut Talk,
        until: Instant,
        id: &str,
        holder: &str,
    ) -> Result<Answer, Failure> {
        let mut first = self.once(db, talk, until, id, holder)?;
        let Some(form) = talk.shape.clone() else {
            return Ok(first);
        };
        let Some(wrong) = misfit(&form.schema, &mut first) else {
            return Ok(first);
        };
        if first.stop == END {
            let empty = first.raw.as_array().is_some_and(Vec::is_empty) || first.text.is_empty();
            let what = if wrong.is_empty() {
                "The answer".to_owned()
            } else {
                format!("The field {wrong}")
            };
            let word =
                format!("{what} does not fit the schema. Answer again with JSON that fits it.");
            if empty {
                // Two turns of the user in a row are fine, an empty one is not.
                talk.turns.push(Turn::User(word));
            } else {
                talk.turns.push(Turn::Model {
                    text: first.text,
                    raw: first.raw,
                });
                talk.turns.push(Turn::User(word));
            }
        }
        let mut second = self
            .once(db, talk, until, id, holder)
            .map_err(|mut failure| {
                failure.attempts += first.attempts;
                failure
            })?;
        second.attempts += first.attempts;
        match misfit(&form.schema, &mut second) {
            Some(field) if second.stop == END => Err(Failure {
                message: field,
                status: 200,
                request_id: second.request_id,
                attempts: second.attempts,
                ..Failure::new("shape")
            }),
            _ => Ok(second),
        }
    }

    fn once(
        &self,
        db: &mut Connection,
        talk: &Talk,
        until: Instant,
        id: &str,
        holder: &str,
    ) -> Result<Answer, Failure> {
        if self.faking(db).map_err(Failure::new)? {
            return fake::ask(db, talk);
        }
        let entry = self
            .entry(&talk.entry)
            .ok_or_else(|| Failure::new("notConfigured"))?;
        let mut beat = || store::hold(db, id, holder).unwrap_or(true);
        send::ask(entry, talk, until, &mut beat)
    }
}

/// The field that is wrong. Nothing when the answer fits, or when it ended for
/// another reason that the program should hear. The text of one that fits is
/// what was checked, without a word around it or a field that is there twice.
fn misfit(schema: &Value, answer: &mut Answer) -> Option<String> {
    match answer.stop {
        SCHEMA => Some(String::new()),
        END => {
            let Ok(value) = serde_json::from_str(&answer.last) else {
                return Some(String::new());
            };
            let wrong = shape::check(schema, &value).err();
            if wrong.is_none() {
                answer.text = value.to_string();
            }
            wrong
        }
        _ => None,
    }
}

#[cfg(test)]
#[path = "../../tests/ai_service.rs"]
mod tests;
