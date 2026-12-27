//! One request to a model, tried again where that can help.
use super::{
    claude, completions, ollama,
    settings::{Adapter, Entry, Key},
    talk::{Answer, Failure, Talk},
};
use crate::client;
use reqwest::{Response, header::HeaderMap};
use serde_json::Value;
use std::{
    future::Future,
    pin::pin,
    time::{Duration, Instant},
};

const CONNECT: Duration = Duration::from_secs(10);
/// How often `beat` is asked whether anybody still wants the answer.
const BEAT: Duration = Duration::from_secs(1);
const LONGEST_PAUSE: u64 = 60_000;
/// One line of a stream, and the whole of it with everything around the text.
const MOST_LINE: usize = 4 << 20;
const MOST_STREAM: usize = 256 << 20;
/// With room for what else goes into one frame.
pub(super) const MOST_TEXT: usize = 1_000_000;
/// Everything of one answer that is held until it ends, with its calls and what
/// the model thought.
const MOST_HELD: usize = 4 << 20;
/// Calls in one answer. A program runs each of them.
const MOST_CALLS: usize = 128;
const MOST_ERROR: usize = 64 * 1024;
const MOST_MESSAGE: usize = 500;

enum Stream {
    Claude(claude::Stream),
    Completions(completions::Stream),
    Ollama(ollama::Stream),
}

impl Stream {
    fn new(adapter: Adapter) -> Self {
        match adapter {
            Adapter::Claude => Self::Claude(Default::default()),
            Adapter::Completions => Self::Completions(Default::default()),
            Adapter::Ollama | Adapter::Fake => Self::Ollama(Default::default()),
        }
    }

    fn line(&mut self, line: &str) -> Result<(), Failure> {
        let line = line.trim_end_matches('\r');
        let data = match self {
            Self::Ollama(_) => line,
            // An event has its data in one line. Its name is in there too.
            _ => match line.strip_prefix("data:") {
                Some(data) => data.trim_start(),
                None => return Ok(()),
            },
        };
        if data.is_empty() {
            return Ok(());
        }
        if let Self::Completions(stream) = self
            && data == "[DONE]"
        {
            stream.done();
            return Ok(());
        }
        let event: Value = serde_json::from_str(data).map_err(|_| Failure::new("protocol"))?;
        match self {
            Self::Claude(stream) => stream.event(&event),
            Self::Completions(stream) => stream.event(&event),
            Self::Ollama(stream) => stream.event(&event),
        }
    }

    fn over(&self) -> bool {
        match self {
            Self::Claude(stream) => stream.over(),
            Self::Completions(stream) => stream.over(),
            Self::Ollama(stream) => stream.over(),
        }
    }

    /// The bytes that wait in here for the end.
    fn held(&self) -> usize {
        match self {
            Self::Claude(stream) => stream.held,
            Self::Completions(stream) => stream.held,
            Self::Ollama(stream) => stream.held,
        }
    }

    fn answer(self) -> Option<Answer> {
        match self {
            Self::Claude(stream) => stream.answer(),
            Self::Completions(stream) => stream.answer(),
            Self::Ollama(stream) => stream.answer(),
        }
    }
}

/// The answer to `talk`, or the last failure. All tries together end at
/// `until`. `beat` says each second whether the work goes on.
pub(super) fn ask(
    entry: &Entry,
    talk: &Talk,
    until: Instant,
    beat: &mut dyn FnMut() -> bool,
) -> Result<Answer, Failure> {
    let unavailable = |_| Failure::new("unavailable");
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .max_blocking_threads(2)
        .build()
        .map_err(|_| Failure::new("unavailable"))?;
    let http = client::http_client()
        .connect_timeout(CONNECT)
        .build()
        .map_err(unavailable)?;
    let result = runtime.block_on(async {
        let mut attempts = 0;
        let mut renewed = false;
        loop {
            attempts += 1;
            let key = key(entry)?;
            let once = attend(once(&http, entry, talk, &key), until, beat).await;
            let mut failure = match once.and_then(|result| result) {
                Ok(mut answer) => {
                    answer.attempts = attempts;
                    return Ok(answer);
                }
                Err(failure) => failure,
            };
            failure.attempts = attempts;
            failure.message = tidy(&failure.message, &key);
            failure.request_id = tidy(&failure.request_id, &key);
            if let Key::Ant(ant) = &entry.key
                && failure.status == 401
                && !renewed
            {
                ant.forget(&key);
                renewed = true;
                continue;
            }
            // The renewed sign-in does not use up a try.
            let tries = attempts - u32::from(renewed);
            let pause = failure
                .after
                .unwrap_or_else(|| (500_u64 << (tries - 1).min(4)).min(8000));
            let pause = Duration::from_millis(pause);
            if !failure.again
                || tries > talk.retries
                || pause > Duration::from_millis(LONGEST_PAUSE)
                || Instant::now() + pause >= until
            {
                return Err(failure);
            }
            if let Err(mut other) = attend(tokio::time::sleep(pause), until, beat).await {
                other.attempts = attempts;
                return Err(other);
            }
        }
    });
    // An OS resolver call may outlive its deadline.
    runtime.shutdown_background();
    result
}

