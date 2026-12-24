use eframe::egui::{
    self, Key, Modifiers, PointerButton, Pos2, Vec2, accesskit::Role, text_edit::TextEditState,
};
use egui_kittest::{Harness, kittest::Queryable};
use kscript_desktop::{
    desk::{Calls, Desk, Waiting},
    style::{Colour, Look, Style, System},
    tree::{Kind, Node, Window},
    view::{Event, Sent, Step, View, fonts},
    wire,
};
use std::{
    collections::BTreeMap,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::Duration,
};

struct State {
    view: View,
    look: Look,
    root: Node,
    next: Option<(Node, u64)>,
    events: Vec<Sent>,
}

/// The steps from the root of a drawing to one of its elements.
fn path(root: &str, places: &[usize]) -> Vec<Step> {
    let root = Node::parse(root).unwrap();
    let step = |node: &Node, at, of| Step {
        at,
        of,
        kind: node.kind,
        key: node.key.clone(),
        text: node.key.is_none().then(|| node.text.clone()),
    };
    let (mut steps, mut node) = (vec![step(&root, 0, 1)], &root);
    for &at in places {
        let of = node.children.len();
        node = &node.children[at];
        steps.push(step(node, at, of));
    }
    steps
}

fn events(app: &Harness<State>) -> Vec<Event> {
    app.state()
        .events
        .iter()
        .map(|sent| sent.event.clone())
        .collect()
}

/// The script draws again, after every event so far or after an earlier one.
fn answer(app: &mut Harness<State>, seen: u64, change: impl FnOnce(&mut Node)) {
    let state = app.state_mut();
    let mut root = state.root.clone();
    change(&mut root);
    state.next = Some((root, seen));
    app.run();
}

fn pointer(app: &mut Harness<State>, at: Pos2, pressed: bool) {
    app.event(egui::Event::PointerButton {
        pos: at,
        button: PointerButton::Primary,
        pressed,
        modifiers: Modifiers::NONE,
    });
    app.step();
}

fn centre(app: &Harness<State>, role: Role, label: &str) -> Pos2 {
    app.get_by_role_and_label(role, label).rect().center()
}

/// Puts the pointer down on an element and leaves it there.
fn press(app: &mut Harness<State>, label: &str) -> Pos2 {
    app.run();
    let at = centre(app, Role::Button, label);
    app.event(egui::Event::PointerMoved(at));
    pointer(app, at, true);
    at
}

fn harness(system: System, dark: bool, root: &str) -> Harness<'static, State> {
    let state = State {
        view: View::default(),
        look: Look::new(system, dark, None, &BTreeMap::new()),
        root: Node::parse(root).unwrap(),
        next: None,
        events: vec![],
    };
    let mut ready = false;
    Harness::builder()
        .with_size(Vec2::new(340.0, 260.0))
        .with_pixels_per_point(2.0)
        .build_ui_state(
            move |ui, state: &mut State| {
                if !ready {
                    ui.ctx().set_fonts(fonts());
                    ready = true;
                    return;
                }
                let State {
                    view,
                    look,
                    root,
                    next,
                    events,
                } = state;
                view.renew(ui, root, next);
                events.extend(view.show(ui, look, root));
            },
            state,
        )
}

const FORM: &str = r#"{"kind":"column","gap":10,"children":[
  {"kind":"text","text":"Counter 3","style":{"size":26,"weight":"bold"}},
  {"kind":"row","children":[
    {"kind":"button","text":"Add one","variant":"primary"},
    {"kind":"button","text":"Reset"},
    {"kind":"button","text":"Off","disabled":true}]},
  {"kind":"field","text":"Name","value":"Ann"},
  {"kind":"check","text":"Keep on top","on":true}]}"#;

