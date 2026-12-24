//! Draws the tree with the look of a system and reports what a person did.
use crate::{
    style::{Look, Paint, State, Style, Weight},
    tree::{Kind, Node},
};
use eframe::egui::{
    self, Align, Align2, Color32, CornerRadius, CursorIcon, FontData, FontDefinitions, Id, Key,
    Margin, Painter, Pos2, Rect, Response, RichText, Role, Sense, Shadow, Stroke, StrokeKind,
    TextEdit, Ui, UiBuilder, Vec2, WidgetInfo, accesskit, epaint::Mesh, text_edit::TextEditState,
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
    Click { path: Vec<Step> },
    Change { path: Vec<Step>, value: String },
    Enter { path: Vec<Step> },
    Toggle { path: Vec<Step>, on: bool },
    Choose { path: Vec<Step>, value: String },
    Slide { path: Vec<Step>, number: f64 },
    Tick { path: Vec<Step> },
    Closed,
}

/// Events are numbered, and a drawing names the last one it answers.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Sent {
    pub n: u64,
    #[serde(flatten)]
    pub event: Event,
}

/// Where an element is, and who it is. A key keeps it the same element when it
/// moves among its neighbours.
struct Place<'a> {
    id: u64,
    at: usize,
    of: usize,
    node: &'a Node,
    above: Option<&'a Place<'a>>,
}

impl Place<'_> {
    fn path(&self) -> Vec<Step> {
        let mut path = self.above.map_or_else(Vec::new, Place::path);
        let node = self.node;
        path.push(Step {
            at: self.at,
            of: self.of,
            kind: node.kind,
            key: node.key.clone(),
            text: node.key.is_none().then(|| node.text.clone()),
        });
        path
    }

    fn widget(&self) -> Id {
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
    changed: u64,
}

#[derive(Default)]
pub struct View {
    /// Its own in each program, so that no two keys can be made to clash.
    ids: RandomState,
    drafts: HashMap<u64, Draft>,
    /// When each timer is due. None waits for the script to answer the last tick.
    timers: HashMap<u64, Option<f64>>,
    alive: HashSet<u64>,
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
    let faces: [&str; 3] = if cfg!(target_os = "macos") {
        ["/System/Library/Fonts/SFNS.ttf"; 3]
    } else if cfg!(windows) {
        [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\seguisb.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
        ]
    } else {
        ["/usr/share/fonts/Adwaita/AdwaitaSans-Regular.ttf"; 3]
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

fn radius(paint: &Paint) -> CornerRadius {
    CornerRadius::same(paint.radius.unwrap_or(0.0).clamp(0.0, 255.0) as u8)
}

/// A scope would take space of its own, and with it a second gap.
fn faded(ui: &Ui, paint: &Paint) -> Painter {
    let mut painter = ui.painter().clone();
    painter.multiply_opacity(paint.opacity.unwrap_or(1.0));
    painter
}

/// The box of a control: shadow, ring, fill, border.
fn surface(painter: &Painter, rect: Rect, paint: &Paint, look: &Look) {
    let corners = radius(paint);
    if let Some(shadow) = paint.shadow {
        painter.add(
            Shadow {
                offset: [0, paint.shadow_y.unwrap_or(1.0).round() as i8],
                blur: paint.shadow_blur.unwrap_or(2.0).round() as u8,
                spread: 0,
                color: shadow.resolve(look.accent),
            }
            .as_shape(rect, corners),
        );
    }
    let width = paint.ring_width.unwrap_or(0.0);
    if paint.ring.is_some() && width > 0.0 {
        painter.rect_stroke(
            rect,
            corners,
            Stroke::new(width, look.colour(paint.ring)),
            StrokeKind::Outside,
        );
    }
    let top = look.colour(paint.background);
    painter.rect_filled(rect, corners, top);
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
        painter.add(mesh);
        painter.rect_filled(
            Rect::from_min_max(Pos2::new(rect.left(), inner.bottom()), rect.max),
            CornerRadius {
                nw: 0,
                ne: 0,
                ..corners
            },
            end,
        );
    }
    let border = paint.border_width.unwrap_or(0.0);
    if paint.border.is_some() && border > 0.0 {
        painter.rect_stroke(
            rect,
            corners,
            Stroke::new(border, look.colour(paint.border)),
            StrokeKind::Inside,
        );
    }
}

fn state(response: &Response, disabled: bool, selected: bool) -> State {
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
    pub fn renew(&mut self, ui: &Ui, root: &mut Node, new: &mut Option<(Node, u64)>) {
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
        } else if let Some((node, answered)) = new.take() {
            *root = node;
            self.answered = answered;
        }
    }