fn key(entry: &Entry) -> Result<String, Failure> {
    match &entry.key {
        Key::None => Ok(String::new()),
        Key::Secret(secret) => {
            let key = secret.read().map_err(Failure::new)?;
            if client::header(&key) {
                Ok(key)
            } else {
                Err(Failure::new("configuration"))
            }
        }
        Key::Ant(ant) => ant.token().map_err(Failure::new),
    }
}

async fn attend<T>(
    work: impl Future<Output = T>,
    until: Instant,
    beat: &mut dyn FnMut() -> bool,
) -> Result<T, Failure> {
    let mut work = pin!(work);
    loop {
        let left = until.saturating_duration_since(Instant::now());
        if let Ok(done) = tokio::time::timeout(left.min(BEAT), work.as_mut()).await {
            return Ok(done);
        }
        if Instant::now() >= until {
            return Err(Failure::new("timeout"));
        }
        if !beat() {
            return Err(Failure::new("gone"));
        }
    }
}

async fn once(
    http: &reqwest::Client,
    entry: &Entry,
    talk: &Talk,
    key: &str,
) -> Result<Answer, Failure> {
    let body = match entry.adapter {
        Adapter::Claude => claude::body(entry, talk),
        Adapter::Completions => completions::body(entry, talk),
        Adapter::Ollama | Adapter::Fake => ollama::body(entry, talk),
    };
    let mut request = http
        .post(format!("{}{}", entry.origin, entry.path))
        .header("content-type", "application/json")
        .body(body.to_string());
    if entry.adapter == Adapter::Claude {
        for (name, value) in claude::headers(entry, talk) {
            request = request.header(name, value);
        }
    }
    request = match (&entry.key, entry.adapter) {
        (Key::None, _) => request,
        (Key::Secret(_), Adapter::Claude) => request.header("x-api-key", key),
        _ => request.bearer_auth(key),
    };
    let mut response = request.send().await.map_err(|error| {
        // A certificate that is not trusted is not better a second later.
        if client::unreached(&error) == "tls" {
            Failure {
                message: "The certificate of the server is not trusted".into(),
                ..Failure::new("network")
            }
        } else {
            Failure::retry("network")
        }
    })?;
    let status = response.status().as_u16();
    let id = ["request-id", "x-request-id"];
    let id = id
        .into_iter()
        .find_map(|name| response.headers().get(name)?.to_str().ok());
    let id = id.unwrap_or_default().to_owned();
    if status != 200 {
        let headers = response.headers().clone();
        let body = most(&mut response, MOST_ERROR).await;
        let body = serde_json::from_slice(&body).unwrap_or(Value::Null);
        let mut failure = answered(status, Some(&headers), &body);
        if !id.is_empty() {
            failure.request_id = id;
        }
        return Err(failure);
    }
    // One document although a stream was asked for.
    let kind = response
        .headers()
        .get("content-type")
        .and_then(|kind| kind.to_str().ok());
    if entry.adapter != Adapter::Ollama
        && kind.is_some_and(|kind| kind.starts_with("application/json"))
    {
        return Err(Failure {
            request_id: id,
            ..Failure::new("protocol")
        });
    }
    let named = |mut failure: Failure| {
        if failure.request_id.is_empty() {
            failure.request_id.clone_from(&id);
        }
        failure
    };
    let mut answer = read(&mut response, entry.adapter).await.map_err(named)?;
    answer.request_id = tidy(&id, key);
    answer.reason = tidy(&answer.reason, key);
    answer.model = tidy(&answer.model, key);
    if answer.model.is_empty() {
        answer.model.clone_from(&talk.model);
    }
    Ok(answer)
}

