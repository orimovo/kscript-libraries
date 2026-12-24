//! The chat interface of Ollama, one object a line.
use super::{
    settings::Entry,
    shape,
    talk::{Answer, Call, END, Failure, Form, OTHER, TOOL, Talk, Turn},
};
use serde_json::{Value, json};

pub(super) const ORIGIN: &str = "http://127.0.0.1:11434";
pub(super) const PATH: &str = "/api/chat";

pub(super) fn body(entry: &Entry, talk: &Talk) -> Value {
    let mut system = talk.system.clone();
    if let Some(form) = &talk.shape {
        // `format` only limits what can be written. The words say what it is for.
        let schema = shape::sent(&form.schema);
        system = format!("{system}\n\nAnswer only with JSON of this schema: {schema}")
            .trim()
            .to_owned();
    }
    let mut messages = vec![];
    if !system.is_empty() {
        messages.push(json!({"role": "system", "content": system}));
    }
    for turn in &talk.turns {
        match turn {
            Turn::User(text) => messages.push(json!({"role": "user", "content": text})),
            Turn::Assistant(text) => messages.push(json!({"role": "assistant", "content": text})),
            Turn::Model { raw, .. } => messages.push(raw.clone()),
            Turn::Results(all) => messages
                .extend(all.iter().map(
                    |one| json!({"role": "tool", "tool_name": one.name, "content": one.text}),
                )),
        }
    }
    let mut body = json!({
        "model": talk.model,
        "stream": true,
        "options": {"num_predict": talk.max_tokens},
        "messages": messages
    });
    if let Some(context) = entry.context {
        body["options"]["num_ctx"] = json!(context);
    }
    if !talk.tools.is_empty() {
        let tool = |tool: &Form| {
            let function = json!({"name": tool.name, "description": tool.about, "parameters": shape::sent(&tool.schema)});
            json!({"type": "function", "function": function})
        };
        body["tools"] = talk.tools.iter().map(tool).collect();
    } else if let Some(form) = &talk.shape {
        // With tools it would keep the model from calling one.
        body["format"] = shape::sent(&form.schema);
    }
    body
}

#[derive(Default)]
pub(super) struct Stream {
    answer: Answer,
    raw: Vec<Value>,
    stop: String,
    over: bool,
    pub(super) held: usize,
}

impl Stream {
    pub(super) fn event(&mut self, event: &Value) -> Result<(), Failure> {
        if event["error"].is_string() {
            return Err(super::send::answered(500, None, event));
        }
        if let Some(model) = event["model"].as_str() {
            self.answer.model = model.to_owned();
        }
        let message = &event["message"];
        let content = message["content"].as_str().unwrap_or_default();
        self.held += content.len();
        self.answer.text.push_str(content);
        for call in message["tool_calls"].as_array().into_iter().flatten() {
            self.held += call.to_string().len();
            self.raw.push(call.clone());
        }
        if event["done"] == true {
            self.over = true;
            self.stop = event["done_reason"].as_str().unwrap_or("stop").to_owned();
            self.answer.input_tokens = event["prompt_eval_count"].as_u64().unwrap_or(0);
            self.answer.output_tokens = event["eval_count"].as_u64().unwrap_or(0);
        }
        Ok(())
    }

    pub(super) fn over(&self) -> bool {
        self.over
    }

    pub(super) fn answer(self) -> Option<Answer> {
        let mut answer = self.answer;
        answer.stop = match self.stop.as_str() {
            "stop" if !self.raw.is_empty() => TOOL,
            "stop" => END,
            "length" => "length",
            _ => OTHER,
        };
        answer.last = answer.text.clone();
        // It gives its calls no name of their own.
        let call = |(at, call): (usize, &Value)| Call {
            id: format!("call_{at}"),
            name: call["function"]["name"]
                .as_str()
                .unwrap_or_default()
                .to_owned(),
            input: call["function"]["arguments"].clone(),
        };
        answer.calls = self.raw.iter().enumerate().map(call).collect();
        answer.raw = json!({"role": "assistant", "content": answer.text});
        if !self.raw.is_empty() {
            answer.raw["tool_calls"] = json!(self.raw);
        }
        Some(answer)
    }
}
