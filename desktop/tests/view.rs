mod rtl;

use eframe::egui::{
    self, Key, Modifiers, PointerButton, Pos2, Vec2, accesskit::Role, text_edit::TextEditState,
};
use egui_kittest::{Harness, kittest::Queryable};
use kscript_desktop::{
    desk::{Calls, Desk, Waiting},
    menu::Does,
    style::{Colour, Look, Style, System},
    tree::{Kind, Node, Window},
    view::{Event, Sent, Step, Update, View, fonts},
    wire::{self, Asked},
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
    next: Option<Update>,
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

fn drawing(root: Node, answered: u64) -> Option<Update> {
    Some(Update {
        root: Some(root),
        error: None,
        answered,
    })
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
    state.next = drawing(root, seen);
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
                    // As the program does. A machine without emoji shows boxes.
                    let system = egui_system_font_provider::SystemFontProvider::new();
                    ui.ctx().add_font_provider(Arc::new(system));
                    ui.ctx()
                        .set_missing_glyph_policy(egui::epaint::text::MissingGlyphPolicy::Tofu);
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
    assert_eq!(events(&app), [Event::Choose { path, value, at: 2 }]);
    assert!(app.query_by_label("Purple").is_none());
}

#[test]
fn a_timer_waits_for_the_script_before_it_ticks_again() {
    let timer = r#"{"children":[{"kind":"timer","every":100}]}"#;
    let mut app = harness(System::Macos, false, timer);
    app.run_steps(20);
    assert_eq!(events(&app).len(), 1);
    app.state_mut().next = drawing(Node::parse(timer).unwrap(), 1);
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
        (
            r#"{"style":{"background":"rebeccablue"}}"#,
            "colour-rebeccablue",
        ),
        (r#"{"kind":"title","text":"a\u0007"}"#, "title"),
        (r#"{"kind":"row","wrap":true,"align":"stretch"}"#, "input"),
        (r#"{"kind":"list","count":1,"rowHeight":0}"#, "input"),
        (r#"{"kind":"list","rowHeight":20,"children":[{}]}"#, "input"),
        (r#"{"kind":"list","count":9000000,"rowHeight":20}"#, "input"),
        (r#"{"style":{"size":1e9}}"#, "input"),
        (r#"{"style":{"hover":{"width":10}}}"#, "input"),
    ] {
        assert_eq!(Node::parse(tree).err(), Some(code.to_owned()));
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
            for (form, tree) in [("form", FORM), ("more", MORE), ("layout", LAYOUT)] {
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
    app.state_mut().next = drawing(Node::parse(ERASE).unwrap(), 0);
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
        app.state_mut().next = drawing(Node::parse(after).unwrap(), 0);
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
    app.state_mut().next = drawing(Node::parse(&field("Message")).unwrap(), 0);
    app.run();
    let shown = app.get_by_role(Role::TextInput);
    assert_eq!(shown.value().as_deref(), Some(""));
    assert!(!shown.is_focused());
    app.event(egui::Event::Text("2".into()));
    app.run();
    assert_eq!(events(&app).len(), 1);
    // Nor does undo keep what was typed.
    app.state_mut().next = drawing(Node::default(), 1);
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
    with(calls, fields, None)
}

fn with(calls: &mut Calls, fields: &[&str], data: Option<Vec<u8>>) -> Vec<String> {
    let fields = fields.iter().map(|field| (*field).into()).collect();
    let mut frame = vec![];
    calls.reply(&mut frame, Asked { fields, data }).unwrap();
    wire::read(&mut frame.as_slice()).unwrap().fields
}

fn next(calls: &mut Calls) -> serde_json::Value {
    let told = ask(calls, &["window.next"]);
    serde_json::from_str(&told[1]).unwrap()
}

fn push(desk: &Desk, serial: u64, sent: Sent) {
    desk.change(|shared| shared.pane(serial).unwrap().events.push(sent));
}

const LONG: Duration = Duration::from_secs(20);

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
    assert_eq!(windows.1.try_recv(), Ok(1));
    // Another field is another matter, and so is what is typed after it.
    for n in 1..=2000 {
        push(&desk, 1, typed(n, n as usize % 2, "b"));
    }
    assert!(desk.lock().pane(1).unwrap().events.full());
    for _ in 0..256 {
        next(&mut calls);
    }
    assert!(!desk.lock().pane(1).unwrap().events.full());
    for (n, text) in [(1, "A"), (2, "An"), (3, "Ann")] {
        push(&desk, 1, typed(n, 0, text));
    }
    let told = next(&mut calls);
    assert_eq!((&told["n"], &told["value"]), (&3.into(), &"Ann".into()));
}

#[test]
fn a_script_can_close_its_window_and_open_the_next() {
    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    assert_eq!(ask(&mut calls, &["window.close"]), ["closed"]);
    assert_eq!(ask(&mut calls, &["window.next"]), ["closed"]);
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), [""]);
    push(&desk, 1, typed(1, 0, "late"));
    let gone = Arc::new(AtomicBool::new(false));
    let window = {
        let (gone, desk) = (gone.clone(), desk.clone());
        thread::spawn(move || {
            while !desk.lock().pane(1).unwrap().close {
                thread::sleep(Duration::from_millis(1));
            }
            thread::sleep(Duration::from_millis(50));
            gone.store(true, Ordering::SeqCst);
            desk.closed(1, LONG)
        })
    };
    assert_eq!(ask(&mut calls, &["window.close"]), [""]);
    // The program has one window at the bottom, so the next has to wait for this.
    assert!(gone.load(Ordering::SeqCst));
    assert!(window.join().unwrap());
    // What was waiting for the first window is not for the second.
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), [""]);
    push(&desk, 2, typed(7, 0, "new"));
    assert_eq!(next(&mut calls)["n"], 7);
}

#[test]
fn windows_stand_on_each_other_and_the_top_one_is_asked() {
    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    for _ in 0..8 {
        assert_eq!(ask(&mut calls, &["window.open", "{}"]), [""]);
    }
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), ["windows"]);
    // Only the first one needs the program to start drawing.
    assert_eq!(windows.1.try_iter().collect::<Vec<_>>(), [1]);
    push(&desk, 1, typed(1, 0, "below"));
    push(&desk, 8, typed(1, 0, "above"));
    assert_eq!(next(&mut calls)["value"], "above");
    assert_eq!(ask(&mut calls, &["window.close"]), [""]);
    assert!(desk.lock().pane(8).is_none());
    // A person closes one, and typed something before that.
    push(&desk, 7, typed(1, 0, "last"));
    desk.lock().pane(7).unwrap().gone = true;
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), ["gone"]);
    assert_eq!(next(&mut calls)["value"], "last");
    assert_eq!(next(&mut calls)["kind"], "closed");
    assert_eq!(desk.lock().panes.len(), 6);
}