const MORE: &str = r#"{"kind":"column","gap":12,"children":[
  {"kind":"select","text":"Theme","options":["Teal","Orange"],"chosen":0},
  {"kind":"slider","text":"Size","number":18,"min":10,"max":24,"step":1},
  {"kind":"area","text":"Notes","rows":4,"value":"Two\nlines"},
  {"kind":"grid","columns":3,"gap":6,"children":[
    {"kind":"button","text":"1"},{"kind":"button","text":"2"},{"kind":"button","text":"3"},
    {"kind":"button","text":"4"}]}]}"#;

#[test]
fn a_press_names_the_element_and_a_disabled_one_is_silent() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    app.get_by_role_and_label(Role::Button, "Add one").click();
    app.get_by_role_and_label(Role::Button, "Off").click();
    app.run();
    let path = path(FORM, &[1, 0]);
    assert_eq!(events(&app), [Event::Click { path }]);
}

#[test]
fn a_box_reports_the_state_it_would_have() {
    let mut app = harness(System::Windows, false, FORM);
    app.run();
    app.get_by_role_and_label(Role::CheckBox, "Keep on top")
        .click();
    app.run();
    let path = path(FORM, &[3]);
    assert_eq!(events(&app), [Event::Toggle { path, on: false }]);
}

#[test]
fn a_drawing_older_than_the_typing_does_not_undo_it() {
    let mut app = harness(System::Gnome, true, FORM);
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    for letter in ["a", "b"] {
        app.get_by_role(Role::TextInput).type_text(letter);
        app.run();
    }
    let shown = |app: &Harness<State>| app.get_by_label("Name").value();
    assert_eq!(app.state().events.last().unwrap().n, 2);
    // The script has only seen the first letter.
    answer(&mut app, 1, |root| root.children[2].value = "Anna".into());
    assert_eq!(shown(&app).as_deref(), Some("Annab"));
    // It has seen both, and decides what the field holds.
    answer(&mut app, 2, |root| root.children[2].value = "Bo".into());
    assert_eq!(shown(&app).as_deref(), Some("Bo"));
}

#[test]
fn a_key_travels_with_its_element() {
    let rows = r#"{"children":[
      {"kind":"button","key":"milk","text":"Milk"},
      {"kind":"button","key":"tea","text":"Tea"}]}"#;
    let mut app = harness(System::Macos, false, rows);
    app.run();
    app.get_by_role_and_label(Role::Button, "Tea").click();
    app.run();
    let path = path(rows, &[1]);
    assert_eq!(path[1].key.as_deref(), Some("tea"));
    assert_eq!(events(&app), [Event::Click { path }]);
}

#[test]
fn enter_is_told_and_the_field_stays_ready() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    app.key_press(Key::Enter);
    app.run();
    let path = path(FORM, &[2]);
    assert_eq!(events(&app), [Event::Enter { path }]);
    assert!(app.get_by_role(Role::TextInput).is_focused());
}

#[test]
fn a_slider_moves_by_keyboard_and_stays_in_range() {
    let slider = r#"{"children":[
      {"kind":"slider","text":"Size","number":22,"min":10,"max":24,"step":1}]}"#;
    let mut app = harness(System::Windows, false, slider);
    app.run();
    app.get_by_role(Role::Slider).focus();
    app.run();
    for _ in 0..3 {
        app.key_press(Key::ArrowRight);
        app.run();
    }
    let numbers: Vec<f64> = events(&app)
        .into_iter()
        .map(|event| match event {
            Event::Slide { number, .. } => number,
            other => panic!("{other:?}"),
        })
        .collect();
    assert_eq!(numbers, [23.0, 24.0]);
}

#[test]
fn a_list_opens_and_tells_which_line_was_chosen() {
    let list = r#"{"children":[
      {"kind":"select","text":"Theme","options":["Teal","Orange","Purple"],"chosen":0}]}"#;
    let mut app = harness(System::Macos, false, list);
    app.run();
    app.get_by_role(Role::ComboBox).click();
    app.run();
    app.get_by_label("Purple").click();
    app.run();
    let path = path(list, &[0]);
    let value = "Purple".into();
    assert_eq!(events(&app), [Event::Choose { path, value }]);
    assert!(app.query_by_label("Purple").is_none());
}

