//! Draws the tree with the look of a system and reports what a person did.
use crate::{
    layout::{Room, Size},
    menu::{self, Does, Entry},
    style::{Look, Paint, State, Style, TextAlign, Weight},
    tree::{Kind, Node},
};
use eframe::egui::{
    self, Align, Align2, Color32, CornerRadius, CursorIcon, FontData, FontDefinitions, Id, Key,
    Margin, Painter, Pos2, Rect, Response, Role, Sense, Shadow, Shape, Stroke, StrokeKind,
    TextEdit, Ui, UiBuilder, Vec2, WidgetInfo, accesskit,
    epaint::{Mesh, RectShape},
    text::LayoutJob,
    text_edit::TextEditState,
    text_selection::LabelSelectionState,
    vec2,
};
use serde::Serialize;
use std::{
    collections::{HashMap, HashSet, hash_map::RandomState},
    hash::BuildHasher,
    sync::Arc,
};

/// Characters a person can type into one element. A frame of the host holds one
/// megabyte, and a script whose event does not fit is stopped.
const TYPED: usize = 100_000;
/// Drawings in a row that may each change a size before it is left at that.
const SETTLES: usize = 8;

/// One step down the tree, from the root on: which element, of how many, and
/// what the person saw there. The script follows it in the tree it has by then,
/// which can be a newer one. A step that no longer fits means the element moved
/// or changed, and the event is dropped instead of reaching another one.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Step {
    pub at: usize,
    pub of: usize,
    pub kind: Kind,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub key: Option<String>,
    /// The label, unless a key says which element it is.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
}

/// A chosen option is named itself, as its place in the list can have changed.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
pub enum Event {
    Click {
        path: Vec<Step>,
    },
    Change {
        path: Vec<Step>,
        value: String,
    },
    Enter {
        path: Vec<Step>,
    },
    /// What a field holds once the person is done with it.
    Leave {
        path: Vec<Step>,
        value: String,
    },
    Toggle {
        path: Vec<Step>,
        on: bool,
    },
    /// The line's label and its place, which tells two lines of one label apart.
    Choose {
        path: Vec<Step>,
        value: String,
        at: usize,
    },
    Slide {
        path: Vec<Step>,
        number: f64,
    },
    Number {
        path: Vec<Step>,
        number: f64,
    },
    /// The first and the last row of a list that can be seen.
    Seen {
        path: Vec<Step>,
        first: usize,
        last: usize,
    },
    Tick {
        path: Vec<Step>,
    },
    Closed,
}

/// Events are numbered, and a drawing names the last one it answers.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Sent {
    pub n: u64,
    #[serde(flatten)]
    pub event: Event,
}

/// What the script answered to the events up to one.
#[derive(Default)]
pub struct Update {
    /// None leaves the last drawing.
    pub root: Option<Node>,
    /// What went wrong, for a line at the top of the window.
    pub error: Option<String>,
    pub answered: u64,
}

/// Where an element is, and who it is. A key keeps it the same element when it
/// moves among its neighbours.
pub(crate) struct Place<'a> {
    pub id: u64,
    at: usize,
    of: usize,
    pub node: &'a Node,
    above: Option<&'a Place<'a>>,
}

impl Step {
    pub fn to(node: &Node, at: usize, of: usize) -> Self {
        Self {
            at,
            of,
            kind: node.kind,
            key: node.key.clone(),
            text: node.key.is_none().then(|| node.text.clone()),
        }
    }
}

impl Place<'_> {
    pub fn path(&self) -> Vec<Step> {
        let mut path = self.above.map_or_else(Vec::new, Place::path);
        path.push(Step::to(self.node, self.at, self.of));
        path
    }

    pub fn widget(&self) -> Id {
        widget(self.id)
    }
}

fn widget(id: u64) -> Id {
    Id::unique(("kscript", id))
}

/// What a person entered and the script may not have answered yet.
#[derive(Default)]
struct Draft {
    text: String,
    number: f64,
    /// A number field holds what a person typed there.
    typed: bool,
    changed: u64,
}

#[derive(Default)]
pub struct View {
    /// Its own in each program, so that no two keys can be made to clash.
    ids: RandomState,
    drafts: HashMap<u64, Draft>,
    /// How large each element was the last time.
    pub(crate) sizes: HashMap<u64, Size>,
    /// How many drawings in a row changed a size.
    unsettled: usize,
    /// The rows each list has asked for.
    pub(crate) seen: HashMap<u64, (usize, usize)>,
    /// The field with a text the script has not heard of, as it hears of it
    /// only once the person is done.
    typing: Option<(u64, Vec<Step>, String)>,
    error: Option<String>,
    /// The colour behind what is drawn now.
    pub(crate) back: Color32,
    /// How large the window would be to show everything.
    pub content: Option<Vec2>,
    /// Another window stands on this one, so its timers rest.
    pub asleep: bool,
    /// Enter answers a question at once, with its primary button.
    pub answers: bool,
    /// Draws the menus at its top, as the system has no bar for this window.
    pub bar: bool,
    /// Listens for the keys of the menus, which no bar of the system does.
    pub keys: bool,
    /// The name of a packaged app, for the menu that tells about it.
    pub about: Option<String>,
    /// The person asked for that.
    pub asked: bool,
    /// When each timer is due. None waits for the script to answer the last tick.
    timers: HashMap<u64, Option<f64>>,
    pub(crate) alive: HashSet<u64>,
    /// The element the pointer went down on, until it is let go.
    pressed: Option<Vec<Step>>,
    sent: u64,
    answered: u64,
    events: Vec<Sent>,
}

