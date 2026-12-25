//! Answers of a test in place of a model.
use super::{
    store,
    talk::{Answer, Call, END, Failure, TOOL, Talk, Turn},
};
use rusqlite::Connection;
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Script {
    #[serde(default)]
    text: Option<String>,
    #[serde(default)]
    shape: Option<Value>,
    #[serde(default)]
    calls: Vec<Planned>,
    #[serde(default)]
    stop: Option<String>,
    #[serde(default)]
    fails: Option<String>,
    #[serde(default, rename = "when")]
    _when: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Planned {
    name: String,
    input: Value,
}

/// With the status that a server would have sent.
const FAILURES: [(&str, u16); 14] = [
    ("input", 400),
    ("auth", 401),
    ("billing", 402),
    ("permission", 403),
    ("notFound", 404),
    ("tooLarge", 413),
    ("rateLimit", 429),
    ("spendLimit", 429),
    ("server", 500),
    ("timeout", 504),
    ("overloaded", 529),
    ("network", 0),
    ("protocol", 200),
    ("lost", 0),
];
const STOPS: [&str; 6] = [END, "length", "context", "refused", "schema", "other"];

pub(super) fn sound(answer: &Value) -> bool {
    let Ok(script) = Script::deserialize(answer) else {
        return false;
    };
    let kinds = [
        script.text.is_some(),
        script.shape.is_some(),
        !script.calls.is_empty(),
        script.fails.is_some(),
    ];
    kinds.into_iter().filter(|kind| *kind).count() == 1
        && script
            .fails
            .is_none_or(|code| FAILURES.iter().any(|(known, _)| *known == code))
        && script
            .stop
            .is_none_or(|stop| script.text.is_some() && STOPS.contains(&stop.as_str()))
        && script.calls.iter().all(|call| call.input.is_object())
}

pub(super) fn ask(db: &mut Connection, talk: &Talk) -> Result<Answer, Failure> {
    let turn = |turn: &Turn| match turn {
        Turn::User(text) => json!({"role": "user", "content": text}),
        Turn::Assistant(text) | Turn::Model { text, .. } => {
            json!({"role": "assistant", "content": text})
        }
        Turn::Results(all) => {
            let text: Vec<&str> = all.iter().map(|one| one.text.as_str()).collect();
            json!({"role": "tool", "content": text.join("\n")})
        }
    };
    let asked = json!({
        "entry": talk.entry,
        "model": talk.model,
        "system": talk.system,
        "messages": talk.turns.iter().map(turn).collect::<Vec<_>>(),
        "tools": talk.tools.iter().map(|tool| &tool.name).collect::<Vec<_>>(),
        "shape": talk.shape.as_ref().map(|form| &form.name)
    });
    let last = talk.turns.iter().rev().find_map(|turn| match turn {
        Turn::User(text) => Some(text.as_str()),
        _ => None,
    });
    let answer = store::play(db, &asked, last.unwrap_or_default()).map_err(Failure::new)?;
    let answer = answer.ok_or_else(|| Failure::new("fake"))?;
    let script = Script::deserialize(&answer).map_err(|_| Failure::new("fake"))?;
    if let Some(code) = script.fails {
        let known = FAILURES.into_iter().find(|(known, _)| *known == code);
        let (code, status) = known.unwrap_or(("fake", 0));
        return Err(Failure {
            status,
            attempts: 1,
            ..Failure::new(code)
        });
    }
    let text = match (script.text, script.shape) {
        (Some(text), _) => text,
        (None, Some(shape)) => shape.to_string(),
        _ => String::new(),
    };
    let stop = script
        .stop
        .and_then(|stop| STOPS.into_iter().find(|known| *known == stop));
    let call = |(at, call): (usize, Planned)| Call {
        id: format!("fake_{}_{at}", talk.steps),
        name: call.name,
        input: call.input,
    };
    let calls: Vec<Call> = script.calls.into_iter().enumerate().map(call).collect();
    Ok(Answer {
        last: text.clone(),
        raw: json!(text),
        text,
        stop: if calls.is_empty() {
            stop.unwrap_or(END)
        } else {
            TOOL
        },
        model: talk.model.clone(),
        attempts: 1,
        calls,
        ..Answer::default()
    })
}