#[test]
fn a_timer_waits_for_the_script_before_it_ticks_again() {
    let timer = r#"{"children":[{"kind":"timer","every":100}]}"#;
    let mut app = harness(System::Macos, false, timer);
    app.run_steps(20);
    assert_eq!(events(&app).len(), 1);
    app.state_mut().next = Some((Node::parse(timer).unwrap(), 1));
    app.run_steps(20);
    assert_eq!(events(&app).len(), 2);
}

#[test]
fn a_tree_out_of_bounds_or_with_unknown_names_is_refused() {
    let deep = (0..40).fold(String::from("{}"), |inner, _| {
        format!(r#"{{"children":[{inner}]}}"#)
    });
    let wide = format!(r#"{{"children":[{}]}}"#, vec!["{}"; 5000].join(","));
    for (tree, code) in [
        (deep.as_str(), "limit"),
        (&wide, "limit"),
        (r#"{"kind":"script"}"#, "input"),
        (r#"{"onClick":"x"}"#, "input"),
        (r#"{"kind":"timer","every":1}"#, "input"),
        (r#"{"kind":"slider","min":5,"max":5}"#, "input"),
        (r#"{"kind":"slider","min":-1.7e308,"max":1.7e308}"#, "input"),
        (r#"{"kind":"spacer","gap":1e300}"#, "input"),
        (r#"{"gap":-1}"#, "input"),
        (r#"{"kind":"grid"}"#, "input"),
        (r#"{"kind":"select","options":["a"],"chosen":1}"#, "input"),
        (r#"{"style":{"background":"url(x)"}}"#, "input"),
        (r#"{"style":{"size":1e9}}"#, "input"),
        (r#"{"style":{"hover":{"width":10}}}"#, "input"),
    ] {
        assert_eq!(Node::parse(tree).err(), Some(code));
    }
    assert!(Window::parse(r#"{"width":0}"#).is_err());
    assert!(Window::parse(r#"{"title":"a\u0007"}"#).is_err());
    // The system would show this as "invoiceexe.pdf".
    assert!(Window::parse(r#"{"title":"invoice\u202efdp.exe"}"#).is_err());
    // A frame can name this many nodes before one is counted.
    let most = (1 << 20) / "{},".len() * size_of::<Node>();
    assert!(most < 128 << 20, "{most}");
}

/// Pictures to look at, not to compare: `KSCRIPT_SHOTS=dir cargo test`.
#[test]
fn every_look_draws_the_form() {
    for (name, system) in [
        ("macos", System::Macos),
        ("windows", System::Windows),
        ("gnome", System::Gnome),
    ] {
        for dark in [false, true] {
            for (form, tree) in [("form", FORM), ("more", MORE)] {
                let mut app = harness(system, dark, tree);
                app.run();
                let Ok(dir) = std::env::var("KSCRIPT_SHOTS") else {
                    continue;
                };
                let scheme = if dark { "dark" } else { "light" };
                let file = format!("{dir}/{name}-{scheme}-{form}.png");
                app.render().unwrap().save(file).unwrap();
            }
        }
    }
}

#[test]
fn a_style_covers_the_sheet_field_by_field_and_state_by_state() {
    let style = |text: &str| serde_json::from_str::<Style>(text).unwrap();
    let own = BTreeMap::from([(
        "button".to_owned(),
        style(r##"{"radius":12,"hover":{"background":"#112233"}}"##),
    )]);
    let look = Look::new(System::Macos, false, None, &own);
    let plain = Look::new(System::Macos, false, None, &BTreeMap::new());
    let one = style(r##"{"background":"#445566"}"##);
    let button = look.style("button", None, Some(&one));
    let hover = button.paint(kscript_desktop::style::State {
        hover: true,
        ..Default::default()
    });
    assert_eq!(hover.radius, Some(12.0));
    assert_eq!(hover.background, Colour::parse("#112233"));
    let normal = button.paint(Default::default());
    assert_eq!(normal.background, Colour::parse("#445566"));
    // What nobody changed is still the system's.
    assert_eq!(button.shape, plain.style("button", None, None).shape);
}

const CANCEL: &str = r#"{"children":[{"kind":"button","text":"Cancel"}]}"#;
const ERASE: &str = r#"{"children":[{"kind":"button","text":"Erase"}]}"#;

#[test]
fn a_press_is_for_the_drawing_a_person_saw() {
    let mut app = harness(System::Macos, false, CANCEL);
    let at = press(&mut app, "Cancel");
    // The new drawing arrives in the frame that lets go of the button.
    app.state_mut().next = Some((Node::parse(ERASE).unwrap(), 0));
    pointer(&mut app, at, false);
    let path = path(CANCEL, &[0]);
    assert_eq!(events(&app), [Event::Click { path }]);
    assert!(app.query_by_label("Erase").is_some());
}

#[test]
fn a_press_ends_on_the_element_it_began_on() {
    let rows = |count: usize| {
        let row = r#"{"kind":"button","text":"Delete"}"#;
        format!(
            r#"{{"kind":"row","children":[{}]}}"#,
            vec![row; count].join(",")
        )
    };
    let (three, two) = (rows(3), rows(2));
    for (before, after) in [(CANCEL, ERASE), (&three, &two)] {
        let mut app = harness(System::Macos, false, before);
        app.run();
        let first = app.get_all_by_role(Role::Button).next().unwrap().rect();
        app.event(egui::Event::PointerMoved(first.center()));
        pointer(&mut app, first.center(), true);
        app.state_mut().next = Some((Node::parse(after).unwrap(), 0));
        app.run();
        pointer(&mut app, first.center(), false);
        assert_eq!(events(&app), [], "{after}");
    }
}

#[test]
fn two_elements_with_one_key_are_two_elements() {
    let rows = r#"{"children":[
      {"kind":"button","key":"tea","text":"First"},
      {"kind":"button","key":"tea","text":"Second"}]}"#;
    let mut app = harness(System::Macos, false, rows);
    let at = press(&mut app, "Second");
    pointer(&mut app, at, false);
    let path = path(rows, &[1]);
    assert_eq!(events(&app), [Event::Click { path }]);
}

#[test]
fn typing_ends_when_another_field_takes_the_place() {
    let field =
        |label: &str| format!(r#"{{"children":[{{"kind":"field","text":"{label}","value":""}}]}}"#);
    let mut app = harness(System::Macos, false, &field("Password"));
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    app.get_by_role(Role::TextInput).type_text("hunter");
    app.run();
    // The script has not answered the letters yet.
    app.state_mut().next = Some((Node::parse(&field("Message")).unwrap(), 0));
    app.run();
    let shown = app.get_by_role(Role::TextInput);
    assert_eq!(shown.value().as_deref(), Some(""));
    assert!(!shown.is_focused());
    app.event(egui::Event::Text("2".into()));
    app.run();
    assert_eq!(events(&app).len(), 1);
    // Nor does undo keep what was typed.
    app.state_mut().next = Some((Node::default(), 1));
    app.run();
    let kept = app.ctx.data(|data| data.count::<TextEditState>());
    assert_eq!(kept, 0);
}

#[test]
fn undo_does_not_bring_back_what_the_script_took() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    app.get_by_role(Role::TextInput).type_text("secret");
    app.run_steps(200);
    answer(&mut app, 1, |root| root.children[2].value.clear());
    app.key_press_modifiers(Modifiers::COMMAND, Key::Z);
    app.run();
    let shown = app.get_by_role(Role::TextInput).value();
    assert_eq!(shown.as_deref(), Some(""));
    assert_eq!(events(&app).len(), 1);
}

#[test]
fn typed_text_stays_within_a_frame() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    app.event(egui::Event::Paste("\u{1}".repeat(300_000)));
    app.run();
    let sent = serde_json::to_string(app.state().events.last().unwrap()).unwrap();
    assert!(sent.len() < 1 << 20, "{}", sent.len());
}

fn typed(n: u64, at: usize, value: &str) -> Sent {
    let step = Step {
        at,
        of: 2,
        kind: Kind::Field,
        key: None,
        text: Some("Name".into()),
    };
    let event = Event::Change {
        path: vec![step],
        value: value.into(),
    };
    Sent { n, event }
}

/// What the script reads from a reply, without its size and its empty code.
fn ask(calls: &mut Calls, fields: &[&str]) -> Vec<String> {
    let fields: Vec<String> = fields.iter().map(|field| (*field).into()).collect();
    let mut frame = vec![];
    calls.reply(&mut frame, &fields).unwrap();
    wire::read(&mut frame.as_slice()).unwrap()
}

#[test]
fn a_slow_script_gets_the_newest_text_and_never_a_pile() {
    let mut waiting = Waiting::default();
    for n in 1..=1000 {
        waiting.push(typed(n, 0, "a"));
    }
    assert!(!waiting.full());

    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), [""]);
    // Another field is another matter, and so is what is typed after it.
    desk.change(|shared| {
        for n in 1..=2000 {
            shared.events.push(typed(n, n as usize % 2, "b"));
        }
        assert!(shared.events.full());
    });
    let left = std::iter::from_fn(|| ask(&mut calls, &["window.next", "0"]).pop());
    assert_eq!(left.take_while(|event| !event.is_empty()).count(), 256);
    desk.change(|shared| {
        for (n, text) in [(1, "A"), (2, "An"), (3, "Ann")] {
            shared.events.push(typed(n, 0, text));
        }
    });
    let told = ask(&mut calls, &["window.next", "0"]);
    let told: serde_json::Value = serde_json::from_str(&told[1]).unwrap();
    assert_eq!((&told["n"], &told["value"]), (&3.into(), &"Ann".into()));
    assert_eq!(ask(&mut calls, &["window.next", "0"]), [""]);
}

#[test]
fn a_script_can_close_its_window_and_open_the_next() {
    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    assert_eq!(ask(&mut calls, &["window.close"]), ["input"]);
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), [""]);
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), ["input"]);
    desk.change(|shared| shared.events.push(typed(1, 0, "late")));
    let gone = Arc::new(AtomicBool::new(false));
    let window = {
        let gone = gone.clone();
        thread::spawn(move || {
            while !desk.lock().close {
                thread::sleep(Duration::from_millis(1));
            }
            thread::sleep(Duration::from_millis(50));
            gone.store(true, Ordering::SeqCst);
            desk.closed();
        })
    };
    assert_eq!(ask(&mut calls, &["window.close"]), [""]);
    // Only one window can be open, so the next one has to wait for this.
    assert!(gone.load(Ordering::SeqCst));
    window.join().unwrap();
    // What was waiting for the first window is not for the second.
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), [""]);
    assert_eq!(ask(&mut calls, &["window.next", "0"]), [""]);
}

#[test]
fn a_program_that_ends_tells_the_script_first() {
    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    ask(&mut calls, &["window.open", "{}"]);
    let ends = thread::spawn(move || desk.quit());
    thread::sleep(Duration::from_millis(50));
    assert!(!ends.is_finished());
    let told = ask(&mut calls, &["window.next", "4000"]);
    let told: serde_json::Value = serde_json::from_str(&told[1]).unwrap();
    assert_eq!(told["kind"], "closed");
    ends.join().unwrap();
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), ["unavailable"]);
}