/// The text face of the system where it is installed, and the bundled one else.
pub fn fonts() -> FontDefinitions {
    let mut fonts = FontDefinitions::default();
    // One variable file serves every weight. Otherwise there is a file for each.
    let faces: [&str; 4] = if cfg!(target_os = "macos") {
        ["/System/Library/Fonts/SFNS.ttf"; 4]
    } else if cfg!(windows) {
        [
            r"C:\Windows\Fonts\segoeuil.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\seguisb.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
        ]
    } else {
        ["/usr/share/fonts/Adwaita/AdwaitaSans-Regular.ttf"; 4]
    };
    let bundled = fonts.families[&egui::FontFamily::Proportional].clone();
    for (weight, path) in Weight::ALL.into_iter().zip(faces) {
        let mut names = bundled.clone();
        if let Ok(bytes) = std::fs::read(path) {
            let mut data = FontData::from_owned(bytes);
            data.tweak.coords.push(b"wght", weight.axis());
            let name = format!("system-{weight:?}");
            fonts.font_data.insert(name.clone(), Arc::new(data));
            names.insert(0, name);
        }
        fonts.families.insert(weight.family(), names);
    }
    fonts
}

pub(crate) fn radius(paint: &Paint) -> CornerRadius {
    CornerRadius::same(paint.radius.unwrap_or(0.0).clamp(0.0, 255.0) as u8)
}

/// A scope would take space of its own, and with it a second gap.
pub(crate) fn faded(ui: &Ui, paint: &Paint) -> Painter {
    let mut painter = ui.painter().clone();
    painter.multiply_opacity(paint.opacity.unwrap_or(1.0));
    painter
}

/// The box of a control: shadow, ring, fill, border.
pub(crate) fn shapes(rect: Rect, paint: &Paint, look: &Look) -> Vec<Shape> {
    let corners = radius(paint);
    let mut all = vec![];
    if let Some(shadow) = paint.shadow {
        let shadow = Shadow {
            offset: [0, paint.shadow_y.unwrap_or(1.0).round() as i8],
            blur: paint.shadow_blur.unwrap_or(2.0).round() as u8,
            spread: 0,
            color: shadow.resolve(look.accent),
        };
        all.push(shadow.as_shape(rect, corners).into());
    }
    let line = |width: Option<f32>, colour, kind| {
        let width = width.unwrap_or(0.0);
        let stroke = Stroke::new(width, look.colour(colour));
        let seen = colour.is_some() && width > 0.0;
        seen.then(|| RectShape::stroke(rect, corners, stroke, kind).into())
    };
    all.extend(line(paint.ring_width, paint.ring, StrokeKind::Outside));
    let border = line(paint.border_width, paint.border, StrokeKind::Inside);
    let top = look.colour(paint.background);
    if top != Color32::TRANSPARENT {
        all.push(RectShape::filled(rect, corners, top).into());
    }
    if let Some(end) = paint.background_end {
        // Inset by the radius, so the corners stay round.
        let inner = rect.shrink2(vec2(0.0, paint.radius.unwrap_or(0.0)));
        let end = end.resolve(look.accent);
        let mut mesh = Mesh::default();
        for (at, colour) in [
            (inner.left_top(), top),
            (inner.right_top(), top),
            (inner.right_bottom(), end),
            (inner.left_bottom(), end),
        ] {
            mesh.colored_vertex(at, colour);
        }
        mesh.add_triangle(0, 1, 2);
        mesh.add_triangle(0, 2, 3);
        all.push(mesh.into());
        let foot = Rect::from_min_max(Pos2::new(rect.left(), inner.bottom()), rect.max);
        let corners = CornerRadius {
            nw: 0,
            ne: 0,
            ..corners
        };
        all.push(RectShape::filled(foot, corners, end).into());
    }
    all.extend(border);
    all
}

pub(crate) fn surface(painter: &Painter, rect: Rect, paint: &Paint, look: &Look) {
    painter.extend(shapes(rect, paint, look));
}

/// One line of text, which ends in dots when it is wider than its room.
fn line(ui: &Ui, text: &str, style: &Style, room: f32) -> Arc<egui::Galley> {
    let mut job = LayoutJob::simple_singleline(text.to_owned(), style.font(), Color32::PLACEHOLDER);
    // Half a point more, as the room can be the width this very text asked for.
    job.wrap = egui::text::TextWrapping::truncate_at_width(room.max(1.0) + 0.5);
    ui.fonts_mut(|fonts| fonts.layout_job(job))
}

/// Is the first letter with a direction one of Arabic, Hebrew or another
/// script that reads from the right?
fn from_the_right(text: &str) -> bool {
    unicode_bidi::get_base_direction(text) == unicode_bidi::Direction::Rtl
}

/// The space of a control, in the size it asks for or in the room it is given.
fn space(at: Pos2, size: Vec2, room: Room) -> (Rect, Size) {
    let wide = room.fill.then_some(room.span).flatten();
    let size = Size::new(
        size,
        vec2(wide.unwrap_or(size.x), room.high.unwrap_or(size.y)),
    );
    (Rect::from_min_size(at, size.shown), size)
}

/// How high a control is. The sheet has a height for text of its own size.
fn height(node: &Node, style: &Style, text: f32) -> f32 {
    let own = node.style.as_deref().map(|style| &style.shape);
    if let Some(height) = own.and_then(|own| own.height) {
        return height;
    }
    match own.and_then(|own| own.padding_y) {
        Some(pad) => text + 2.0 * pad,
        None => style.shape.height.unwrap_or(0.0).max(text + 4.0),
    }
}

