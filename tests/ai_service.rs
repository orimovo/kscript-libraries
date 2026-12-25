//! Questions in the state file: who may take one up, and what is kept.
use super::*;
use crate::lab;
use std::path::PathBuf;

struct Desk {
    dir: PathBuf,
    ai: Ai,
}

impl Drop for Desk {
    fn drop(&mut self) {
        // A thread may still write its last answer.
        while self.ai.office.running.load(SeqCst) > 0 {
            thread::sleep(Duration::from_millis(5));
        }
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn state(dir: &std::path::Path) -> State {
    State::new(dir.join("state.sqlite"))
}

fn open(settings: Option<Value>) -> Desk {
    let dir = lab::folder("ai");
    let settings = settings.map(|settings| serde_json::from_value(settings).unwrap());
    let ai = Ai::open(settings, state(&dir)).unwrap();
    Desk { dir, ai }
}

fn faked(answers: Value) -> Desk {
    let mut desk = open(None);
    desk.call(&["ai.fake", "script", &answers.to_string()])
        .unwrap();
    desk
}

impl Desk {
    fn call(&mut self, fields: &[&str]) -> Reply {
        self.ai.call(
            &fields
                .iter()
                .map(|field| field.to_string())
                .collect::<Vec<_>>(),
        )
    }

    fn start(&mut self, request: Value) -> Reply {
        self.call(&["ai.start", "", "60000", "2", &request.to_string()])
    }

    fn ask(&mut self, request: Value) -> (String, Value) {
        let id = self.start(request).unwrap()[1].clone();
        self.wait(&id)
    }

    fn wait(&mut self, id: &str) -> (String, Value) {
        let reply = self.call(&["ai.wait", id, "4000"]).unwrap();
        let body = serde_json::from_str(&reply[1]).unwrap_or(Value::Null);
        (reply[0].clone(), body)
    }

    fn sql(&self, text: &str) {
        state(&self.dir)
            .open()
            .unwrap()
            .execute_batch(text)
            .unwrap();
    }

    /// As if whoever answers had died.
    fn orphan(&self) {
        self.sql("UPDATE asks SET state='running', holder='gone', held_until_ms=0");
    }
}

fn question(text: &str) -> Value {
    json!({"messages": [{"role": "user", "content": text}]})
}

fn with(mut request: Value, name: &str, value: Value) -> Value {
    request[name] = value;
    request
}

fn form(name: &str) -> Value {
    json!({"name": name, "about": "", "schema": {
        "type": "object", "additionalProperties": false, "required": ["id"], "properties": {"id": {"type": "integer", "maximum": 9}}
    }})
}

#[test]
fn an_answer_can_be_read_again_by_another_process() {
    let mut desk = faked(json!([{"text": "one"}]));
    let id = desk.start(question("Hi")).unwrap()[1].clone();
    assert_eq!(desk.wait(&id).1["text"], "one");
    let mut other = Ai::open(None, state(&desk.dir)).unwrap();
    let fields = ["ai.wait", &id, "0"].map(str::to_owned);
    assert_eq!(other.call(&fields).unwrap()[0], "done");
    for bad in ["", "x", &id[..63]] {
        assert_eq!(desk.call(&["ai.wait", bad, "0"]), Err("gone"));
    }
    // The question itself is no longer there.
    let db = state(&desk.dir).open().unwrap();
    let left: String = db
        .query_row("SELECT talk FROM asks", [], |row| row.get(0))
        .unwrap();
    assert_eq!(left, "");
    desk.sql("UPDATE asks SET made_ms=made_ms-86400001");
    assert_eq!(desk.call(&["ai.wait", &id, "0"]), Err("gone"));
}

#[test]
fn an_orphan_is_taken_up_a_few_times() {
    let mut desk =
        faked(json!([{"text": "one"}, {"text": "two"}, {"text": "three"}, {"text": "four"}]));
    let id = desk.start(question("Hi")).unwrap()[1].clone();
    assert_eq!(desk.wait(&id).1["text"], "one");
    let db = state(&desk.dir).open().unwrap();
    // Its question is gone, so put it back as it was before the end.
    let talk = json!({"entry": "fake", "model": "fake", "system": "", "max_tokens": 9, "tools": [], "shape": null,
        "turns": [{"user": "Hi"}], "timeout_ms": 60000, "retries": 0, "steps": 0, "calls": []});
    for text in ["two", "three"] {
        db.execute("UPDATE asks SET talk=?1", [talk.to_string()])
            .unwrap();
        desk.orphan();
        assert_eq!(desk.wait(&id).1["text"], text);
    }
    desk.orphan();
    let (state, reply) = desk.wait(&id);
    assert_eq!(
        (state.as_str(), reply["code"].as_str()),
        ("failed", Some("lost"))
    );
}

#[test]
fn whoever_was_replaced_cannot_answer() {
    let desk = faked(json!([]));
    let mut db = state(&desk.dir).open().unwrap();
    let request: Request = serde_json::from_value(question("Hi")).unwrap();
    let mut talk = request.talk("fake".into(), "fake".into(), 9);
    talk.timeout_ms = 1000;
    let (id, first) = store::add(&mut db, &talk).unwrap();
    assert!(store::hold(&db, &id, &first).unwrap());
    assert_eq!(store::look(&mut db, &id).unwrap(), Look::Running);
    db.execute("UPDATE asks SET held_until_ms=0", []).unwrap();
    let Look::Taken(second) = store::look(&mut db, &id).unwrap() else {
        panic!()
    };
    assert!(!store::hold(&db, &id, &first).unwrap());
    store::end(&db, &id, &first, "done", None, "\"late\"").unwrap();
    assert_eq!(store::look(&mut db, &id).unwrap(), Look::Running);
    store::end(&db, &id, &second, "done", None, "\"right\"").unwrap();
    let ready = Look::Ready("done".into(), "\"right\"".into());
    assert_eq!(store::look(&mut db, &id).unwrap(), ready);
}

#[test]
fn the_calls_of_a_step_go_to_one_caller() {
    let call = json!({"calls": [{"name": "Look", "input": {"id": 1}}, {"name": "Look", "input": {"id": 2}}]});
    let mut desk = faked(json!([call, {"text": "done"}]));
    let id = desk
        .start(with(question("Hi"), "tools", json!([form("Look")])))
        .unwrap()[1]
        .clone();
    let (state, step) = desk.wait(&id);
    assert_eq!((state.as_str(), &step["steps"]), ("tools", &json!(1)));
    let ids: Vec<&str> = step["calls"]
        .as_array()
        .unwrap()
        .iter()
        .map(|call| call["id"].as_str().unwrap())
        .collect();
    assert_ne!(ids[0], ids[1]);
    assert_eq!(desk.call(&["ai.wait", &id, "0"]).unwrap()[0], "running");
    // One result for each call, in their order.
    for bad in [
        &["ai.continue", &id][..],
        &["ai.continue", &id, ids[0], "a", "false"],
        &[
            "ai.continue",
            &id,
            ids[1],
            "a",
            "false",
            ids[0],
            "b",
            "false",
        ],
        &[
            "ai.continue",
            &id,
            ids[0],
            "a",
            "maybe",
            ids[1],
            "b",
            "false",
        ],
    ] {
        assert_eq!(desk.call(bad), Err("input"));
    }
    desk.call(&[
        "ai.continue",
        &id,
        ids[0],
        "a",
        "false",
        ids[1],
        "b",
        "true",
    ])
    .unwrap();
    assert_eq!(desk.wait(&id).1["text"], "done");
    // A second program that ran them too comes too late.
    assert_eq!(
        desk.call(&[
            "ai.continue",
            &id,
            ids[0],
            "a",
            "false",
            ids[1],
            "b",
            "true"
        ])
        .unwrap()[0],
        "running"
    );
    assert_eq!(desk.wait(&id).0, "done");
    let asked = desk.call(&["ai.fake", "asked", "0"]).unwrap();
    let next = desk.call(&["ai.fake", "asked", &asked[0]]).unwrap();
    let second: Value = serde_json::from_str(&next[1]).unwrap();
    assert_eq!(second["messages"].as_array().unwrap().len(), 3);
    assert!(
        desk.call(&["ai.fake", "asked", &next[0]])
            .unwrap()
            .is_empty()
    );
}

#[test]
fn a_wrong_form_is_asked_for_once_more() {
    let shape = || with(question("Hi"), "shape", form("Order"));
    let mut desk = faked(json!([{"text": "no JSON"}, {"shape": {"id": 3}}]));
    let (state, reply) = desk.ask(shape());
    assert_eq!(
        (state.as_str(), &reply["text"], &reply["attempts"]),
        ("done", &json!("{\"id\":3}"), &json!(2))
    );
    let mut desk = faked(json!([{"shape": {"id": 10}}, {"shape": {"id": 77}}, {"text": "never"}]));
    let (state, reply) = desk.ask(shape());
    assert_eq!(
        (state.as_str(), &reply["code"], &reply["message"]),
        ("failed", &json!("shape"), &json!("id"))
    );
    assert!(!reply.to_string().contains("77"));
    // An answer that was cut off is not asked for again.
    let mut desk = faked(json!([{"text": "{\"id\"", "stop": "length"}, {"text": "never"}]));
    assert_eq!(desk.ask(shape()).1["stop"], "length");
    // The last of two fields with one name is the one that was checked.
    let mut desk = faked(json!([{"text": "{\"id\": 99, \"id\": 1}"}]));
    assert_eq!(desk.ask(shape()).1["text"], "{\"id\":1}");
}

#[test]
fn a_program_gets_only_what_the_operator_named() {
    let mut desk = open(None);
    assert_eq!(desk.start(question("Hi")), Err("notConfigured"));
    assert!(!desk.dir.join("state.sqlite").exists());
    let entry = json!({"adapter": "ollama", "model": "a", "models": ["b"], "maxTokens": 100, "origin": "http://127.0.0.1:9"});
    let mut desk = open(Some(
        json!({"default": "main", "maxPerMinute": 1, "models": {"main": entry}}),
    ));
    let ask = |desk: &mut Desk, entry: &str, request: Value| {
        desk.call(&["ai.start", entry, "1000", "0", &request.to_string()])
    };
    assert_eq!(desk.call(&["ai.fake", "script", "[]"]), Err("real"));
    assert_eq!(desk.call(&["ai.fake", "asked", "0"]), Err("real"));
    assert_eq!(ask(&mut desk, "other", question("Hi")), Err("denied"));
    assert_eq!(ask(&mut desk, "fake", question("Hi")), Err("denied"));
    assert_eq!(
        ask(&mut desk, "", with(question("Hi"), "model", json!("c"))),
        Err("denied")
    );
    assert_eq!(
        ask(&mut desk, "", with(question("Hi"), "maxTokens", json!(101))),
        Err("denied")
    );
    for bad in [
        json!({"messages": []}),
        json!({"messages": [{"role": "assistant", "content": "a"}]}),
        json!({"messages": [{"role": "system", "content": "a"}]}),
        question(" "),
        with(question("Hi"), "maxTokens", json!(0)),
        with(question("Hi"), "origin", json!("http://127.0.0.1:9")),
        with(
            question("Hi"),
            "shape",
            json!({"name": "a b", "schema": form("A")["schema"]}),
        ),
        with(question("Hi"), "tools", json!([form("A"), form("A")])),
        json!({"messages": vec![json!({"role": "user", "content": "a"}); 1025]}),
    ] {
        assert_eq!(ask(&mut desk, "", bad), Err("input"));
    }
    for (timeout, retries) in [("999", "0"), ("900001", "0"), ("1000", "6"), ("1000", "x")] {
        let request = question("Hi").to_string();
        assert_eq!(
            desk.call(&["ai.start", "", timeout, retries, &request]),
            Err("input")
        );
    }
    // Nothing of that was a question. The next one is, and it is the only one.
    assert!(ask(&mut desk, "", with(question("Hi"), "model", json!("b"))).is_ok());
    assert_eq!(ask(&mut desk, "", question("Hi")), Err("rateLimit"));
    // Any entry is played in a test, also one that is set up.
    let fake = json!({"default": "fake", "models": {"main": {"adapter": "claude", "key": "k"}}});
    let mut desk = open(Some(fake));
    desk.call(&["ai.fake", "script", "[{\"text\": \"a\"}]"])
        .unwrap();
    let id = ask(&mut desk, "main", question("Hi")).unwrap()[1].clone();
    assert_eq!(desk.wait(&id).1["model"], claude::MODEL);
}

#[test]
fn a_script_is_checked_and_has_an_end() {
    let mut desk =
        faked(json!([{"text": "a"}, {"text": "b", "when": "tea"}, {"fails": "overloaded"}]));
    assert_eq!(desk.ask(question("some tea")).1["text"], "b");
    assert_eq!(desk.ask(question("coffee")).1["text"], "a");
    let (state, reply) = desk.ask(question("more tea"));
    assert_eq!(
        (state.as_str(), &reply["code"], &reply["status"]),
        ("failed", &json!("overloaded"), &json!(529))
    );
    assert_eq!(desk.ask(question("Hi")).1["code"], "fake");
    for bad in [
        json!([{}]),
        json!([{"text": "a", "shape": {}}]),
        json!([{"fails": "unknown"}]),
        json!([{"text": "a", "stop": "unknown"}]),
        json!([{"calls": [{"name": "A", "input": 1}]}]),
        json!([{"text": "a", "other": 1}]),
    ] {
        assert_eq!(
            desk.call(&["ai.fake", "script", &bad.to_string()]),
            Err("input"),
            "{bad}"
        );
    }
    let many = json!(vec![json!({"text": "a"}); 1001]).to_string();
    assert_eq!(desk.call(&["ai.fake", "script", &many]), Err("full"));
}

#[test]
fn only_a_few_run_at_the_same_time() {
    let mut desk = faked(json!([{"text": "a"}]));
    desk.ai.office.running.store(MAX_RUNNING, SeqCst);
    assert_eq!(desk.start(question("Hi")), Err("busy"));
    assert_eq!(desk.ai.office.running.load(SeqCst), MAX_RUNNING);
    desk.ai.office.running.store(0, SeqCst);
    assert_eq!(desk.ask(question("Hi")).1["text"], "a");
}

#[test]
fn old_answers_make_room_and_open_questions_stay() {
    let mut desk = faked(json!([{"text": "a"}, {"text": "b"}]));
    let id = desk.start(question("Hi")).unwrap()[1].clone();
    desk.wait(&id);
    desk.sql("UPDATE asks SET size=268435456");
    let next = desk.start(question("Hi")).unwrap()[1].clone();
    assert_eq!(desk.call(&["ai.wait", &id, "0"]), Err("gone"));
    desk.wait(&next);
    desk.sql("UPDATE asks SET size=268435456, state='tools'");
    assert_eq!(desk.start(question("Hi")), Err("full"));
    desk.call(&["ai.cancel", &next]).unwrap();
    assert_eq!(desk.call(&["ai.wait", &next, "0"]), Err("gone"));
}
