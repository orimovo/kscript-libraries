use eframe::egui::{Vec2, accesskit::Role};
use egui_kittest::{Harness, kittest::Queryable};
use kscript_desktop::{
    style::{Look, System},
    tree::{Node, Window},
    view::{Event, View, fonts},
};
use std::collections::BTreeMap;

struct State {
    view: View,
    look: Look,
    root: Node,
    events: Vec<Event>,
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
        .with_size(Vec2::new(320.0, 200.0))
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
  {"kind":"text","text":"Counter 3","style":{"shape":{"size":26,"weight":"bold"}}},
  {"kind":"row","children":[
    {"kind":"button","text":"Add one","variant":"primary"},
    {"kind":"button","text":"Reset"},
    {"kind":"button","text":"Off","disabled":true}]},
  {"kind":"field","placeholder":"Your name","value":"Ann"},
  {"kind":"check","text":"Keep on top","on":true}]}"#;

#[test]
fn a_press_names_the_element_and_a_disabled_one_is_silent() {
    let mut app = harness(System::Macos, false, FORM);
    app.run();
    app.get_by_role_and_label(Role::Button, "Add one").click();
    app.get_by_role_and_label(Role::Button, "Off").click();
    app.run();
    let id = "0.1.0".into();
    assert_eq!(app.state().events, [Event::Click { id }]);
}

#[test]
fn a_box_reports_the_state_it_would_have() {
    let mut app = harness(System::Windows, false, FORM);
    app.run();
    app.get_by_role_and_label(Role::CheckBox, "Keep on top")
        .click();
    app.run();
    let id = "0.3".into();
    assert_eq!(app.state().events, [Event::Toggle { id, on: false }]);
}

#[test]
fn typing_survives_a_late_redraw_and_yields_to_a_new_text() {
    let mut app = harness(System::Gnome, true, FORM);
    app.run();
    app.get_by_role(Role::TextInput).focus();
    app.run();
    app.get_by_role(Role::TextInput).type_text("e");
    app.run();
    let sent = |app: &Harness<State>| match app.state().events.last() {
        Some(Event::Change { value, .. }) => value.clone(),
        other => panic!("{other:?}"),
    };
    assert_eq!(sent(&app), "Anne");
    app.state_mut().root.children[2].value = "Bo".into();
    app.run();
    assert_eq!(
        app.get_by_role(Role::TextInput).value().as_deref(),
        Some("Bo")
    );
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
        (r#"{"style":{"normal":{"background":"url(x)"}}}"#, "input"),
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
            let mut app = harness(system, dark, FORM);
            app.run();
            let Ok(dir) = std::env::var("KSCRIPT_SHOTS") else {
                continue;
            };
            let scheme = if dark { "dark" } else { "light" };
            let file = format!("{dir}/{name}-{scheme}.png");
            app.render().unwrap().save(file).unwrap();
        }
    }
}