pub(crate) fn state(response: &Response, disabled: bool, selected: bool) -> State {
    State {
        hover: response.hovered(),
        pressed: response.is_pointer_button_down_on(),
        focus: response.has_focus(),
        disabled,
        selected,
    }
}

impl View {
    /// Puts a new drawing on the screen, and notes the last event it answers.
    /// A press or a letter in this frame was meant for the drawing a person still
    /// sees, so that one gets it, and the new one follows in a second pass.
    pub fn renew(&mut self, ui: &Ui, root: &mut Node, new: &mut Option<Update>) {
        let idle = |event: &egui::Event| {
            use egui::Event::{MouseMoved, MouseWheel, PointerGone, PointerMoved};
            matches!(
                event,
                PointerMoved(_) | PointerGone | MouseMoved(_) | MouseWheel { .. }
            )
        };
        if new.is_some() && !ui.input(|input| input.events.iter().all(idle)) {
            ui.ctx().request_discard("a new drawing");
            ui.ctx().request_repaint();
        } else if let Some(update) = new.take() {
            if let Some(node) = update.root {
                *root = node;
            }
            self.error = update.error;
            self.answered = update.answered;
        }
    }

    /// The elements inside one. Two with the same key stay two.
    pub(crate) fn inside<'a>(&self, above: &'a Place<'a>) -> Vec<Place<'a>> {
        let children = &above.node.children;
        let mut keys: HashMap<&str, usize> = HashMap::new();
        let place = |(at, node): (usize, &'a Node)| {
            let nth = node.key.as_deref().map_or(at + above.node.from, |key| {
                let same = keys.entry(key).or_default();
                *same += 1;
                *same
            });
            Place {
                id: self.id(Some(above.id), node, nth),
                at: at + above.node.from,
                of: above.node.count.max(children.len()),
                node,
                above: Some(above),
            }
        };
        children.iter().enumerate().map(place).collect()
    }

    /// Typing and dragging go on for a while, so another label ends them too.
    fn id(&self, above: Option<u64>, node: &Node, nth: usize) -> u64 {
        let held = matches!(
            node.kind,
            Kind::Field | Kind::Area | Kind::Number | Kind::Slider
        );
        let label = (held && node.key.is_none()).then_some(&node.text);
        self.ids.hash_one((above, node.kind, &node.key, nth, label))
    }

    /// Whether an element was pressed. With the button still down another one
    /// can have taken its place, and that one was not meant.
    pub(crate) fn clicked(&mut self, response: &Response, place: &Place) -> bool {
        if response.is_pointer_button_down_on() {
            self.pressed.get_or_insert_with(|| place.path());
        }
        let meant = |began: &Vec<Step>| *began == place.path();
        response.clicked() && self.pressed.as_ref().is_none_or(meant)
    }

    pub(crate) fn send(&mut self, event: Event) -> u64 {
        // A button that saves must find the text that was typed before it. A
        // timer and a list speak up on their own.
        if !matches!(event, Event::Tick { .. } | Event::Seen { .. }) {
            self.leave();
        }
        self.sent += 1;
        self.events.push(Sent {
            n: self.sent,
            event,
        });
        self.sent
    }

    /// Tells the script of the text in the field a person is done with.
    fn leave(&mut self) {
        if let Some((id, path, value)) = self.typing.take() {
            let changed = self.send(Event::Leave { path, value });
            self.drafts.entry(id).or_default().changed = changed;
        }
    }

    /// The window closes. What was typed last is not lost.
    pub fn end(&mut self) -> Vec<Sent> {
        self.leave();
        std::mem::take(&mut self.events)
    }

    /// Keeps what was just entered until the script answers this event.
    fn entered(&mut self, place: &Place, changed: u64) -> &mut Draft {
        let draft = self.drafts.entry(place.id).or_default();
        draft.changed = changed;
        draft
    }

    /// What to show: the script's value, or the newer one a person entered.
    fn draft(&mut self, ui: &Ui, place: &Place) -> &mut Draft {
        let node = place.node;
        self.alive.insert(place.id);
        let answered = self.answered;
        let draft = self.drafts.entry(place.id).or_default();
        let typing = matches!(&self.typing, Some((id, ..)) if *id == place.id);
        if draft.changed <= answered && !typing {
            // A number stays as it is typed while it is the one the script has, and
            // so does a text that is none.
            let number = node.kind == Kind::Number;
            let same = draft.typed && draft.number == node.number;
            let value = match number {
                true if same => draft.text.clone(),
                true => node.number.to_string(),
                false => node.value.clone(),
            };
            if draft.text != value {
                draft.text = value;
                // Undo must not bring back what the script took away, such as a
                // password it has read.
                if let Some(mut edit) = TextEditState::load(ui.ctx(), place.widget()) {
                    edit.clear_undoer();
                }
            }
            draft.number = node.number;
        }
        draft
    }

    /// The menus of a drawing, and the one about the app.
    pub fn menus(&self, root: &Node) -> Vec<Entry> {
        let mut menus = menu::menus(root);
        if let Some(name) = &self.about {
            let entry = Entry::new(format!("About {name}"), Does::About);
            if cfg!(target_os = "macos") {
                let mut own = Entry::new(name.as_str(), Does::Menu(vec![entry]));
                own.app = true;
                menus.insert(0, own);
            } else {
                menu::into_menu(&mut menus, "Help", vec![entry]);
            }
        }
        menus
    }