#[test]
fn a_view_opens_no_window_and_ui_close_ends_with_the_drawing() {
    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    assert_eq!(ask(&mut calls, &["window.view"]), [""]);
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), ["view"]);
    assert_eq!(ask(&mut calls, &["window.end"]), [""]);
    assert_eq!(ask(&mut calls, &["window.leave"]), ["closed"]);
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), [""]);
    assert_eq!(ask(&mut calls, &["window.view"]), [""]);
    assert_eq!(ask(&mut calls, &["window.leave"]), ["view"]);
    // A drawing that is refused is over, and the window keeps the last one.
    assert_eq!(
        ask(&mut calls, &["window.draw", "{\"kind\":\"x\"}", "1"]),
        ["input"]
    );
    assert_eq!(ask(&mut calls, &["window.error", "no", "1"]), [""]);
    assert!(
        desk.lock()
            .pane(1)
            .unwrap()
            .update
            .as_ref()
            .unwrap()
            .root
            .is_none()
    );
    assert_eq!(ask(&mut calls, &["window.leave"]), [""]);
    assert_eq!(ask(&mut calls, &["window.view"]), ["", "closing"]);
    // The handler failed after all, so the window stays.
    assert_eq!(ask(&mut calls, &["window.error", "no", "2"]), [""]);
    assert_eq!(ask(&mut calls, &["window.view"]), [""]);
    assert_eq!(ask(&mut calls, &["window.draw", "{}", "3"]), [""]);
    // An error does not take away a drawing that nobody has seen yet.
    assert_eq!(ask(&mut calls, &["window.error", "no", "4"]), [""]);
    let mut shared = desk.lock();
    let update = shared.pane(1).unwrap().update.take().unwrap();
    assert_eq!((update.root.is_some(), update.answered), (true, 4));
}

