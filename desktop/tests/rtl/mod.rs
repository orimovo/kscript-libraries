//! Right-to-left text in the patched toolkit (vendor/epaint).
use eframe::egui::{
    self, Color32, FontId,
    epaint::text::{Galley, LayoutJob, Row, cursor::CCursor},
};
use egui_kittest::{Harness, kittest::Queryable};
use kscript_desktop::{
    style::{Look, System},
    tree::Node,
    view::{View, fonts},
};
use std::{collections::BTreeMap, sync::Arc};

/// The fonts as the program sets them up.
fn set_up(ctx: &egui::Context) {
    ctx.set_fonts(fonts());
    ctx.add_font_provider(Arc::new(
        egui_system_font_provider::SystemFontProvider::new(),
    ));
    ctx.set_missing_glyph_policy(egui::epaint::text::MissingGlyphPolicy::Tofu);
}

fn lay(job: LayoutJob) -> Arc<Galley> {
    let ctx = egui::Context::default();
    set_up(&ctx);
    // The fonts are loaded in the first pass.
    let mut first = ctx.run_ui(egui::RawInput::default(), |_| {});
    first.textures_delta.clear();
    let mut galley = None;
    let mut second = ctx.run_ui(egui::RawInput::default(), |ui| {
        galley = Some(ui.fonts_mut(|fonts| fonts.layout_job(job.clone())));
    });
    second.textures_delta.clear();
    galley.unwrap()
}

fn layout(text: &str, wrap: f32) -> Arc<Galley> {
    let font = FontId::proportional(16.0);
    lay(LayoutJob::simple(text.into(), font, Color32::BLACK, wrap))
}

/// The characters of a row from left to right, as a person sees them.
fn seen(row: &Row) -> String {
    let mut boxes: Vec<_> = row
        .glyphs
        .iter()
        .filter(|g| g.advance_width > 0.0)
        .collect();
    boxes.sort_by(|a, b| a.pos.x.total_cmp(&b.pos.x));
    boxes.iter().map(|g| g.chr).collect()
}

fn one(text: &str) -> String {
    seen(&layout(text, f32::INFINITY).rows[0])
}

#[test]
fn text_without_right_to_left_letters_is_as_before() {
    let galley = layout("abc (1) def", f32::INFINITY);
    let row = &galley.rows[0];
    assert!(!row.rtl && row.extra.is_empty());
    assert!(row.glyphs.iter().all(|g| g.level == 0));
    assert_eq!(seen(row), "abc (1) def");
}

#[test]
fn letters_and_numbers_are_in_reading_order() {
    assert_eq!(one("שלום"), "םולש");
    assert_eq!(one("שלום עולם"), "םלוע םולש");
    assert_eq!(one("abc שלום def"), "abc םולש def");
    assert_eq!(one("שלום 123 abc"), "abc 123 םולש");
    assert_eq!(one("abc שלום עולם."), "abc םלוע םולש.");
    // The brackets change places, and the shaper mirrors their pictures.
    assert_eq!(one("(שלום)"), ")םולש(");
}

#[test]
fn every_character_keeps_one_glyph_in_the_order_of_the_text() {
    // Ligatures, vowel marks, joiners, two scripts, emoji and several lines.
    for text in [
        "لا إله",
        "مَرْحَبًا",
        "می\u{200c}خواهم",
        "שָׁלוֹם مرحبا 👍🏽 abc",
        "שלום\nabc\nسلام",
        "\tשלום\t1",
        "\u{200f}abc",
    ] {
        let galley = layout(text, f32::INFINITY);
        let back: String = galley
            .rows
            .iter()
            .flat_map(|row| {
                row.glyphs
                    .iter()
                    .map(|g| g.chr)
                    .chain(row.ends_with_newline.then_some('\n'))
            })
            .collect();
        assert_eq!(back, text);
    }
}