    /// Draws one frame and returns what happened in it.
    pub fn show(&mut self, ui: &mut Ui, look: &Look, root: &Node) -> Vec<Sent> {
        let window = look.style("window", None, None);
        let paint = window.paint(State::default());
        ui.painter().rect_filled(
            ui.max_rect(),
            CornerRadius::ZERO,
            look.colour(paint.background),
        );
        let visuals = ui.visuals_mut();
        visuals.selection.bg_fill = look.accent.gamma_multiply(0.35);
        visuals.selection.stroke = Stroke::new(1.0, look.colour(paint.color));
        visuals.text_cursor.stroke = Stroke::new(1.0, look.colour(paint.color));
        let pad = vec2(
            window.shape.padding_x.unwrap_or(0.0),
            window.shape.padding_y.unwrap_or(0.0),
        );
        let mut all = ui.max_rect();
        let menus = self.menus(root);
        if self.keys && ui.is_enabled() {
            self.shortcuts(ui, &menus);
        }
        if self.bar && !menus.is_empty() {
            all.min.y += self.bar(ui, look, &menus, all);
        }
        let mut inner = all.shrink2(pad);
        if let Some(text) = self.error.clone() {
            inner.min.y += complaint(ui, look, &text, inner) + 8.0;
        }
        let place = Place {
            id: self.id(None, root, 0),
            at: 0,
            of: 1,
            node: root,
            above: None,
        };
        let mut moved = false;
        self.back = look.colour(paint.background);
        let back = scrolls(self.back);
        ui.scope_builder(UiBuilder::new().max_rect(inner).ui_stack_info(back), |ui| {
            egui::ScrollArea::both().auto_shrink(false).show(ui, |ui| {
                let offered = ui.available_size();
                let room = Room {
                    max: offered.x,
                    span: Some(offered.x),
                    high: root.grows().then_some(offered.y),
                    ..Room::default()
                };
                let at = ui.cursor().min;
                let size = self.node(ui, look, &place, at, room);
                moved = size.moved;
                self.content = Some(size.asked + 2.0 * pad);
                ui.allocate_rect(Rect::from_min_size(at, size.shown), Sense::hover());
            });
        });
        // Where an element stands can follow from the size of those after it.
        self.unsettled = if moved { self.unsettled + 1 } else { 0 };
        if (1..=SETTLES).contains(&self.unsettled) {
            ui.ctx().request_discard("a size changed");
            ui.ctx().request_repaint();
        }
        if !ui.input(|input| input.pointer.any_down()) {
            self.pressed = None;
        }
        let alive = std::mem::take(&mut self.alive);
        self.drafts.retain(|id, _| {
            let kept = alive.contains(id);
            if !kept {
                // What was typed goes with its field.
                ui.data_mut(|data| data.remove::<TextEditState>(widget(*id)));
            }
            kept
        });
        self.timers.retain(|id, _| alive.contains(id));
        self.sizes.retain(|id, _| alive.contains(id));
        self.seen.retain(|id, _| alive.contains(id));
        std::mem::take(&mut self.events)
    }

    /// Text, which can be selected and copied unless it stands on a button.
    pub(crate) fn text(
        &self,
        ui: &mut Ui,
        look: &Look,
        place: &Place,
        style: &Style,
        at: Pos2,
        room: Room,
    ) -> (Response, Size) {
        let node = place.node;
        let paint = style.paint(State::default());
        let own = node.align.map(|align| match align {
            crate::tree::Align::Center => TextAlign::Center,
            crate::tree::Align::End => TextAlign::End,
            _ => TextAlign::Start,
        });
        // Text that reads from the right stands at the right, unless told else.
        let align = own
            .or(style.shape.align)
            .or_else(|| from_the_right(&node.text).then_some(TextAlign::End));
        let pad = vec2(
            style.shape.padding_x.unwrap_or(0.0),
            style.shape.padding_y.unwrap_or(0.0),
        );
        let max = (style.shape.width.unwrap_or(room.max) - 2.0 * pad.x).max(1.0) + 0.5;
        let mut job = LayoutJob::simple(node.text.clone(), style.font(), Color32::PLACEHOLDER, max);
        if node.wrap == Some(false) {
            job.wrap = egui::text::TextWrapping::truncate_at_width(max);
        }
        job.halign = match align {
            Some(TextAlign::Center) => Align::Center,
            Some(TextAlign::End) => Align::RIGHT,
            _ => Align::LEFT,
        };
        let galley = ui.fonts_mut(|fonts| fonts.layout_job(job));
        let natural = vec2(
            style.shape.width.unwrap_or(galley.size().x + 2.0 * pad.x),
            style.shape.height.unwrap_or(galley.size().y + 2.0 * pad.y),
        );
        let wide = (room.fill || align.is_some() && style.shape.width.is_none())
            .then_some(room.span)
            .flatten();
        let shown = vec2(
            wide.map_or(natural.x, |wide| wide.max(natural.x)),
            room.high.unwrap_or(natural.y),
        );
        let rect = Rect::from_min_size(at, shown);
        let mut sense = Sense::hover();
        if !room.pressed {
            sense |= Sense::click_and_drag() - Sense::FOCUSABLE;
        }
        let response = ui.interact(rect, place.widget(), sense);
        response.widget_info(|| WidgetInfo::labeled(Role::Label, ui.is_enabled(), &node.text));
        surface(&faded(ui, &paint), rect, &paint, look);
        let inner = rect.shrink2(pad);
        let left = match align {
            Some(TextAlign::Center) => inner.center().x,
            Some(TextAlign::End) => inner.right(),
            _ => inner.left(),
        };
        let pos = Pos2::new(left, inner.center().y - galley.size().y / 2.0);
        let colour = look
            .colour(paint.color)
            .gamma_multiply(paint.opacity.unwrap_or(1.0));
        if room.pressed {
            ui.painter().galley(pos, galley, colour);
        } else {
            let none = Stroke::NONE;
            LabelSelectionState::label_text_selection(ui, &response, pos, galley, colour, none);
        }
        (response, Size::new(natural, shown))
    }