    /// The elements inside one. Two with the same key stay two.
    fn inside<'a>(&self, above: &'a Place<'a>) -> Vec<Place<'a>> {
        let children = &above.node.children;
        let mut keys: HashMap<&str, usize> = HashMap::new();
        let place = |(at, node): (usize, &'a Node)| {
            let nth = node.key.as_deref().map_or(at, |key| {
                let same = keys.entry(key).or_default();
                *same += 1;
                *same
            });
            Place {
                id: self.id(Some(above.id), node, nth),
                at,
                of: children.len(),
                node,
                above: Some(above),
            }
        };
        children.iter().enumerate().map(place).collect()
    }

    /// Typing and dragging go on for a while, so another label ends them too.
    fn id(&self, above: Option<u64>, node: &Node, nth: usize) -> u64 {
        let held = matches!(node.kind, Kind::Field | Kind::Area | Kind::Slider);
        let label = (held && node.key.is_none()).then_some(&node.text);
        self.ids.hash_one((above, node.kind, &node.key, nth, label))
    }

    /// Whether an element was pressed. With the button still down another one
    /// can have taken its place, and that one was not meant.
    fn clicked(&mut self, response: &Response, place: &Place) -> bool {
        if response.is_pointer_button_down_on() {
            self.pressed.get_or_insert_with(|| place.path());
        }
        let meant = |began: &Vec<Step>| *began == place.path();
        response.clicked() && self.pressed.as_ref().is_none_or(meant)
    }

