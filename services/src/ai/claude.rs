//! The Messages interface of Anthropic, as a stream.
use super::{
    settings::Entry,
    shape,
    talk::{Answer, Call, END, Failure, OTHER, REFUSED, SCHEMA, TOOL, Talk, Turn},
};
use serde_json::{Value, json};

pub(super) const ORIGIN: &str = "https://api.anthropic.com";
pub(super) const PATH: &str = "/v1/messages";
pub(super) const MODEL: &str = "claude-opus-5-6";
const VERSION: &str = "2026-10-21";
/// Lets the server try another model when a safety check stops the first one.
const FALLBACK: &str = "server-side-fallback-2026-07-01";

pub(super) fn headers(entry: &Entry, talk: &Talk) -> Vec<(&'static str, &'static str)> {
    let mut all = vec![("anthropic-version", VERSION)];
    if fallbacks(entry, &talk.model) {
        all.push(("anthropic-beta", FALLBACK));
    }
    all
}

/// Only some models have another one to fall back to. The entry can say it for
/// a model that is newer than this list.
fn fallbacks(entry: &Entry, model: &str) -> bool {
    entry.fallbacks.unwrap_or_else(|| {
        [
            "claude-fable-5",
            "claude-mythos-5",
            "claude-opus-5",
            "claude-sonnet-5-5",
            "claude-sonnet-5-6",
        ]
        .iter()
        .any(|known| model.starts_with(known))
    })
}

pub(super) fn body(entry: &Entry, talk: &Talk) -> Value {
    let turn = |turn: &Turn| match turn {
        Turn::User(text) => json!({"role": "user", "content": text}),
        Turn::Assistant(text) => json!({"role": "assistant", "content": text}),
        Turn::Model { raw, .. } => json!({"role": "assistant", "content": raw}),
        Turn::Results(all) => {
            let one = |one: &super::talk::Outcome| {
                let mut block =
                    json!({"type": "tool_result", "tool_use_id": one.id, "content": one.text});
                if one.error {
                    block["is_error"] = json!(true);
                }
                block
            };
            json!({"role": "user", "content": all.iter().map(one).collect::<Vec<_>>()})
        }
    };
    let mut body = json!({
        "model": talk.model,
        "max_tokens": talk.max_tokens,
        "stream": true,
        "messages": talk.turns.iter().map(turn).collect::<Vec<_>>()
    });
    if !talk.system.is_empty() {
        body["system"] = json!(talk.system);
    }
    if !talk.tools.is_empty() {
        let tool = |tool: &super::talk::Form| json!({"name": tool.name, "description": tool.about, "strict": true, "input_schema": shape::sent(&tool.schema)});
        body["tools"] = talk.tools.iter().map(tool).collect();
    }
    if let Some(form) = &talk.shape {
        let format = json!({"type": "json_schema", "schema": shape::sent(&form.schema)});
        body["output_config"] = json!({"format": format});
    }
    if fallbacks(entry, &talk.model) {
        body["fallbacks"] = json!("default");
    }
    body
}

/// Puts the events of one stream together.
#[derive(Default)]
pub(super) struct Stream {
    blocks: Vec<Value>,
    /// The input of a tool arrives as pieces of JSON.
    pieces: String,
    answer: Answer,
    stop: Option<String>,
    over: bool,
    pub(super) held: usize,
}