    pub(crate) fn button(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        place: &Place,
        style: &Style,
        at: Pos2,
        room: Room,
    ) -> (Response, Size) {
        let (node, shape) = (place.node, &style.shape);
        let pad = shape.padding_x.unwrap_or(8.0);
        let galley = line(
            ui,
            &node.text,
            style,
            shape.width.unwrap_or(room.max) - 2.0 * pad,
        );
        let size = vec2(
            shape
                .width
                .unwrap_or(galley.size().x + 2.0 * pad)
                .max(shape.min_width.unwrap_or(0.0)),
            height(node, style, galley.size().y),
        );
        let (rect, size) = space(at, size, room);
        let response = self.control(ui, node, rect, place);
        response.widget_info(|| WidgetInfo::labeled(Role::Button, !node.disabled, &node.text));
        if self.answers && !node.disabled && node.variant.as_deref() == Some("primary") {
            self.answers = false;
            response.request_focus();
        }
        let paint = style.paint(state(&response, node.disabled, false));
        let painter = faded(ui, &paint);
        surface(&painter, rect, &paint, look);
        let left = match shape.align {
            Some(TextAlign::Start) => rect.left() + pad,
            Some(TextAlign::End) => rect.right() - pad - galley.size().x,
            _ => rect.center().x - galley.size().x / 2.0,
        };
        let at = Pos2::new(left, rect.center().y - galley.size().y / 2.0);
        painter.galley(at, galley, look.colour(paint.color));
        if self.clicked(&response, place) {
            let path = place.path();
            self.send(Event::Click { path });
        }
        (response, size)
    }

    /// Listens on the space of a control, under an id that outlives a redraw.
    pub(crate) fn control(&self, ui: &Ui, node: &Node, rect: Rect, place: &Place) -> Response {
        let sense = if node.disabled {
            Sense::hover()
        } else {
            Sense::click()
        };
        ui.interact(rect, place.widget(), sense)
    }

    pub(crate) fn check(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        place: &Place,
        style: &Style,
        at: Pos2,
        room: Room,
    ) -> (Response, Size) {
        let node = place.node;
        // A width in the sheet is that of the box, and one of its own that of all.
        let own = node.style.as_deref().map(|style| &style.shape);
        let shape = look.style("check", node.variant.as_deref(), None).shape;
        let side = vec2(shape.width.unwrap_or(16.0), shape.height.unwrap_or(16.0));
        let gap = 6.0;
        let wide = own.and_then(|own| own.width);
        let galley = line(
            ui,
            &node.text,
            style,
            wide.unwrap_or(room.max) - side.x - gap,
        );
        let size = vec2(
            wide.unwrap_or(side.x + gap + galley.size().x),
            own.and_then(|own| own.height)
                .unwrap_or(side.y.max(galley.size().y)),
        );
        let (rect, size) = space(at, size, room);
        let response = self.control(ui, node, rect, place);
        response.widget_info(|| {
            WidgetInfo::selected(Role::CheckBox, !node.disabled, node.on, &node.text)
        });
        let paint = style.paint(state(&response, node.disabled, node.on));
        let label = style.paint(state(&response, node.disabled, false));
        let painter = faded(ui, &paint);
        let square =
            Rect::from_center_size(Pos2::new(rect.left() + side.x / 2.0, rect.center().y), side);
        surface(&painter, square, &paint, look);
        if node.on {
            let at = |x: f32, y: f32| square.min + vec2(side.x * x, side.y * y);
            painter.line(
                vec![at(0.24, 0.52), at(0.42, 0.70), at(0.76, 0.32)],
                Stroke::new(side.x / 9.0, look.colour(paint.color)),
            );
        }
        let at = Pos2::new(
            square.right() + gap,
            rect.center().y - galley.size().y / 2.0,
        );
        painter.galley(at, galley, look.colour(label.color));
        if self.clicked(&response, place) {
            let path = place.path();
            self.send(Event::Toggle { path, on: !node.on });
        }
        (response, size)
    }