/// The start of a body, as far as it comes.
async fn most(response: &mut Response, most: usize) -> Vec<u8> {
    let mut data = vec![];
    while let Ok(Some(chunk)) = response.chunk().await {
        data.extend_from_slice(&chunk);
        if data.len() >= most {
            data.truncate(most);
            break;
        }
    }
    data
}

async fn read(response: &mut Response, adapter: Adapter) -> Result<Answer, Failure> {
    let mut stream = Stream::new(adapter);
    let mut rest: Vec<u8> = vec![];
    let mut total = 0;
    while !stream.over() {
        let Some(chunk) = response
            .chunk()
            .await
            .map_err(|_| Failure::retry("network"))?
        else {
            break;
        };
        total += chunk.len();
        for part in chunk.split_inclusive(|&b| b == b'\n') {
            rest.extend_from_slice(part);
            if rest.len() > MOST_LINE || total > MOST_STREAM {
                return Err(Failure::new("tooLarge"));
            }
            if part.ends_with(b"\n") {
                let line = std::str::from_utf8(&rest[..rest.len() - 1]);
                stream.line(line.map_err(|_| Failure::new("protocol"))?)?;
                if stream.held() > MOST_HELD {
                    return Err(Failure::new("tooLarge"));
                }
                rest.clear();
            }
        }
    }
    if !stream.over() && !rest.is_empty() {
        let line = std::str::from_utf8(&rest).map_err(|_| Failure::retry("network"))?;
        // Half a line is a connection that broke.
        stream.line(line).map_err(|failure| {
            if failure.code == "protocol" {
                Failure::retry("network")
            } else {
                failure
            }
        })?;
    }
    let over = stream.over();
    let answer = stream.answer();
    // Some servers close without `[DONE]`. A reason to stop is enough of them.
    let whole = over || adapter == Adapter::Completions;
    match answer {
        Some(answer) if whole && answer.calls.len() > MOST_CALLS => Err(Failure::new("protocol")),
        Some(answer) if whole => Ok(answer),
        // It ended well and says nothing that is known.
        None if over => Err(Failure::new("protocol")),
        _ => Err(Failure::retry("network")),
    }
}

/// What a server says instead of an answer.
pub(super) fn answered(status: u16, headers: Option<&HeaderMap>, body: &Value) -> Failure {
    let error = &body["error"];
    let kind = error["type"].as_str().unwrap_or_default();
    // Two places, by the maker of the server.
    let detail = error["details"]["error_code"]
        .as_str()
        .or(error["code"].as_str());
    let detail = detail.unwrap_or_default();
    let text = error["message"]
        .as_str()
        .or(error.as_str())
        .unwrap_or_default();
    let spent = ["enforced_spend_limit_reached", "insufficient_quota"].contains(&detail);
    let long = detail == "context_length_exceeded" || text.starts_with("prompt is too long");
    let code = match (kind, status) {
        _ if spent => "spendLimit",
        (_, 400) if long => "tooLarge",
        ("authentication_error", _) | (_, 401) => "auth",
        ("billing_error", _) | (_, 402) => "billing",
        ("permission_error", _) | (_, 403) => "permission",
        ("not_found_error", _) | (_, 404) => "notFound",
        ("request_too_large", _) | (_, 413) => "tooLarge",
        ("rate_limit_error", _) | (_, 429) => "rateLimit",
        ("overloaded_error", _) | (_, 503 | 529) => "overloaded",
        ("timeout_error", _) | (_, 408 | 504) => "timeout",
        (_, 400 | 422) => "input",
        (_, 409 | 500..) => "server",
        _ => "protocol",
    };
    let header = |name: &str| headers.and_then(|all| all.get(name)?.to_str().ok());
    let again = match header("x-should-retry") {
        Some("true") => true,
        Some("false") => false,
        _ => matches!(status, 408 | 409 | 429 | 500..),
    };
    let after = header("retry-after-ms").and_then(|text| text.parse::<u64>().ok());
    let seconds = header("retry-after").and_then(|text| text.trim().parse::<f64>().ok());
    let seconds = seconds
        .filter(|n| (0.0..1e9).contains(n))
        .map(|n| (n * 1000.0) as u64);
    Failure {
        code,
        status,
        message: text.to_owned(),
        request_id: body["request_id"].as_str().unwrap_or_default().to_owned(),
        attempts: 0,
        again: again && !spent,
        after: after.or(seconds),
    }
}

