//! The chat completions interface that many servers offer, as a stream.
use super::{
    settings::Entry,
    shape,
    talk::{Answer, Call, END, Failure, Form, OTHER, Outcome, REFUSED, TOOL, Talk, Turn},
};
use serde_json::{Value, json};

pub(super) const PATH: &str = "/v1/chat/completions";

pub(super) fn body(entry: &Entry, talk: &Talk) -> Value {
    let mut messages = vec![];
    if !talk.system.is_empty() {
        messages.push(json!({"role": "system", "content": talk.system}));
    }
    for turn in &talk.turns {
        match turn {
            Turn::User(text) => messages.push(json!({"role": "user", "content": text})),
            Turn::Assistant(text) => messages.push(json!({"role": "assistant", "content": text})),
            Turn::Model { raw, .. } => messages.push(raw.clone()),
            Turn::Results(all) => messages.extend(all.iter().map(|one: &Outcome| {
                json!({"role": "tool", "tool_call_id": one.id, "content": one.text})
            })),
        }
    }
    // The newer models of OpenAI refuse the name that all others know.
    let limit = match entry.origin.as_str() {
        "https://api.openai.com" => "max_completion_tokens",
        _ => "max_tokens",
    };
    let mut body = json!({
        "model": talk.model,
        "stream": true,
        "stream_options": {"include_usage": true},
        "messages": messages
    });
    body[limit] = json!(talk.max_tokens);
    if !talk.tools.is_empty() {
        let tool = |tool: &Form| {
            let function = json!({"name": tool.name, "description": tool.about, "strict": true, "parameters": shape::sent(&tool.schema)});
            json!({"type": "function", "function": function})
        };
        body["tools"] = talk.tools.iter().map(tool).collect();
    }
    if let Some(form) = &talk.shape {
        let schema =
            json!({"name": form.name, "strict": true, "schema": shape::sent(&form.schema)});
        body["response_format"] = json!({"type": "json_schema", "json_schema": schema});
    }
    body
}

#[derive(Default)]
struct Piece {
    id: String,
    name: String,
    arguments: String,
}

#[derive(Default)]
pub(super) struct Stream {
    answer: Answer,
    calls: Vec<Piece>,
    stop: Option<String>,
    refused: bool,
    over: bool,
    pub(super) held: usize,
}

impl Stream {
    pub(super) fn event(&mut self, event: &Value) -> Result<(), Failure> {
        if event["error"].is_object() {
            let status = event["error"]["code"]
                .as_u64()
                .and_then(|n| u16::try_from(n).ok());
            let status = status.filter(|n| (400..600).contains(n)).unwrap_or(500);
            return Err(super::send::answered(status, None, event));
        }
        if let Some(model) = event["model"].as_str() {
            self.answer.model = model.to_owned();
        }
        let usage = |name: &str| event["usage"][name].as_u64();
        self.answer.input_tokens = usage("prompt_tokens").unwrap_or(self.answer.input_tokens);
        self.answer.output_tokens = usage("completion_tokens").unwrap_or(self.answer.output_tokens);
        let choice = &event["choices"][0];
        let delta = &choice["delta"];
        let content = delta["content"].as_str().unwrap_or_default();
        self.held += content.len();
        self.answer.text.push_str(content);
        if let Some(text) = delta["refusal"].as_str() {
            self.refused = true;
            self.held += text.len();
            self.answer.reason.push_str(text);
        }
        for call in delta["tool_calls"].as_array().into_iter().flatten() {
            let at = call["index"].as_u64().unwrap_or(0) as usize;
            // Never as many as a wrong index says.
            if at > self.calls.len() || at >= 256 {
                return Err(Failure::new("protocol"));
            }
            if at == self.calls.len() {
                self.calls.push(Piece::default());
            }
            let piece = &mut self.calls[at];
            let mut text = |value: &Value| {
                let text = value.as_str().unwrap_or_default().to_owned();
                self.held += text.len();
                text
            };
            piece.id.push_str(&text(&call["id"]));
            piece.name.push_str(&text(&call["function"]["name"]));
            piece
                .arguments
                .push_str(&text(&call["function"]["arguments"]));
        }
        if let Some(stop) = choice["finish_reason"].as_str() {
            self.stop = Some(stop.to_owned());
        }
        Ok(())
    }

    /// `[DONE]`.
    pub(super) fn done(&mut self) {
        self.over = true;
    }

    pub(super) fn over(&self) -> bool {
        self.over
    }

    pub(super) fn answer(self) -> Option<Answer> {
        let mut answer = self.answer;
        answer.stop = match self.stop.as_deref()? {
            _ if self.refused => REFUSED,
            "content_filter" => REFUSED,
            // Some servers say `stop` for calls too.
            "tool_calls" | "function_call" => TOOL,
            "stop" if !self.calls.is_empty() => TOOL,
            "stop" => END,
            "length" => "length",
            _ => OTHER,
        };
        answer.last = answer.text.clone();
        let mut message = json!({"role": "assistant", "content": answer.text});
        if !self.calls.is_empty() {
            let call = |piece: &Piece| {
                let function = json!({"name": piece.name, "arguments": piece.arguments});
                json!({"id": piece.id, "type": "function", "function": function})
            };
            message["tool_calls"] = self.calls.iter().map(call).collect();
        }
        answer.raw = message;
        let call = |piece: Piece| Call {
            id: piece.id,
            name: piece.name,
            input: serde_json::from_str(&piece.arguments).unwrap_or(Value::Null),
        };
        answer.calls = self.calls.into_iter().map(call).collect();
        Some(answer)
    }
}