    pub(crate) fn field(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        place: &Place,
        style: &Style,
        at: Pos2,
        room: Room,
    ) -> (Response, Size) {
        let node = place.node;
        let shape = &style.shape;
        let tall = node.kind == Kind::Area;
        let number = node.kind == Kind::Number;
        let mut pad = vec2(shape.padding_x.unwrap_or(6.0), 0.0);
        if tall {
            pad.y = shape.padding_y.unwrap_or(4.0);
        }
        let rows = node.rows.max(1);
        let line = ui.fonts_mut(|fonts| fonts.row_height(&style.font()));
        let height = if tall {
            shape.height.unwrap_or(rows as f32 * line + 2.0 * pad.y)
        } else {
            height(node, style, line)
        };
        let width = shape.width.unwrap_or(200.0).min(room.max).max(1.0);
        let problem = number.then(|| self.refusal(ui, look, place)).flatten();
        let below = problem.as_ref().map_or(0.0, |text| text.size().y + 3.0);
        let (whole, size) = space(at, vec2(width, height + below), room);
        let mut rect = whole;
        rect.max.y -= below;
        let field = place.widget();
        let paint = style.paint(State {
            hover: ui.rect_contains_pointer(rect),
            focus: ui.memory(|memory| memory.has_focus(field)),
            disabled: node.disabled,
            ..State::default()
        });
        surface(&faded(ui, &paint), rect, &paint, look);
        if let Some(text) = &problem {
            let paint = look.style("problem", None, None).paint(State::default());
            let at = Pos2::new(rect.left(), rect.bottom() + 3.0);
            ui.painter()
                .galley(at, text.clone(), look.colour(paint.color));
        }
        let inner = rect.shrink2(pad);
        let mut child = ui.new_child(UiBuilder::new().max_rect(inner));
        child.multiply_opacity(paint.opacity.unwrap_or(1.0));
        let before = self.sent;
        let draft = self.draft(ui, place);
        let typed = if draft.text.is_empty() {
            &node.placeholder
        } else {
            &draft.text
        };
        let align = shape
            .align
            .or_else(|| from_the_right(typed).then_some(TextAlign::End));
        let stand = match (align, tall) {
            (Some(TextAlign::Center), true) => Align2::CENTER_TOP,
            (Some(TextAlign::Center), false) => Align2::CENTER_CENTER,
            (Some(TextAlign::End), true) => Align2::RIGHT_TOP,
            (Some(TextAlign::End), false) => Align2::RIGHT_CENTER,
            (_, true) => Align2::LEFT_TOP,
            (_, false) => Align2::LEFT_CENTER,
        };
        let edit = if tall {
            TextEdit::multiline(&mut draft.text).desired_rows(rows)
        } else {
            TextEdit::singleline(&mut draft.text).min_size(inner.size())
        };
        let edit = edit
            .id(field)
            .align(stand)
            .char_limit(TYPED)
            .font(style.font())
            .text_color(look.colour(paint.color))
            .hint_text(&node.placeholder)
            .interactive(!node.disabled)
            .frame(egui::Frame::NONE)
            .margin(Margin::ZERO)
            .desired_width(inner.width());
        let response = if tall {
            egui::ScrollArea::vertical()
                .id_salt(field)
                .show(&mut child, |ui| ui.add(edit))
                .inner
        } else {
            child.add(edit)
        };
        if !node.text.is_empty() || problem.is_some() {
            ui.ctx().accesskit_node_builder(field, |shown| {
                shown.set_label(node.text.as_str());
                if let Some(text) = &problem {
                    shown.set_invalid(accesskit::Invalid::True);
                    shown.set_description(text.text());
                }
            });
        }
        let value = draft.text.clone();
        if number {
            self.number(ui, place, &response, value);
            return (response, size);
        }
        if response.changed() {
            let path = place.path();
            if matches!(&self.typing, Some((id, ..)) if *id != place.id) {
                self.leave();
            }
            if node.leaves {
                self.typing = Some((place.id, path.clone(), value.clone()));
            }
            if node.live != Some(false) {
                let typing = self.typing.take();
                let changed = self.send(Event::Change { path, value });
                self.entered(place, changed);
                self.typing = typing;
            }
        }
        if response.lost_focus() {
            self.leave();
            if !tall && ui.input(|input| input.key_pressed(Key::Enter)) {
                let path = place.path();
                self.send(Event::Enter { path });
                // Ready for the next line, as a list of entries needs.
                response.request_focus();
            }
        }
        if self.sent != before {
            ui.ctx().request_repaint();
        }
        (response.on_hover_cursor(CursorIcon::Text), size)
    }

    /// What to say below a number field that holds something else.
    fn refusal(&mut self, ui: &Ui, look: &Look, place: &Place) -> Option<Arc<egui::Galley>> {
        let text = self.draft(ui, place).text.clone();
        let problem = numeric(place.node, &text).err()?;
        let style = look.style("problem", None, None);
        Some(line(ui, &problem, &style, f32::INFINITY))
    }

    /// Tells the script of a number, and of nothing else that was typed.
    fn number(&mut self, ui: &Ui, place: &Place, response: &Response, mut text: String) {
        let node = place.node;
        let mut now = numeric(node, &text).ok();
        let step = if node.step > 0.0 { node.step } else { 1.0 };
        // Asked first: the input is locked while it is read.
        let focused = response.has_focus();
        let more = ui.input(|input| {
            let pressed = |key| input.num_presses(key) as f64;
            let more = pressed(Key::ArrowUp) - pressed(Key::ArrowDown);
            if focused { more } else { 0.0 }
        });
        if more != 0.0 && !node.disabled {
            let from = now.unwrap_or(node.number);
            // Half a millionth of a step is what adding 0.1 again and again loses.
            let next = ((from + more * step) / step * 1e6).round() / 1e6 * step;
            let next = (next * 1e9).round() / 1e9;
            now = Some(next.clamp(node.min, node.max));
            text = now.map(|n| n.to_string()).unwrap_or_default();
        } else if !response.changed() {
            // It stays as it was typed, such as 7.50, until the person goes on.
            if let (true, Some(now)) = (response.lost_focus(), now) {
                self.drafts.entry(place.id).or_default().text = now.to_string();
            }
            return;
        }
        let last = self.drafts.get(&place.id).map(|draft| draft.number);
        let changed = match now {
            Some(number) if last != Some(number) => {
                let path = place.path();
                self.send(Event::Number { path, number })
            }
            _ => self.sent,
        };
        let draft = self.entered(place, changed);
        draft.text = text;
        draft.typed = true;
        if let Some(now) = now {
            draft.number = now;
        }
        ui.ctx().request_repaint();
    }