#[test]
fn arabic_letters_are_joined() {
    let alone = layout("ب", f32::INFINITY).rows[0].glyphs[0].uv_rect;
    for text in ["ببب", "abc ببب", "שלום ببب"] {
        let galley = layout(text, f32::INFINITY);
        let letters: Vec<_> = galley.rows[0]
            .glyphs
            .iter()
            .filter(|g| g.chr == 'ب')
            .map(|g| g.uv_rect.size)
            .collect();
        // The first, the middle and the last form all differ from the one alone.
        assert_eq!(letters.len(), 3);
        assert!(letters.iter().all(|&size| size != alone.size), "{text}");
        assert_ne!(letters[0], letters[1], "{text}");
    }
}

#[test]
fn wrapped_rows_read_from_the_top() {
    let galley = layout("אחד שתיים שלוש ארבע חמש שש", 90.0);
    assert!(galley.rows.len() > 1);
    let first = seen(&galley.rows[0]);
    assert!(first.trim_start().ends_with("דחא"), "{first}");
    assert!(seen(&galley.rows[galley.rows.len() - 1]).contains("שש"));
}

#[test]
fn the_caret_starts_at_the_right_and_a_click_finds_it_again() {
    let galley = layout("שלום", f32::INFINITY);
    let x = |column: usize| galley.pos_from_cursor(CCursor::new(column)).min.x;
    assert!((0..4).all(|column| x(column) > x(column + 1)));
    for column in 0..=4 {
        let click = egui::vec2(x(column), galley.rows[0].rect().center().y);
        assert_eq!(galley.cursor_from_pos(click).index.0, column);
    }
}

#[test]
fn arrows_move_the_way_they_point() {
    for text in ["שלום", "abc שלום def", "שלום 123 abc"] {
        let galley = layout(text, f32::INFINITY);
        let x = |c: CCursor| galley.pos_from_cursor(c).min.x;
        for right in [false, true] {
            // From one end of the row to the other, always further.
            let columns = 0..=text.chars().count();
            let mut at = columns
                .map(CCursor::new)
                .min_by(|a, b| {
                    let (a, b) = (x(*a), x(*b));
                    if right {
                        a.total_cmp(&b)
                    } else {
                        b.total_cmp(&a)
                    }
                })
                .unwrap();
            let mut steps = 0;
            loop {
                let next = if right {
                    galley.cursor_right_one_character(&at)
                } else {
                    galley.cursor_left_one_character(&at)
                };
                if next.index == at.index {
                    break;
                }
                assert!(
                    if right {
                        x(next) > x(at)
                    } else {
                        x(next) < x(at)
                    },
                    "{text}"
                );
                at = next;
                steps += 1;
            }
            assert!(steps >= text.chars().count() - 2, "{text}: {steps}");
        }
    }
}

#[test]
fn a_row_cut_short_ends_in_dots_on_the_left() {
    let whole = layout("שלום עולם", f32::INFINITY).size().x;
    let font = FontId::proportional(16.0);
    let mut job = LayoutJob::simple_singleline("שלום עולם".into(), font, Color32::BLACK);
    job.wrap = egui::text::TextWrapping::truncate_at_width(whole / 2.0);
    let galley = lay(job);
    assert!(galley.elided);
    assert!(seen(&galley.rows[0]).starts_with('…'));
}

#[test]
fn text_from_the_right_stands_at_the_right() {
    let tree = r#"{"kind":"column","children":[
      {"kind":"text","text":"abc"},
      {"kind":"text","text":"שלום"},
      {"kind":"text","text":"a wide line that gives the column its width"}]}"#;
    let mut view = View::default();
    let look = Look::new(System::Gnome, false, None, &BTreeMap::new());
    let root = Node::parse(tree).unwrap();
    let mut ready = false;
    let mut app = Harness::builder()
        .with_size(egui::vec2(340.0, 200.0))
        .build_ui(move |ui| {
            if !ready {
                set_up(ui.ctx());
                ready = true;
                return;
            }
            view.renew(ui, &mut root.clone(), &mut None);
            view.show(ui, &look, &root);
        });
    app.run();
    let width = |label| app.get_by_label(label).rect().width();
    // It takes the whole line, so that it can stand at its end.
    assert!(width("שלום") > 3.0 * width("abc"));
}
