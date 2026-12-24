//! The windows of the window program itself: what an app is, and why one stopped.
use crate::app::{App, SYSTEM};
use serde_json::{Value, json};

fn text(text: &str) -> Value {
    json!({"kind": "text", "text": text})
}

fn strong(text: &str, size: f32) -> Value {
    json!({"kind": "text", "text": text, "style": {"size": size, "weight": "bold"}})
}

fn column(children: Vec<Value>, buttons: &[&str]) -> Value {
    let last = buttons.len().saturating_sub(1);
    let button = |(at, label): (usize, &&str)| {
        let variant = (at == last).then_some("primary");
        json!({"kind": "button", "text": label, "key": label, "variant": variant})
    };
    let buttons: Vec<_> = buttons.iter().enumerate().map(button).collect();
    let mut children = children;
    children.push(json!({
        "kind": "row", "gap": 8, "children": buttons,
    }));
    json!({"kind": "column", "gap": 12, "children": children})
}

/// The lines about an app, which `--about` prints as well.
pub fn lines(app: &App) -> Vec<String> {
    let mut lines = vec![format!("{} {}", app.name, app.version), app.id.clone()];
    let may = app.may(SYSTEM);
    lines.push(if may.is_empty() {
        "It shows windows, and may do nothing else on your computer.".into()
    } else {
        "Its maker gave it these rights. It may:".into()
    });
    lines.extend(may.into_iter().map(|may| format!("•  {may}")));
    lines
}

pub fn about(app: &App) -> String {
    let mut lines = lines(app).into_iter();
    let mut all = vec![strong(&lines.next().unwrap_or_default(), 17.0)];
    all.extend(lines.map(|line| text(&line)));
    column(all, &["Close"]).to_string()
}

/// The whole window for an app that could not start, or that ended early.
pub fn stopped(title: &str, more: &str) -> String {
    let long = more.lines().count() > 3 || more.len() > 300;
    let said = if long {
        json!({"kind": "area", "text": title, "value": more, "rows": 10, "disabled": false})
    } else {
        text(more)
    };
    let root = column(vec![strong(title, 15.0), said], &["Copy", "Close"]);
    let title = title
        .chars()
        .filter(|c| !c.is_control())
        .take(80)
        .collect::<String>();
    json!({
        "title": title, "width": 440, "height": 160, "dialog": true,
        "resizable": false, "minimizable": false, "maximizable": false, "root": root,
    })
    .to_string()
}

#[test]
fn every_note_is_a_drawing_the_window_takes() {
    use crate::{app, tree};
    for more in ["short", &"a long line\n".repeat(600)] {
        let window = tree::Window::parse(&stopped("Notes stopped", more)).unwrap();
        assert!(window.dialog && window.root.children.len() == 3);
    }
    let rights = app::Rights {
        read: Some(app::Folder::Data),
        env: vec!["LANG".into()],
        ..Default::default()
    };
    let app = App {
        schema_version: 1,
        name: "Notes".into(),
        version: "1.0.0".into(),
        id: "app.kscript.notes".into(),
        rights,
        files: vec![],
        sha256: Default::default(),
    };
    let root = tree::Node::parse(&about(&app)).unwrap();
    // The name, the id, a sentence, a line for each right and the button.
    assert_eq!(root.children.len(), 6);
}