    pub(crate) fn select(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        place: &Place,
        style: &Style,
        at: Pos2,
        room: Room,
    ) -> (Response, Size) {
        let node = place.node;
        let shape = &style.shape;
        let pad = shape.padding_x.unwrap_or(8.0);
        let arrow = 10.0;
        let chosen = node.chosen.map_or("", |at| node.options[at].as_str());
        let shown = if chosen.is_empty() {
            &node.placeholder
        } else {
            chosen
        };
        let galley = line(
            ui,
            shown,
            style,
            shape.width.unwrap_or(room.max) - 3.0 * pad - arrow,
        );
        let size = vec2(
            shape
                .width
                .unwrap_or(galley.size().x + 3.0 * pad + arrow)
                .max(shape.min_width.unwrap_or(0.0)),
            height(node, style, galley.size().y),
        );
        let (rect, size) = space(at, size, room);
        let response = self.control(ui, node, rect, place);
        response.widget_info(|| {
            let mut info = WidgetInfo::labeled(Role::ComboBox, !node.disabled, &node.text);
            info.current_text_value = Some(chosen.to_owned());
            info
        });
        let paint = style.paint(state(&response, node.disabled, false));
        let painter = faded(ui, &paint);
        surface(&painter, rect, &paint, look);
        let at = Pos2::new(rect.left() + pad, rect.center().y - galley.size().y / 2.0);
        painter.galley(at, galley, look.colour(paint.color));
        let tip = Pos2::new(rect.right() - pad - arrow / 2.0, rect.center().y + 2.0);
        let wing = vec2(arrow / 2.0 - 1.0, -4.0);
        painter.line(
            vec![tip + wing, tip, tip + vec2(-wing.x, wing.y)],
            Stroke::new(1.5, look.colour(paint.color)),
        );
        let mut picked = None;
        egui::Popup::menu(&response)
            .gap(4.0)
            .width(rect.width())
            .frame(frame(look))
            .show(|ui| {
                ui.spacing_mut().item_spacing = Vec2::ZERO;
                egui::ScrollArea::vertical().show(ui, |ui| {
                    for (at, option) in node.options.iter().enumerate() {
                        let id = place.widget().with((at, option));
                        if item(ui, look, option, node.chosen == Some(at), id).clicked() {
                            picked = Some((at, option.clone()));
                        }
                    }
                });
            });
        if let Some((at, value)) = picked {
            let path = place.path();
            self.send(Event::Choose { path, value, at });
        }
        (response, size)
    }

    pub(crate) fn slider(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        place: &Place,
        style: &Style,
        at: Pos2,
        room: Room,
    ) -> (Response, Size) {
        let node = place.node;
        let knob = look.style("knob", node.variant.as_deref(), None);
        let grip = vec2(
            knob.shape.width.unwrap_or(16.0),
            knob.shape.height.unwrap_or(16.0),
        );
        let track = style.shape.height.unwrap_or(4.0);
        let width = style.shape.width.unwrap_or(180.0).min(room.max);
        let size = vec2(width.max(grip.x + 1.0), grip.y.max(track));
        let (rect, size) = space(at, size, room);
        let id = place.widget();
        let sense = if node.disabled {
            Sense::hover()
        } else {
            Sense::click_and_drag()
        };
        let response = ui.interact(rect, id, sense);
        let span = node.max - node.min;
        let step = if node.step > 0.0 {
            node.step
        } else {
            span / 100.0
        };
        let before = self.draft(ui, place).number.clamp(node.min, node.max);
        let mut now = before;
        let left = rect.left() + grip.x / 2.0;
        let run = rect.width() - grip.x;
        if let Some(at) = response.interact_pointer_pos() {
            response.request_focus();
            now = node.min + f64::from(((at.x - left) / run).clamp(0.0, 1.0)) * span;
        }
        if !node.disabled {
            // Asked first: the input is locked while it is read.
            let focused = response.has_focus();
            let more = ui.input(|input| {
                let asked = |action| input.num_accesskit_action_requests(id, action) as f64;
                let mut more =
                    asked(accesskit::Action::Increment) - asked(accesskit::Action::Decrement);
                if focused {
                    for (key, by) in [
                        (Key::ArrowRight, 1.0),
                        (Key::ArrowUp, 1.0),
                        (Key::ArrowLeft, -1.0),
                        (Key::ArrowDown, -1.0),
                    ] {
                        more += input.num_presses(key) as f64 * by;
                    }
                }
                more
            });
            now += more * step;
            // The arrows move the knob, not the focus.
            ui.memory_mut(|memory| {
                memory.set_focus_lock_filter(
                    id,
                    egui::EventFilter {
                        horizontal_arrows: true,
                        vertical_arrows: true,
                        ..Default::default()
                    },
                );
            });
        }
        if now != before {
            if node.step > 0.0 {
                now = node.min + ((now - node.min) / step).round() * step;
            }
            now = now.clamp(node.min, node.max);
        }
        if now != before {
            let path = place.path();
            let changed = self.send(Event::Slide { path, number: now });
            self.entered(place, changed).number = now;
        }
        response.widget_info(|| WidgetInfo::slider(!node.disabled, now, &node.text));
        ui.ctx().accesskit_node_builder(id, |node| {
            node.add_action(accesskit::Action::Increment);
            node.add_action(accesskit::Action::Decrement);
        });
        let paint = style.paint(state(&response, node.disabled, false));
        let painter = faded(ui, &paint);
        let middle = Pos2::new(
            left + run * ((now - node.min) / span) as f32,
            rect.center().y,
        );
        let groove = Rect::from_center_size(rect.center(), vec2(rect.width(), track));
        surface(&painter, groove, &paint, look);
        let filled = Rect::from_min_max(groove.min, Pos2::new(middle.x, groove.bottom()));
        let paint = style.paint(state(&response, node.disabled, true));
        surface(&painter, filled, &paint, look);
        let paint = knob.paint(state(&response, node.disabled, false));
        surface(&painter, Rect::from_center_size(middle, grip), &paint, look);
        (response, size)
    }

