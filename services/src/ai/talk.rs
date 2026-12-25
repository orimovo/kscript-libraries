//! A question with everything said so far, and what came back.
use super::shape;
use serde::{Deserialize, Serialize};
use serde_json::Value;

const MOST_TURNS: usize = 1024;
const MOST_TOOLS: usize = 64;
/// With the calls and results of every step.
const MOST_KEPT: usize = 8 << 20;

/// As the program sends it.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(super) struct Request {
    #[serde(default)]
    pub system: String,
    pub messages: Vec<Said>,
    pub max_tokens: Option<u32>,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub tools: Vec<Form>,
    pub shape: Option<Form>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Said {
    role: Role,
    content: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Role {
    User,
    Assistant,
}

/// A tool, or the fields of an answer.
#[derive(Serialize, Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub(super) struct Form {
    pub name: String,
    #[serde(default)]
    pub about: String,
    pub schema: Value,
}

impl Form {
    fn sound(&self) -> bool {
        (1..=64).contains(&self.name.len())
            && self
                .name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_')
            && self.about.len() <= 4096
            && self.schema["type"] == "object"
            && shape::sound(&self.schema)
    }
}

/// Only ever added to: a server may refuse a conversation that was changed.
#[derive(Serialize, Deserialize, Clone)]
#[serde(rename_all = "lowercase")]
pub(super) enum Turn {
    User(String),
    /// Said by the program for the model.
    Assistant(String),
    /// Said by the model, in the form of its server.
    Model {
        text: String,
        raw: Value,
    },
    Results(Vec<Outcome>),
}

#[derive(Serialize, Deserialize, Clone)]
pub(super) struct Outcome {
    pub id: String,
    pub name: String,
    pub text: String,
    pub error: bool,
}

#[derive(Serialize, Deserialize, Clone)]
pub(super) struct Call {
    pub id: String,
    pub name: String,
    /// Null when the model wrote something that is no JSON.
    pub input: Value,
}

/// What the state file keeps of a question while it is open.
#[derive(Serialize, Deserialize, Clone)]
pub(super) struct Talk {
    pub entry: String,
    pub model: String,
    pub system: String,
    pub max_tokens: u32,
    pub tools: Vec<Form>,
    pub shape: Option<Form>,
    pub turns: Vec<Turn>,
    pub timeout_ms: i64,
    pub retries: u32,
    pub steps: u32,
    /// Asked by the model and not answered yet.
    pub calls: Vec<Call>,
}

impl Request {
    pub(super) fn sound(&self) -> bool {
        let last = self
            .messages
            .last()
            .is_some_and(|said| matches!(said.role, Role::User));
        let mut names: Vec<_> = self.tools.iter().map(|tool| &tool.name).collect();
        names.sort_unstable();
        names.dedup();
        last && self.messages.len() <= MOST_TURNS
            && self
                .messages
                .iter()
                .all(|said| !said.content.trim().is_empty())
            && self.tools.len() <= MOST_TOOLS
            && names.len() == self.tools.len()
            && self.tools.iter().chain(&self.shape).all(Form::sound)
    }

    pub(super) fn talk(self, entry: String, model: String, max_tokens: u32) -> Talk {
        let turn = |said: Said| match said.role {
            Role::User => Turn::User(said.content),
            Role::Assistant => Turn::Assistant(said.content),
        };
        Talk {
            entry,
            model,
            system: self.system,
            max_tokens,
            tools: self.tools,
            shape: self.shape,
            turns: self.messages.into_iter().map(turn).collect(),
            timeout_ms: 0,
            retries: 0,
            steps: 0,
            calls: vec![],
        }
    }
}

impl Talk {
    pub(super) fn json(&self) -> Result<String, &'static str> {
        let text = serde_json::to_string(self).map_err(|_| "input")?;
        if text.len() > MOST_KEPT {
            return Err("tooLarge");
        }
        Ok(text)
    }
}

/// Why an answer ended, in the words of the library.
pub(super) const END: &str = "end";
pub(super) const TOOL: &str = "tool";
pub(super) const REFUSED: &str = "refused";
pub(super) const SCHEMA: &str = "schema";
pub(super) const OTHER: &str = "other";

/// One complete answer of a model.
#[derive(Serialize, Clone, Default)]
#[serde(rename_all = "camelCase")]
pub(super) struct Answer {
    pub text: String,
    pub stop: &'static str,
    pub model: String,
    pub input_tokens: u64,
    pub output_tokens: u64,
    pub request_id: String,
    pub attempts: u32,
    /// Why it was refused, when the server says so.
    pub reason: String,
    /// The part of the text that has the fields of a shape.
    #[serde(skip)]
    pub last: String,
    #[serde(skip)]
    pub calls: Vec<Call>,
    #[serde(skip)]
    pub raw: Value,
}

/// Why there is no answer.
#[derive(Serialize, Clone, Default, Debug)]
#[serde(rename_all = "camelCase")]
pub(super) struct Failure {
    pub code: &'static str,
    pub status: u16,
    pub message: String,
    pub request_id: String,
    pub attempts: u32,
    /// The same request may go well a moment later.
    #[serde(skip)]
    pub again: bool,
    /// As the server asks, in milliseconds.
    #[serde(skip)]
    pub after: Option<u64>,
}

impl Failure {
    pub(super) fn new(code: &'static str) -> Self {
        Self {
            code,
            ..Self::default()
        }
    }

    pub(super) fn retry(code: &'static str) -> Self {
        Self {
            again: true,
            ..Self::new(code)
        }
    }
}