/// Words of a server for a person: without the key, on one line and short.
pub(super) fn tidy(text: &str, key: &str) -> String {
    // Taken out before the cut, or its start could stay at the end.
    let text = if key.is_empty() {
        text.to_owned()
    } else {
        text.replace(key, "[hidden]")
    };
    text.chars()
        .filter(|c| !c.is_control() && !crate::mail::hides(*c))
        .take(MOST_MESSAGE)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn of(adapter: Adapter, lines: &str) -> Result<Option<Answer>, Failure> {
        let mut stream = Stream::new(adapter);
        for line in lines.lines() {
            stream.line(line)?;
        }
        Ok(if stream.over() { stream.answer() } else { None })
    }

    fn events(all: &[Value]) -> String {
        all.iter()
            .map(|one| format!("event: x\ndata: {one}\n\n"))
            .collect()
    }

    #[test]
    fn a_stream_of_claude_becomes_one_answer() {
        let answer = of(Adapter::Claude, &events(&[
            json!({"type": "message_start", "message": {"model": "m", "usage": {"input_tokens": 5, "cache_read_input_tokens": 2, "output_tokens": 1}}}),
            json!({"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
            json!({"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}}),
            json!({"type": "content_block_stop", "index": 0}),
            json!({"type": "ping"}),
            json!({"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}}),
            json!({"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hel"}}),
            json!({"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "lo"}}),
            json!({"type": "content_block_stop", "index": 1}),
            json!({"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "t1", "name": "Look", "input": {}}}),
            json!({"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": "{\"id\""}}),
            json!({"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": ":7}"}}),
            json!({"type": "content_block_stop", "index": 2}),
            json!({"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 9}}),
            json!({"type": "message_stop"}),
        ])).unwrap().unwrap();
        assert_eq!((answer.text.as_str(), answer.stop), ("Hello", "tool"));
        assert_eq!((answer.input_tokens, answer.output_tokens), (7, 9));
        assert_eq!(answer.calls[0].input, json!({"id": 7}));
        // Goes back as it came.
        assert_eq!(
            answer.raw,
            json!([
                {"type": "thinking", "thinking": "", "signature": "sig"},
                {"type": "text", "text": "Hello"},
                {"type": "tool_use", "id": "t1", "name": "Look", "input": {"id": 7}}
            ])
        );
    }

    #[test]
    fn a_second_model_takes_over_without_the_calls_of_the_first() {
        let block = |index: u32, block: Value| json!({"type": "content_block_start", "index": index, "content_block": block});
        let fallback = json!({"type": "fallback", "from": {"model": "a"}, "to": {"model": "b"}});
        let answer = of(Adapter::Claude, &events(&[
            json!({"type": "message_start", "message": {"model": "a", "usage": {}}}),
            block(0, json!({"type": "thinking", "thinking": "x", "signature": "s"})),
            block(1, json!({"type": "text", "text": "One. "})),
            block(2, json!({"type": "tool_use", "id": "t1", "name": "Pay", "input": {}})),
            block(3, fallback.clone()),
            block(4, json!({"type": "text", "text": "Two."})),
            json!({"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1}}),
            json!({"type": "message_stop"}),
        ])).unwrap().unwrap();
        assert!(answer.calls.is_empty());
        assert_eq!((answer.model.as_str(), answer.last.as_str()), ("b", "Two."));
        assert_eq!(
            answer.raw,
            json!([{"type": "text", "text": "One. "}, fallback, {"type": "text", "text": "Two."}])
        );
    }

    #[test]
    fn every_reason_to_stop_is_told_apart() {
        let claude = |stop: &str| {
            events(&[
                json!({"type": "message_delta", "delta": {"stop_reason": stop, "stop_details": {"type": "refusal", "category": "bio", "explanation": null}}}),
                json!({"type": "message_stop"}),
            ])
        };
        let chat = |stop: &str| {
            format!(
                "data: {}\n\ndata: [DONE]\n",
                json!({"choices": [{"delta": {"content": "a"}, "finish_reason": stop}]})
            )
        };
        let ollama = |stop: &str| {
            json!({"message": {"content": "a"}, "done": true, "done_reason": stop}).to_string()
        };
        /// An adapter, the reply it gives for a stop reason, and what each reason means.
        type Case<'a> = (
            Adapter,
            &'a dyn Fn(&str) -> String,
            &'a [(&'a str, &'a str)],
        );
        let table: [Case; 3] = [
            (
                Adapter::Claude,
                &claude,
                &[
                    ("end_turn", "end"),
                    ("stop_sequence", "end"),
                    ("max_tokens", "length"),
                    ("tool_use", "tool"),
                    ("refusal", "refused"),
                    ("model_context_window_exceeded", "context"),
                    ("schema_enforcement_failed", "schema"),
                    ("pause_turn", "other"),
                    ("new_one", "other"),
                ],
            ),
            (
                Adapter::Completions,
                &chat,
                &[
                    ("stop", "end"),
                    ("length", "length"),
                    ("content_filter", "refused"),
                    ("tool_calls", "tool"),
                    ("new_one", "other"),
                ],
            ),
            (
                Adapter::Ollama,
                &ollama,
                &[("stop", "end"), ("length", "length"), ("load", "other")],
            ),
        ];
        for (adapter, lines, stops) in table {
            for (theirs, ours) in stops {
                let answer = of(adapter, &lines(theirs)).unwrap().unwrap();
                assert_eq!(answer.stop, *ours, "{theirs}");
            }
        }
        assert_eq!(
            of(Adapter::Claude, &claude("refusal"))
                .unwrap()
                .unwrap()
                .reason,
            "bio"
        );
        // Without the last event the answer was cut off.
        let cut = claude("end_turn").replace("message_stop", "ping");
        assert!(of(Adapter::Claude, &cut).unwrap().is_none());
        let failed = events(&[
            json!({"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}),
        ]);
        let failure = of(Adapter::Claude, &failed).err().unwrap();
        assert_eq!((failure.code, failure.again), ("overloaded", true));
    }

    #[test]
    fn a_failure_says_what_kind_it_is_and_whether_to_try_again() {
        let headers = |all: &[(&'static str, &'static str)]| {
            let mut map = HeaderMap::new();
            for (name, value) in all {
                map.insert(*name, value.parse().unwrap());
            }
            map
        };
        let table = [
            (400, "invalid_request_error", "input", false),
            (401, "authentication_error", "auth", false),
            (402, "billing_error", "billing", false),
            (403, "permission_error", "permission", false),
            (404, "not_found_error", "notFound", false),
            (408, "", "timeout", true),
            (409, "", "server", true),
            (413, "request_too_large", "tooLarge", false),
            (429, "rate_limit_error", "rateLimit", true),
            (500, "api_error", "server", true),
            (500, "timeout_error", "timeout", true),
            (503, "overloaded_error", "overloaded", true),
            (504, "timeout_error", "timeout", true),
            (529, "overloaded_error", "overloaded", true),
            (302, "", "protocol", false),
        ];
        for (status, kind, code, again) in table {
            let failure = answered(
                status,
                None,
                &json!({"error": {"type": kind, "message": "m"}, "request_id": "r"}),
            );
            assert_eq!(
                (failure.code, failure.again, failure.request_id.as_str()),
                (code, again, "r"),
                "{status}"
            );
        }
        let limit = json!({"error": {"type": "rate_limit_error", "details": {"error_code": "enforced_spend_limit_reached"}}});
        let failure = answered(429, Some(&headers(&[("x-should-retry", "true")])), &limit);
        assert_eq!((failure.code, failure.again), ("spendLimit", false));
        let long = json!({"error": {"type": "invalid_request_error", "message": "prompt is too long: 9 tokens"}});
        assert_eq!(answered(400, None, &long).code, "tooLarge");
        // The server knows better.
        assert!(
            !answered(
                500,
                Some(&headers(&[("x-should-retry", "false")])),
                &Value::Null
            )
            .again
        );
        assert!(
            answered(
                400,
                Some(&headers(&[("x-should-retry", "true")])),
                &Value::Null
            )
            .again
        );
        let after =
            |text| answered(429, Some(&headers(&[("retry-after", text)])), &Value::Null).after;
        assert_eq!(
            (after("2"), after("0.5"), after("soon"), after("-1")),
            (Some(2000), Some(500), None, None)
        );
    }

    #[test]
    fn a_key_is_taken_out_of_the_words_of_a_server() {
        let text = format!("{}no key-123\r\n\u{1b}[31m\u{202e}", "a".repeat(495));
        let tidied = tidy(&text, "key-123");
        assert_eq!(tidied.chars().count(), 500);
        assert!(!tidied.contains("key") && !tidied.contains('\u{1b}'));
        assert_eq!(tidy("no key-123", "key-123"), "no [hidden]");
    }
}