    pub(crate) fn timer(&mut self, ui: &Ui, place: &Place) {
        let node = place.node;
        self.alive.insert(place.id);
        if node.disabled {
            self.timers.remove(&place.id);
            return;
        }
        let now = ui.input(|input| input.time);
        let every = node.every as f64 / 1000.0;
        let idle = self.answered >= self.sent;
        let due = self.timers.entry(place.id).or_insert(Some(now + every));
        if self.asleep {
            *due = due.map(|_| now + every);
            return;
        }
        // A script slower than its timer gets one tick at a time, not a queue.
        let at = match *due {
            Some(at) => at,
            None if idle => *due.insert(now + every),
            None => return,
        };
        if now >= at {
            *due = None;
            let path = place.path();
            self.send(Event::Tick { path });
        } else {
            let wait = std::time::Duration::from_secs_f64(at - now);
            ui.ctx().request_repaint_after(wait);
        }
    }
}

/// What scrolls fades out in the colour behind it.
pub(crate) fn scrolls(back: Color32) -> egui::UiStackInfo {
    egui::UiStackInfo::new(egui::UiKind::Frame).with_frame(egui::Frame::new().fill(back))
}

/// The number in a text, or what to say about the text.
fn numeric(node: &Node, text: &str) -> Result<f64, String> {
    let whole = node.step > 0.0 && node.step.fract() == 0.0;
    let number = text.trim().parse::<f64>().ok().filter(|n| n.is_finite());
    let number = number.filter(|n| !whole || n.fract() == 0.0);
    let kind = if whole { "a whole number" } else { "a number" };
    match number {
        None => Err(format!("Type {kind}")),
        Some(n) if n < node.min => Err(format!("At least {}", node.min)),
        Some(n) if n > node.max => Err(format!("At most {}", node.max)),
        Some(n) => Ok(n),
    }
}

/// Says at the top of the window what went wrong. Returns how high it is.
fn complaint(ui: &mut Ui, look: &Look, text: &str, room: Rect) -> f32 {
    let style = look.style("error", None, None);
    let paint = style.paint(State::default());
    let pad = vec2(
        style.shape.padding_x.unwrap_or(8.0),
        style.shape.padding_y.unwrap_or(6.0),
    );
    let mut job = LayoutJob::simple(
        text.to_owned(),
        style.font(),
        Color32::PLACEHOLDER,
        (room.width() - 2.0 * pad.x).max(1.0),
    );
    job.wrap.max_rows = 6;
    let galley = ui.fonts_mut(|fonts| fonts.layout_job(job));
    let rect = Rect::from_min_size(room.min, vec2(room.width(), galley.size().y + 2.0 * pad.y));
    surface(ui.painter(), rect, &paint, look);
    let id = Id::unique("kscript-error");
    let sense = Sense::click_and_drag() - Sense::FOCUSABLE;
    let response = ui.interact(rect, id, sense);
    response.widget_info(|| WidgetInfo::labeled(Role::Label, true, text));
    ui.ctx().accesskit_node_builder(id, |shown| {
        shown.set_role(accesskit::Role::Alert);
        shown.set_live(accesskit::Live::Assertive);
    });
    LabelSelectionState::label_text_selection(
        ui,
        &response,
        rect.min + pad,
        galley,
        look.colour(paint.color),
        Stroke::NONE,
    );
    rect.height()
}

/// The card an open menu or list stands on.
pub(crate) fn frame(look: &Look) -> egui::Frame {
    let menu = look.style("menu", None, None);
    let paint = menu.paint(State::default());
    let edge = [menu.shape.padding_x, menu.shape.padding_y].map(|n| n.unwrap_or(4.0) as i8);
    egui::Frame::new()
        .fill(look.colour(paint.background))
        .stroke(Stroke::new(
            paint.border_width.unwrap_or(1.0),
            look.colour(paint.border),
        ))
        .corner_radius(radius(&paint))
        .inner_margin(Margin::symmetric(edge[0], edge[1]))
        .shadow(Shadow {
            offset: [0, 6],
            blur: 18,
            spread: 0,
            color: Color32::from_black_alpha(60),
        })
}

/// One line of an open list.
fn item(ui: &mut Ui, look: &Look, text: &str, chosen: bool, id: Id) -> Response {
    let style = look.style("item", None, None);
    let galley = ui
        .painter()
        .layout_no_wrap(text.to_owned(), style.font(), Color32::PLACEHOLDER);
    let pad = style.shape.padding_x.unwrap_or(8.0);
    let mark = 14.0;
    let size = vec2(
        (galley.size().x + 2.0 * pad + mark).max(ui.available_width()),
        style.shape.height.unwrap_or(galley.size().y + 8.0),
    );
    let (_, rect) = ui.allocate_space(size);
    let response = ui.interact(rect, id, Sense::click());
    response.widget_info(|| WidgetInfo::selected(Role::MenuItemRadio, true, chosen, text));
    let paint = style.paint(state(&response, false, chosen));
    surface(ui.painter(), rect, &paint, look);
    let colour = look.colour(paint.color);
    if chosen {
        let at = |x: f32, y: f32| Pos2::new(rect.left() + pad + x, rect.center().y + y);
        ui.painter().line(
            vec![at(0.0, 0.0), at(3.0, 3.0), at(8.0, -3.0)],
            Stroke::new(1.5, colour),
        );
    }
    let at = Pos2::new(
        rect.left() + pad + mark,
        rect.center().y - galley.size().y / 2.0,
    );
    ui.painter().galley(at, galley, colour);
    response
}