#[test]
fn a_program_that_ends_tells_the_script_first() {
    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    ask(&mut calls, &["window.open", "{}"]);
    ask(&mut calls, &["window.open", "{}"]);
    let quits = desk.clone();
    let ends = thread::spawn(move || quits.quit(LONG));
    thread::sleep(Duration::from_millis(50));
    assert!(!ends.is_finished());
    assert_eq!(next(&mut calls)["kind"], "closed");
    assert_eq!(next(&mut calls)["kind"], "closed");
    ends.join().unwrap();
    assert_eq!(ask(&mut calls, &["window.open", "{}"]), ["unavailable"]);
}

#[test]
fn a_script_that_does_not_come_back_is_not_waited_for() {
    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    ask(&mut calls, &["window.open", "{}"]);
    assert!(!desk.closed(1, Duration::from_millis(20)));
}

#[test]
fn an_icon_is_a_picture_of_a_fair_size() {
    let picture = image();
    let (desk, windows) = (Desk::default(), mpsc::channel());
    let mut calls = Calls::new(desk.clone(), windows.0);
    let mut open = |icon| with(&mut calls, &["window.open", "{}"], Some(icon));
    assert_eq!(open(vec![1, 2, 3]), ["icon"]);
    assert_eq!(
        open([picture.clone(), vec![0; 256 * 1024]].concat()),
        ["icon"]
    );
    assert_eq!(open(picture), [""]);
}

fn image() -> Vec<u8> {
    std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/icon.png")).unwrap()
}

/// Where something stands that a screen reader finds by its words.
fn spot(app: &Harness<State>, label: &str) -> egui::Rect {
    app.get_by_label(label).rect()
}

fn near(a: f32, b: f32) -> bool {
    (a - b).abs() < 1.5
}

/// Draws a tree and gives the place of each of its words.
fn places<const N: usize>(tree: &str, words: [&str; N]) -> [egui::Rect; N] {
    let mut app = harness(System::Macos, false, tree);
    app.run();
    words.map(|word| spot(&app, word))
}

#[test]
fn text_and_columns_stand_where_they_are_told() {
    // The harness is 340 wide, and the window has an edge of 28 with its own.
    let [count, end, row] = places(
        r#"{"children":[
          {"kind":"text","text":"12","align":"center","style":{"size":32}},
          {"align":"end","children":[{"kind":"text","text":"End"}]},
          {"kind":"row","align":"start","children":[
            {"kind":"text","text":"Low"},{"kind":"spacer","gap":30},{"kind":"button","text":"B"}]}]}"#,
        ["12", "End", "Low"],
    );
    assert!(
        near(count.center().x, 170.0) && near(count.width(), 284.0),
        "{count}"
    );
    assert!(near(end.right(), 312.0), "{end}");
    assert!(near(row.left(), 28.0), "{row}");

    let [low, high, tall] = places(
        r#"{"kind":"row","children":[
          {"kind":"text","text":"Low"},
          {"kind":"text","text":"High","style":{"height":80}}, {"kind":"button","text":"Tall"}]}"#,
        ["Low", "High", "Tall"],
    );
    assert!(near(low.center().y, high.center().y), "{low} {high}");
    assert!(near(tall.center().y, high.center().y), "{tall} {high}");

    // Every element takes the width, or in a row the height.
    let [one, two] = places(
        r#"{"align":"stretch","children":[
          {"kind":"button","text":"One"},{"kind":"field","text":"Two"}]}"#,
        ["One", "Two"],
    );
    assert!(
        near(one.width(), 284.0) && two.width() > 260.0,
        "{one} {two}"
    );
    let [one, _] = places(
        r#"{"kind":"row","align":"stretch","children":[
          {"kind":"button","text":"One"},{"kind":"text","text":"Two","style":{"height":80}}]}"#,
        ["One", "Two"],
    );
    assert!(near(one.height(), 80.0), "{one}");
}

#[test]
fn every_element_has_a_width_a_margin_and_padding() {
    let [text, button, below] = places(
        r##"{"gap":0,"children":[
          {"kind":"text","text":"Text","style":{"width":120,"paddingY":10,"margin":5,"background":"#ff0000"}},
          {"kind":"button","text":"Press","style":{"width":150,"margin":7}},
          {"kind":"check","text":"Tick","style":{"width":90}}]}"##,
        ["Text", "Press", "Tick"],
    );
    assert!(
        near(text.width(), 120.0) && near(text.left(), 33.0),
        "{text}"
    );
    assert!(text.height() > 30.0, "{text}");
    assert!(near(button.top(), text.bottom() + 12.0), "{button}");
    assert!(
        near(below.width(), 90.0) && near(below.top(), button.bottom() + 7.0),
        "{below}"
    );
}