    fn send(&mut self, event: Event) -> u64 {
        self.sent += 1;
        self.events.push(Sent {
            n: self.sent,
            event,
        });
        self.sent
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
        if draft.changed <= answered {
            if draft.text != node.value {
                draft.text.clone_from(&node.value);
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
        let inner = ui.max_rect().shrink2(pad);
        let place = Place {
            id: self.id(None, root, 0),
            at: 0,
            of: 1,
            node: root,
            above: None,
        };
        ui.scope_builder(UiBuilder::new().max_rect(inner), |ui| {
            egui::ScrollArea::both()
                .auto_shrink(false)
                .show(ui, |ui| self.node(ui, look, &place));
        });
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
        std::mem::take(&mut self.events)
    }

    fn node(&mut self, ui: &mut Ui, look: &Look, place: &Place) {
        let node = place.node;
        let own = node.style.as_deref();
        let variant = node.variant.as_deref();
        let response = match node.kind {
            Kind::Column | Kind::Row | Kind::Box | Kind::Grid => self.group(ui, look, place),
            Kind::Spacer => {
                ui.add_space(node.gap.unwrap_or(8.0));
                None
            }
            Kind::Text => {
                let style = look.style("text", variant, own);
                let paint = style.paint(State::default());
                Some(
                    ui.label(
                        RichText::new(&node.text)
                            .font(style.font())
                            .color(look.colour(paint.color)),
                    ),
                )
            }
            Kind::Button => {
                let style = look.style("button", variant, own);
                Some(self.button(ui, look, node, &style, place))
            }
            Kind::Field => {
                let style = look.style("field", variant, own);
                Some(self.field(ui, look, node, &style, place))
            }
            Kind::Area => {
                let style = look.style("area", variant, own);
                Some(self.field(ui, look, node, &style, place))
            }
            Kind::Check => {
                let style = look.style("check", variant, own);
                Some(self.check(ui, look, node, &style, place))
            }
            Kind::Select => {
                let style = look.style("select", variant, own);
                Some(self.select(ui, look, node, &style, place))
            }
            Kind::Slider => {
                let style = look.style("slider", variant, own);
                Some(self.slider(ui, look, node, &style, place))
            }
            Kind::Timer => {
                self.timer(ui, place);
                None
            }
        };
        if let (Some(response), Some(tip)) = (response, &node.tooltip) {
            response.on_hover_text(tip);
        }
    }

    fn group(&mut self, ui: &mut Ui, look: &Look, place: &Place) -> Option<Response> {
        let node = place.node;
        let control = if node.kind == Kind::Box {
            "box"
        } else {
            "group"
        };
        let style = look.style(control, node.variant.as_deref(), node.style.as_deref());
        let paint = style.paint(State::default());
        let pad = [style.shape.padding_x, style.shape.padding_y]
            .map(|n| n.unwrap_or(0.0).clamp(0.0, 127.0) as i8);
        let border = paint.border_width.unwrap_or(0.0);
        let frame = egui::Frame::new()
            .fill(look.colour(paint.background))
            .stroke(Stroke::new(border, look.colour(paint.border)))
            .corner_radius(radius(&paint))
            .inner_margin(Margin::symmetric(pad[0], pad[1]))
            .outer_margin(Margin::same(
                style.shape.margin.unwrap_or(0.0).clamp(0.0, 127.0) as i8,
            ));
        let layout = if node.kind == Kind::Row {
            egui::Layout::left_to_right(Align::Center)
        } else {
            egui::Layout::top_down(Align::Min)
        };
        let shown = frame.show(ui, |ui| {
            if let Some(width) = style.shape.width {
                ui.set_width(width);
            }
            if let Some(height) = style.shape.height {
                ui.set_min_height(height);
            }
            let gap = node.gap.unwrap_or(8.0);
            ui.spacing_mut().item_spacing = vec2(gap, gap);
            let children = self.inside(place);
            if node.kind == Kind::Grid {
                let gaps = gap * (node.columns - 1) as f32;
                let width = ((ui.available_width() - gaps) / node.columns as f32).max(1.0);
                egui::Grid::new(("kscript-grid", place.id))
                    .spacing(vec2(gap, gap))
                    .min_col_width(width)
                    .max_col_width(width)
                    .show(ui, |ui| {
                        for (at, child) in children.iter().enumerate() {
                            self.node(ui, look, child);
                            if (at + 1) % node.columns == 0 {
                                ui.end_row();
                            }
                        }
                    });
                return;
            }
            let fill = |ui: &mut Ui| {
                for child in &children {
                    self.node(ui, look, child);
                }
            };
            if node.kind == Kind::Row {
                // A row is as tall as its tallest child, not as its window.
                let height = ui.spacing().interact_size.y;
                ui.allocate_ui_with_layout(vec2(ui.available_width(), height), layout, fill);
            } else {
                ui.with_layout(layout, fill);
            }
        });
        Some(shown.response)
    }

    fn button(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        node: &Node,
        style: &Style,
        place: &Place,
    ) -> Response {
        let shape = &style.shape;
        let galley =
            ui.painter()
                .layout_no_wrap(node.text.clone(), style.font(), Color32::PLACEHOLDER);
        let size = vec2(
            shape
                .width
                .unwrap_or(galley.size().x + 2.0 * shape.padding_x.unwrap_or(8.0))
                .max(shape.min_width.unwrap_or(0.0)),
            shape.height.unwrap_or(galley.size().y + 8.0),
        );
        let (rect, response) = self.control(ui, node, size, place);
        response.widget_info(|| WidgetInfo::labeled(Role::Button, !node.disabled, &node.text));
        let paint = style.paint(state(&response, node.disabled, false));
        let painter = faded(ui, &paint);
        surface(&painter, rect, &paint, look);
        let at = rect.center() - galley.size() / 2.0;
        painter.galley(at, galley, look.colour(paint.color));
        if self.clicked(&response, place) {
            let path = place.path();
            self.send(Event::Click { path });
        }
        response
    }

    /// Takes the space of a control, under an id that outlives a redraw.
    fn control(&self, ui: &mut Ui, node: &Node, size: Vec2, place: &Place) -> (Rect, Response) {
        let (_, rect) = ui.allocate_space(size);
        let sense = if node.disabled {
            Sense::hover()
        } else {
            Sense::click()
        };
        (rect, ui.interact(rect, place.widget(), sense))
    }

    fn check(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        node: &Node,
        style: &Style,
        place: &Place,
    ) -> Response {
        let shape = &style.shape;
        let side = vec2(shape.width.unwrap_or(16.0), shape.height.unwrap_or(16.0));
        let galley =
            ui.painter()
                .layout_no_wrap(node.text.clone(), style.font(), Color32::PLACEHOLDER);
        let gap = 6.0;
        let size = vec2(side.x + gap + galley.size().x, side.y.max(galley.size().y));
        let (rect, response) = self.control(ui, node, size, place);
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
        response
    }

    fn field(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        node: &Node,
        style: &Style,
        place: &Place,
    ) -> Response {
        let shape = &style.shape;
        let tall = node.kind == Kind::Area;
        let pad = vec2(
            shape.padding_x.unwrap_or(6.0),
            if tall {
                shape.padding_y.unwrap_or(4.0)
            } else {
                0.0
            },
        );
        let rows = node.rows.max(4);
        let line = ui.fonts_mut(|fonts| fonts.row_height(&style.font()));
        let height = if tall {
            rows as f32 * line + 2.0 * pad.y
        } else {
            24.0
        };
        let width = shape.width.unwrap_or(200.0);
        let size = vec2(
            width.min(ui.available_width().max(1.0)),
            shape.height.unwrap_or(height),
        );
        let (_, rect) = ui.allocate_space(size);
        let field = place.widget();
        let paint = style.paint(State {
            hover: ui.rect_contains_pointer(rect),
            focus: ui.memory(|memory| memory.has_focus(field)),
            disabled: node.disabled,
            ..State::default()
        });
        surface(&faded(ui, &paint), rect, &paint, look);
        let inner = rect.shrink2(pad);
        let mut child = ui.new_child(UiBuilder::new().max_rect(inner));
        child.multiply_opacity(paint.opacity.unwrap_or(1.0));
        let draft = self.draft(ui, place);
        let edit = if tall {
            TextEdit::multiline(&mut draft.text).desired_rows(rows)
        } else {
            TextEdit::singleline(&mut draft.text)
                .align(Align2::LEFT_CENTER)
                .min_size(inner.size())
        };
        let edit = edit
            .id(field)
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
        if !node.text.is_empty() {
            ui.ctx()
                .accesskit_node_builder(field, |shown| shown.set_label(node.text.as_str()));
        }
        if response.changed() {
            let value = draft.text.clone();
            let path = place.path();
            let changed = self.send(Event::Change { path, value });
            self.entered(place, changed);
        }
        if !tall && response.lost_focus() && ui.input(|input| input.key_pressed(Key::Enter)) {
            let path = place.path();
            self.send(Event::Enter { path });
            // Ready for the next line, as a list of entries needs.
            response.request_focus();
        }
        response.on_hover_cursor(CursorIcon::Text)
    }

    fn select(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        node: &Node,
        style: &Style,
        place: &Place,
    ) -> Response {
        let shape = &style.shape;
        let chosen = node.chosen.map_or("", |at| node.options[at].as_str());
        let shown = if chosen.is_empty() {
            &node.placeholder
        } else {
            chosen
        };
        let galley =
            ui.painter()
                .layout_no_wrap(shown.to_owned(), style.font(), Color32::PLACEHOLDER);
        let pad = shape.padding_x.unwrap_or(8.0);
        let arrow = 10.0;
        let size = vec2(
            shape
                .width
                .unwrap_or(galley.size().x + 3.0 * pad + arrow)
                .max(shape.min_width.unwrap_or(0.0)),
            shape.height.unwrap_or(galley.size().y + 8.0),
        );
        let (rect, response) = self.control(ui, node, size, place);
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
        let menu = look.style("menu", None, None);
        let paint = menu.paint(State::default());
        let edge = [menu.shape.padding_x, menu.shape.padding_y].map(|n| n.unwrap_or(4.0) as i8);
        let frame = egui::Frame::new()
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
            });
        let mut picked = None;
        egui::Popup::menu(&response)
            .gap(4.0)
            .width(rect.width())
            .frame(frame)
            .show(|ui| {
                ui.spacing_mut().item_spacing = Vec2::ZERO;
                egui::ScrollArea::vertical().show(ui, |ui| {
                    for (at, option) in node.options.iter().enumerate() {
                        let id = place.widget().with((at, option));
                        if item(ui, look, option, node.chosen == Some(at), id).clicked() {
                            picked = Some(option.clone());
                        }
                    }
                });
            });
        if let Some(value) = picked {
            let path = place.path();
            self.send(Event::Choose { path, value });
        }
        response
    }

    fn slider(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        node: &Node,
        style: &Style,
        place: &Place,
    ) -> Response {
        let knob = look.style("knob", node.variant.as_deref(), None);
        let grip = vec2(
            knob.shape.width.unwrap_or(16.0),
            knob.shape.height.unwrap_or(16.0),
        );
        let track = style.shape.height.unwrap_or(4.0);
        let width = style.shape.width.unwrap_or(180.0).max(grip.x + 1.0);
        let (_, rect) = ui.allocate_space(vec2(width, grip.y.max(track)));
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
        response
    }

    fn timer(&mut self, ui: &Ui, place: &Place) {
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