impl Stream {
    pub(super) fn event(&mut self, event: &Value) -> Result<(), Failure> {
        match event["type"].as_str().unwrap_or_default() {
            "message_start" => {
                let message = &event["message"];
                self.answer.model = message["model"].as_str().unwrap_or_default().to_owned();
                self.usage(&message["usage"]);
            }
            "content_block_start" => {
                self.pieces.clear();
                let block = &event["content_block"];
                if block["type"] == "fallback"
                    && let Some(model) = block["to"]["model"].as_str()
                {
                    self.answer.model = model.to_owned();
                }
                self.held += block.to_string().len();
                self.blocks.push(block.clone());
            }
            "content_block_delta" => self.delta(&event["delta"]),
            "content_block_stop" => {
                if let Some(block) = self.blocks.last_mut()
                    && block["type"] == "tool_use"
                    && !self.pieces.is_empty()
                {
                    block["input"] = serde_json::from_str(&self.pieces).unwrap_or(Value::Null);
                }
            }
            "message_delta" => {
                let delta = &event["delta"];
                if let Some(stop) = delta["stop_reason"].as_str() {
                    self.stop = Some(stop.to_owned());
                }
                let details = &delta["stop_details"];
                let words = ["category", "explanation"]
                    .map(|name| details[name].as_str().unwrap_or_default());
                self.answer.reason = words.join(": ").trim_matches([':', ' ']).to_owned();
                self.usage(&event["usage"]);
            }
            "message_stop" => self.over = true,
            "error" => {
                // The status that the same error has before the stream begins.
                let status = match event["error"]["type"].as_str().unwrap_or_default() {
                    "overloaded_error" => 529,
                    "rate_limit_error" => 429,
                    "timeout_error" => 504,
                    "invalid_request_error" => 400,
                    _ => 500,
                };
                return Err(super::send::answered(status, None, event));
            }
            // `ping`, and what a later version adds.
            _ => {}
        }
        Ok(())
    }

    fn delta(&mut self, delta: &Value) {
        let Some(block) = self.blocks.last_mut() else {
            return;
        };
        let mut add = |name: &str| {
            let more = delta[name].as_str().unwrap_or_default();
            self.held += more.len();
            match &mut block[name] {
                Value::String(text) => text.push_str(more),
                other => *other = json!(more),
            }
        };
        match delta["type"].as_str().unwrap_or_default() {
            "text_delta" => add("text"),
            "thinking_delta" => add("thinking"),
            "signature_delta" => add("signature"),
            "input_json_delta" => {
                let more = delta["partial_json"].as_str().unwrap_or_default();
                self.held += more.len();
                self.pieces.push_str(more);
            }
            _ => {}
        }
    }

    fn usage(&mut self, usage: &Value) {
        let count = |name: &str| usage[name].as_u64();
        if let Some(fresh) = count("input_tokens") {
            let cached = ["cache_read_input_tokens", "cache_creation_input_tokens"];
            self.answer.input_tokens = fresh + cached.into_iter().filter_map(count).sum::<u64>();
        }
        if let Some(made) = count("output_tokens") {
            self.answer.output_tokens = made;
        }
    }

    pub(super) fn over(&self) -> bool {
        self.over
    }

    pub(super) fn answer(self) -> Option<Answer> {
        let mut answer = self.answer;
        answer.stop = match self.stop.as_deref()? {
            "end_turn" | "stop_sequence" => END,
            "max_tokens" => "length",
            "model_context_window_exceeded" => "context",
            "tool_use" => TOOL,
            "refusal" => REFUSED,
            "schema_enforcement_failed" => SCHEMA,
            _ => OTHER,
        };
        let from = self
            .blocks
            .iter()
            .rposition(|block| block["type"] == "fallback");
        for (at, block) in self.blocks.iter().enumerate() {
            match block["type"].as_str() {
                Some("text") => {
                    let text = block["text"].as_str().unwrap_or_default();
                    answer.text.push_str(text);
                    answer.last = text.to_owned();
                }
                // A call of the model that was stopped is not for anybody.
                Some("tool_use") if from.is_none_or(|from| at > from) => answer.calls.push(Call {
                    id: block["id"].as_str()?.to_owned(),
                    name: block["name"].as_str()?.to_owned(),
                    input: block["input"].clone(),
                }),
                _ => {}
            }
        }
        // The server takes its own blocks back only as they were, and of the
        // model that was stopped only the text.
        let kept =
            self.blocks.into_iter().enumerate().filter(|(at, block)| {
                from.is_none_or(|from| *at >= from) || block["type"] == "text"
            });
        answer.raw = kept.map(|(_, block)| block).collect();
        Some(answer)
    }
}