#[test]
fn long_text_wraps_or_ends_in_dots_and_leaves_room_for_a_button() {
    let long = "many words ".repeat(20);
    let tree = |wrap: bool| {
        format!(
            r#"{{"kind":"row","children":[
              {{"kind":"text","text":"{long}","wrap":{wrap}}},{{"kind":"button","text":"Go"}}]}}"#
        )
    };
    let [text, button] = places(&tree(true), [&long, "Go"]);
    assert!(
        text.height() > 50.0 && button.right() <= 313.0,
        "{text} {button}"
    );
    let [text, button] = places(&tree(false), [&long, "Go"]);
    assert!(
        text.height() < 30.0 && button.right() <= 313.0,
        "{text} {button}"
    );
}

#[test]
fn a_row_goes_on_below_where_it_is_full() {
    let button = |n| format!(r#"{{"kind":"button","text":"B{n}","style":{{"width":100}}}}"#);
    let all: Vec<_> = (0..5).map(button).collect();
    let tree = format!(
        r#"{{"kind":"row","wrap":true,"gap":10,"children":[{}]}}"#,
        all.join(",")
    );
    let [first, second, third, last] = places(&tree, ["B0", "B1", "B2", "B4"]);
    assert!(
        near(first.top(), second.top()) && near(second.left(), 138.0),
        "{second}"
    );
    assert!(
        near(third.left(), 28.0) && near(third.top(), first.bottom() + 10.0),
        "{third}"
    );
    assert!(near(last.top(), third.bottom() + 10.0), "{last}");
}

/// A title above, a button below, and between them what is left of the window.
fn scrolling(count: usize, from: usize, rows: std::ops::Range<usize>) -> String {
    let rows: Vec<_> = rows
        .map(|n| format!(r#"{{"kind":"button","text":"Row {n}"}}"#))
        .collect();
    format!(
        r#"{{"children":[{{"kind":"text","text":"Top"}},
          {{"scroll":true,"children":[{{"kind":"list","count":{count},"from":{from},"rowHeight":20,"children":[{}]}}]}},
          {{"kind":"button","text":"Bottom"}}]}}"#,
        rows.join(",")
    )
}

#[test]
fn a_column_scrolls_in_the_height_that_is_left() {
    let [bottom, first] = places(&scrolling(1000, 0, 0..40), ["Bottom", "Row 0"]);
    // The harness is 260 high.
    assert!(near(bottom.bottom(), 232.0), "{bottom}");
    assert!(near(first.width(), 284.0), "{first}");
}

#[test]
fn a_list_asks_for_the_rows_near_the_screen_once() {
    let mut app = harness(System::Macos, false, &scrolling(100_000, 0, 0..40));
    app.run();
    assert_eq!(events(&app), []);
    let over = spot(&app, "Row 2").center();
    app.event(egui::Event::PointerMoved(over));
    app.event(egui::Event::MouseWheel {
        unit: egui::MouseWheelUnit::Point,
        delta: Vec2::new(0.0, -4000.0),
        phase: egui::TouchPhase::Move,
        source: egui::MouseWheelSource::Unknown,
        modifiers: Modifiers::NONE,
    });
    app.run_steps(60);
    let Some(Event::Seen { path, first, last }) = events(&app).pop() else {
        panic!("{:?}", events(&app));
    };
    assert_eq!((first, path.len()), (200, 3));
    assert!((205..=215).contains(&last), "{last}");
    let count = events(&app).len();
    // The script draws those rows, and a press names its own one.
    let n = app.state().events.last().unwrap().n;
    app.state_mut().next = drawing(Node::parse(&scrolling(100_000, 190, 190..230)).unwrap(), n);
    app.run();
    assert_eq!(events(&app).len(), count);
    app.get_by_label("Row 203").click();
    app.run();
    let Some(Event::Click { path }) = events(&app).pop() else {
        panic!("{:?}", events(&app));
    };
    assert_eq!((path[2].at, path[3].at, path[3].of), (0, 203, 100_000));
}

const NUMBER: &str = r#"{"children":[
  {"kind":"number","text":"Size","number":5,"min":0,"max":10,"step":0.5}]}"#;

