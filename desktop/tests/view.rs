use eframe::egui::{Key, Vec2, accesskit::Role};
use egui_kittest::{Harness, kittest::Queryable};
use kscript_desktop::{
    style::{Colour, Look, Style, System},
    tree::{Node, Window},
    view::{Event, Sent, Step, View, fonts},
};
use std::collections::BTreeMap;

struct State {
    view: View,
    look: Look,
    root: Node,
    events: Vec<Sent>,
}

fn path(steps: &[(usize, usize)]) -> Vec<Step> {
    let step = |&(at, of)| Step { at, of, key: None };
    steps.iter().map(step).collect()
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
    change(&mut state.root);
    state.view.redrawn(seen);
    app.run();
}

fn harness(system: System, dark: bool, root: &str) -> Harness<'static, State> {
    let state = State {
        view: View::default(),
        look: Look::new(system, dark, None, &BTreeMap::new()),
        root: Node::parse(root).unwrap(),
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
                    events,
                } = state;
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
    let path = path(&[(1, 4), (0, 3)]);
    assert_eq!(events(&app), [Event::Click { path }]);
}

#[test]
fn a_box_reports_the_state_it_would_have() {
    let mut app = harness(System::Windows, false, FORM);
    app.run();
    app.get_by_role_and_label(Role::CheckBox, "Keep on top")
        .click();
    app.run();
    let path = path(&[(3, 4)]);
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
    let step = Step {
        at: 1,
        of: 2,
        key: Some("tea".into()),
    };
    assert_eq!(events(&app), [Event::Click { path: vec![step] }]);
}

#[test]
fn enter_is_told_and_the_field_stays_ready() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    app.key_press(Key::Enter);
    app.run();
    let path = path(&[(2, 4)]);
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
    let path = path(&[(0, 1)]);
    assert_eq!(events(&app), [Event::Choose { path, chosen: 2 }]);
    assert!(app.query_by_label("Purple").is_none());
}

#[test]
fn a_timer_waits_for_the_script_before_it_ticks_again() {
    let timer = r#"{"children":[{"kind":"timer","every":100}]}"#;
    let mut app = harness(System::Macos, false, timer);
    app.run_steps(20);
    assert_eq!(events(&app).len(), 1);
    app.state_mut().view.redrawn(1);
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