#[test]
fn a_number_field_tells_only_numbers_that_fit() {
    let mut app = harness(System::Macos, false, NUMBER);
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    let numbers = |app: &Harness<State>| -> Vec<f64> {
        let number = |event| match event {
            Event::Number { number, .. } => number,
            other => panic!("{other:?}"),
        };
        events(app).into_iter().map(number).collect()
    };
    let shown = |app: &Harness<State>| app.get_by_role(Role::TextInput).value().unwrap();
    app.get_by_role(Role::TextInput).type_text(".");
    app.run();
    // The same number, which is no news, and stays as it was typed.
    answer(&mut app, 0, |_| {});
    assert_eq!((numbers(&app), shown(&app)), (vec![], "5.".into()));
    app.get_by_role(Role::TextInput).type_text("5");
    app.run();
    app.get_by_role(Role::TextInput).type_text("x");
    app.run();
    answer(&mut app, 1, |root| root.children[0].number = 5.5);
    assert_eq!((numbers(&app), shown(&app)), (vec![5.5], "5.5x".into()));
    for _ in 0..2 {
        app.key_press(Key::Backspace);
        app.run();
    }
    app.key_press(Key::ArrowUp);
    app.run();
    assert_eq!(
        (numbers(&app), shown(&app)),
        (vec![5.5, 5.0, 5.5], "5.5".into())
    );
    app.key_press_modifiers(Modifiers::COMMAND, Key::A);
    app.get_by_role(Role::TextInput).type_text("99");
    app.run();
    assert_eq!(numbers(&app).len(), 3);
    // The script takes another one, and that is shown.
    answer(&mut app, 3, |root| root.children[0].number = 1.0);
    assert_eq!(shown(&app), "1");
}

const LEAVES: &str = r#"{"children":[
  {"kind":"button","text":"Save"},{"kind":"timer","every":100},
  {"kind":"field","text":"Name","value":"Ann","live":false,"leaves":true}]}"#;

#[test]
fn a_field_tells_its_text_when_a_person_is_done() {
    let start = || {
        let mut app = harness(System::Macos, false, LEAVES);
        app.run_steps(2);
        app.get_by_role(Role::TextInput).focus();
        app.run_steps(2);
        app.get_by_role(Role::TextInput).type_text("a");
        app.run_steps(20);
        // A drawing for the timer does not take back what is being typed.
        app.state_mut().next = drawing(Node::parse(LEAVES).unwrap(), 1);
        app.run_steps(2);
        assert_eq!(
            app.get_by_role(Role::TextInput).value().as_deref(),
            Some("Anna")
        );
        app.state_mut().events.clear();
        app
    };
    let left = Event::Leave {
        path: path(LEAVES, &[2]),
        value: "Anna".into(),
    };
    let told = |app: &Harness<State>| -> Vec<Event> {
        let mut all = events(app);
        all.retain(|event| !matches!(event, Event::Tick { .. }));
        all
    };
    // The button is drawn first, and still finds the new text.
    let mut app = start();
    app.get_by_role_and_label(Role::Button, "Save").click();
    app.run_steps(3);
    let save = Event::Click {
        path: path(LEAVES, &[0]),
    };
    assert_eq!(told(&app), [left.clone(), save]);
    let mut app = start();
    app.key_press(Key::Enter);
    app.run_steps(3);
    let enter = Event::Enter {
        path: path(LEAVES, &[2]),
    };
    assert_eq!(told(&app), [left.clone(), enter]);
    let mut app = start();
    app.key_press(Key::Tab);
    app.run_steps(3);
    assert_eq!(told(&app), std::slice::from_ref(&left));
    // The window closes while the field has the focus.
    let mut app = start();
    let last = app.state_mut().view.end();
    assert_eq!(last.last().map(|sent| &sent.event), Some(&left));
}

const CARD: &str = r#"{"children":[{"kind":"box","clicks":true,"children":[{"children":[
  {"kind":"text","text":"Order"},{"kind":"text","text":"Two days"},
  {"kind":"button","text":"Remove"}]}]}]}"#;

#[test]
fn a_box_is_a_button_around_other_buttons() {
    let mut app = harness(System::Macos, false, CARD);
    app.run();
    app.get_by_label("Remove").click();
    app.run();
    let remove = Event::Click {
        path: path(CARD, &[0, 0, 2]),
    };
    assert_eq!(events(&app), std::slice::from_ref(&remove));
    let on = spot(&app, "Two days").center();
    app.event(egui::Event::PointerMoved(on));
    pointer(&mut app, on, true);
    pointer(&mut app, on, false);
    let card = Event::Click {
        path: path(CARD, &[0]),
    };
    assert_eq!(events(&app), [remove, card.clone()]);
    app.get_by_role_and_label(Role::Button, "Order Two days")
        .focus();
    app.run();
    app.key_press(Key::Space);
    app.run();
    assert_eq!(events(&app).len(), 3);
    assert_eq!(events(&app)[2], card);
}

#[test]
fn an_error_is_shown_above_the_last_drawing_until_the_next_one() {
    let mut app = harness(System::Macos, false, CANCEL);
    app.run();
    let before = spot(&app, "Cancel");
    app.state_mut().next = Some(Update {
        error: Some("It broke".into()),
        ..Update::default()
    });
    app.run();
    let bar = app.get_by_role(Role::Alert).rect();
    assert!(
        bar.top() >= 28.0 && bar.bottom() < spot(&app, "Cancel").top(),
        "{bar}"
    );
    answer(&mut app, 0, |_| {});
    assert!(app.query_by_role(Role::Alert).is_none());
    assert_eq!(spot(&app, "Cancel"), before);
}

#[test]
fn a_window_below_another_rests() {
    let timer = r#"{"children":[{"kind":"timer","every":100},{"kind":"button","text":"Go"}]}"#;
    let mut app = harness(System::Macos, false, timer);
    app.run_steps(20);
    assert_eq!(events(&app).len(), 1);
    app.state_mut().view.asleep = true;
    app.state_mut().next = drawing(Node::parse(timer).unwrap(), 1);
    app.run_steps(40);
    assert_eq!(events(&app).len(), 1);
    app.state_mut().view.asleep = false;
    app.run_steps(20);
    assert_eq!(events(&app).len(), 2);
}

#[test]
fn enter_answers_a_question() {
    let question = r#"{"children":[{"kind":"button","text":"No"},
      {"kind":"button","text":"Yes","variant":"primary"}]}"#;
    let mut app = harness(System::Macos, false, question);
    app.state_mut().view.answers = true;
    app.run();
    app.key_press(Key::Enter);
    app.run();
    let path = path(question, &[1]);
    assert_eq!(events(&app), [Event::Click { path }]);
}

#[test]
fn a_title_and_a_timer_take_no_room() {
    let bare = r#"{"children":[{"kind":"text","text":"One"},{"kind":"text","text":"Two"}]}"#;
    let more = r#"{"children":[{"kind":"title","text":"T"},{"kind":"text","text":"One"},
      {"kind":"timer","every":1000},{"kind":"text","text":"Two"}]}"#;
    let mut app = harness(System::Macos, false, more);
    app.run_steps(3);
    let [one, two] = places(bare, ["One", "Two"]);
    assert_eq!((spot(&app, "One"), spot(&app, "Two")), (one, two));
    assert_eq!(app.state().root.title(), Some("T"));
}

const LAYOUT: &str = r##"{"align":"stretch","children":[
  {"kind":"text","text":"Layout \ud83d\ude80 \u96ea","align":"center","style":{"size":24,"weight":"light"}},
  {"kind":"row","wrap":true,"children":[
    {"kind":"button","text":"One"},{"kind":"button","text":"Two"},{"kind":"button","text":"Three"},
    {"kind":"button","text":"Four","variant":"primary"},{"kind":"button","text":"Five"}]},
  {"kind":"number","text":"Size","number":50,"min":0,"max":10,"step":1},
  {"kind":"box","clicks":true,"style":{"background":"lightyellow","paddingX":10,"paddingY":8,"border":"gold","borderWidth":1},
    "children":[{"kind":"text","text":"A card that is a button","wrap":false}]},
  {"scroll":true,"children":[{"kind":"list","count":50,"rowHeight":22,"children":[
    {"kind":"text","text":"Row 0"},{"kind":"text","text":"Row 1"},{"kind":"text","text":"Row 2"}]}]}]}"##;

const MENUS: &str = r#"{"kind":"column","children":[
    {"kind":"menu","text":"File","children":[
        {"kind":"item","text":"New","keys":"mod+n"},
        {"kind":"line"},
        {"kind":"item","text":"Old","keys":"mod+o","disabled":true},
        {"kind":"menu","text":"More","children":[{"kind":"item","text":"Inner","keys":"f5"}]}]},
    {"kind":"menu","text":"Off","disabled":true,"children":[{"kind":"item","text":"Never","keys":"f6"}]},
    {"kind":"field","text":"Name","value":""}]}"#;

fn menus(bar: bool) -> Harness<'static, State> {
    let mut app = harness(System::Gnome, false, MENUS);
    app.state_mut().view.bar = bar;
    app.state_mut().view.keys = true;
    app.run();
    app
}

fn click(app: &mut Harness<State>, role: Role, label: &str) {
    app.run();
    let at = centre(app, role, label);
    app.event(egui::Event::PointerMoved(at));
    app.run();
    pointer(app, at, true);
    pointer(app, at, false);
    app.run();
}

fn clicked(app: &Harness<State>) -> Vec<Vec<usize>> {
    let places = |event| match event {
        Event::Click { path } => Some(path.iter().skip(1).map(|step| step.at).collect()),
        _ => None,
    };
    events(app).into_iter().filter_map(places).collect()
}

#[test]
fn a_menu_opens_and_an_item_names_itself() {
    let mut app = menus(true);
    assert!(app.query_by_label("New").is_none());
    click(&mut app, Role::MenuItem, "File");
    click(&mut app, Role::MenuItem, "Old");
    assert!(clicked(&app).is_empty());
    click(&mut app, Role::MenuItem, "New");
    assert_eq!(clicked(&app), [vec![0, 0]]);
    app.run();
    assert!(app.query_by_label("New").is_none());
    // One menu inside another.
    click(&mut app, Role::MenuItem, "File");
    click(&mut app, Role::MenuItem, "More");
    click(&mut app, Role::MenuItem, "Inner");
    assert_eq!(clicked(&app), [vec![0, 0], vec![0, 3, 0]]);
}

#[test]
fn a_menu_bar_takes_room_only_where_the_system_has_none() {
    let top = |app: &Harness<State>| centre(app, Role::TextInput, "Name").y;
    let (with, without) = (menus(true), menus(false));
    assert!(with.query_by_label("File").is_some() && without.query_by_label("File").is_none());
    assert!(top(&with) > top(&without));
}

#[test]
fn keys_choose_an_item_while_a_person_types() {
    let mut app = menus(false);
    click(&mut app, Role::TextInput, "Name");
    app.key_press_modifiers(Modifiers::COMMAND, Key::N);
    app.key_press(Key::F5);
    // One switched off, one in a menu that is, and keys that are others.
    app.key_press_modifiers(Modifiers::COMMAND, Key::O);
    app.key_press(Key::F6);
    app.key_press_modifiers(Modifiers::COMMAND | Modifiers::SHIFT, Key::N);
    app.run();
    assert_eq!(clicked(&app), [vec![0, 0], vec![0, 3, 0]]);
}

#[test]
fn the_about_item_is_that_of_the_window_program() {
    let mut app = menus(true);
    app.state_mut().view.about = Some("Notes".into());
    app.run();
    let own = app.state().view.menus(&app.state().root);
    let about = |entry: &kscript_desktop::menu::Entry| match &entry.does {
        Does::Menu(inner) => inner.iter().any(|entry| entry.does == Does::About),
        _ => false,
    };
    let menu = own.iter().find(|entry| about(entry)).unwrap();
    assert_eq!(menu.app, cfg!(target_os = "macos"));
    let title = menu.text.clone();
    click(&mut app, Role::MenuItem, &title);
    click(&mut app, Role::MenuItem, "About Notes");
    assert!(app.state().view.asked && clicked(&app).is_empty());
}

#[test]
fn menus_that_cannot_work_are_refused_by_name() {
    let one = |keys: &str| format!(r#"{{"kind":"item","text":"a","keys":"{keys}"}}"#);
    let menu = |inner: &str| format!(r#"{{"kind":"menu","text":"m","children":[{inner}]}}"#);
    let code = |text: &str| Node::parse(text).unwrap_err();
    assert_eq!(code(&menu(&one("mod+nn"))), "keys-mod_nn");
    assert_eq!(code(&menu(&one("mod+c"))), "edits-mod_c");
    let twice = format!("{},{}", one("mod+shift+n"), one("shift+mod+n"));
    assert_eq!(code(&menu(&twice)), "same-mod_shift_n");
    // An item outside a menu, and a button inside one.
    assert_eq!(code(&one("mod+n")), "input");
    assert_eq!(code(&menu(r#"{"kind":"button","text":"a"}"#)), "input");
}

/// The words on the screen, wherever they are drawn.
fn drawn(app: &Harness<State>, words: &str) -> bool {
    fn within(shape: &egui::Shape, words: &str) -> bool {
        match shape {
            egui::Shape::Vec(all) => all.iter().any(|shape| within(shape, words)),
            egui::Shape::Text(text) => text.galley.text() == words,
            _ => false,
        }
    }
    let shapes = &app.output().shapes;
    shapes.iter().any(|clipped| within(&clipped.shape, words))
}

#[test]
fn the_pointer_shows_the_words_about_any_element() {
    for element in [
        r#""kind":"text","text":"Aim""#,
        r#""kind":"button","text":"Aim""#,
        r#""kind":"check","text":"Aim""#,
        r#""kind":"box","children":[{"kind":"text","text":"Aim"}]"#,
        r#""kind":"column","children":[{"kind":"text","text":"Aim"}]"#,
    ] {
        let root = format!(
            r#"{{"kind":"column","children":[{{{element},"tooltip":"More about it"}},{{"kind":"text","text":"Away"}}]}}"#
        );
        let mut app = harness(System::Macos, false, &root);
        app.run();
        let (on, off) = (spot(&app, "Aim").center(), spot(&app, "Away").center());
        for (at, seen) in [(off, false), (on, true)] {
            app.hover_at(at);
            for _ in 0..90 {
                app.step();
            }
            assert_eq!(drawn(&app, "More about it"), seen, "{element}");
        }
    }
}

#[test]
fn a_field_gives_its_text_to_the_clipboard_and_takes_the_clipboard() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    app.key_press_modifiers(Modifiers::COMMAND, Key::A);
    app.run();
    app.event(egui::Event::Copy);
    app.step();
    let copied = app.output().platform_output.commands.clone();
    assert!(copied.contains(&egui::OutputCommand::CopyText("Ann".into())));
    app.event(egui::Event::Paste("Zoë 漢字".into()));
    app.run();
    let typed = events(&app).pop();
    assert!(matches!(typed, Some(Event::Change { value, .. }) if value == "Zoë 漢字"));
}

// Linux has the fonts a person installs, so there is nothing to count on.
#[cfg(any(target_os = "macos", windows))]
#[test]
fn text_of_any_language_has_letters() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    let words = [
        "Żółć",
        "Ελλάδα",
        "Київ",
        "漢字",
        "かな",
        "한국어",
        "ไทย",
        "हिन्दी",
        "עברית",
        "عربي",
    ];
    for weight in kscript_desktop::style::Weight::ALL {
        let font = egui::FontId::new(14.0, weight.family());
        for word in words {
            // The first look at a letter asks the system for its font.
            app.ctx.fonts_mut(|fonts| {
                fonts.layout_no_wrap(word.into(), font.clone(), egui::Color32::BLACK)
            });
            app.run();
            let known = app.ctx.fonts_mut(|fonts| fonts.has_glyphs(&font, word));
            assert!(known, "{word} {weight:?}");
        }
    }
}

#[cfg(any(target_os = "macos", windows))]
#[test]
fn emoji_are_drawn() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    // Faces, a flag, a skin tone and a family are each one picture or more.
    let words = ["😀", "🚀", "🌳", "❤️", "👍🏽", "🇳🇴", "👩\u{200d}👩\u{200d}👧"];
    let font = egui::FontId::new(40.0, kscript_desktop::style::Weight::ALL[1].family());
    for word in words {
        app.ctx.fonts_mut(|fonts| {
            fonts.layout_no_wrap(word.into(), font.clone(), egui::Color32::BLACK)
        });
        app.run();
        let known = app.ctx.fonts_mut(|fonts| fonts.has_glyphs(&font, word));
        assert!(known, "{word}");
        let drawn = app.ctx.fonts_mut(|fonts| {
            fonts.layout_no_wrap(word.into(), font.clone(), egui::Color32::BLACK)
        });
        assert!(
            drawn.num_vertices > 0 && drawn.size().x > 0.0,
            "{word} has no picture"
        );
    }
    // The system has them in colour, and the text colour does not paint over that.
    let colours = app.ctx.fonts(|fonts| {
        let atlas = fonts.image();
        atlas
            .pixels()
            .iter()
            .filter(|pixel| pixel.a() > 200 && pixel.r().abs_diff(pixel.b()) > 60)
            .count()
    });
    assert!(colours > 100, "{colours} coloured points");
}

#[cfg(any(target_os = "macos", windows))]
#[test]
fn every_weight_is_drawn_in_its_own_way() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    let widths = kscript_desktop::style::Weight::ALL.map(|weight| {
        let font = egui::FontId::new(40.0, weight.family());
        app.ctx.fonts_mut(|fonts| {
            let words = fonts.layout_no_wrap("Hamburgefonts".into(), font, egui::Color32::BLACK);
            words.size().x
        })
    });
    assert!(widths.is_sorted_by(|one, next| one < next), "{widths:?}");
}
