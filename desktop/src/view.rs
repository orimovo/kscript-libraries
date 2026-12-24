//! Draws the tree with the look of a system and reports what a person did.
use crate::{
    style::{Look, Paint, State, Style, Weight},
    tree::{Kind, Node},
};
use eframe::egui::{
    self, Align, Align2, Color32, CornerRadius, CursorIcon, FontData, FontDefinitions, Id, Margin,
    Painter, Pos2, Rect, Response, RichText, Role, Sense, Shadow, Stroke, StrokeKind, TextEdit, Ui,
    UiBuilder, Vec2, WidgetInfo, epaint::Mesh, vec2,
};
use serde::Serialize;
use std::{collections::HashMap, sync::Arc};

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
pub enum Event {
    Click { id: String },
    Change { id: String, value: String },
    Toggle { id: String, on: bool },
    Closed,
}

/// The text a person is typing, and the last text the script set.
#[derive(Default)]
struct Draft {
    text: String,
    given: String,
}

#[derive(Default)]
pub struct View {
    drafts: HashMap<String, Draft>,
    events: Vec<Event>,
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
    /// Draws one frame and returns what happened in it.
    pub fn show(&mut self, ui: &mut Ui, look: &Look, root: &Node) -> Vec<Event> {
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
        ui.scope_builder(UiBuilder::new().max_rect(inner), |ui| {
            self.node(ui, look, root, "0");
        });
        std::mem::take(&mut self.events)
    }

    fn node(&mut self, ui: &mut Ui, look: &Look, node: &Node, id: &str) {
        let own = node.style.as_ref();
        let variant = node.variant.as_deref();
        let response = match node.kind {
            Kind::Column | Kind::Row | Kind::Box => self.group(ui, look, node, id),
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
                Some(self.button(ui, look, node, &style, id))
            }
            Kind::Field => {
                let style = look.style("field", variant, own);
                Some(self.field(ui, look, node, &style, id))
            }
            Kind::Check => {
                let style = look.style("check", variant, own);
                Some(self.check(ui, look, node, &style, id))
            }
        };
        if let (Some(response), Some(tip)) = (response, &node.tooltip) {
            response.on_hover_text(tip);
        }
    }

    fn group(&mut self, ui: &mut Ui, look: &Look, node: &Node, id: &str) -> Option<Response> {
        let control = if node.kind == Kind::Box {
            "box"
        } else {
            "group"
        };
        let style = look.style(control, node.variant.as_deref(), node.style.as_ref());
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
            let fill = |ui: &mut Ui| {
                for (at, child) in node.children.iter().enumerate() {
                    let id = match &child.key {
                        Some(key) => format!("{id}.{at}:{key}"),
                        None => format!("{id}.{at}"),
                    };
                    self.node(ui, look, child, &id);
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
        id: &str,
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
        let (rect, response) = self.control(ui, node, size, id);
        response.widget_info(|| WidgetInfo::labeled(Role::Button, !node.disabled, &node.text));
        let paint = style.paint(state(&response, node.disabled, false));
        let painter = faded(ui, &paint);
        surface(&painter, rect, &paint, look);
        let at = rect.center() - galley.size() / 2.0;
        painter.galley(at, galley, look.colour(paint.color));
        if response.clicked() {
            self.events.push(Event::Click { id: id.into() });
        }
        response
    }

    /// Takes the space of a control, under an id that outlives a redraw.
    fn control(&self, ui: &mut Ui, node: &Node, size: Vec2, id: &str) -> (Rect, Response) {
        let (_, rect) = ui.allocate_space(size);
        let sense = if node.disabled {
            Sense::hover()
        } else {
            Sense::click()
        };
        (rect, ui.interact(rect, Id::unique(("kscript", id)), sense))
    }

    fn check(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        node: &Node,
        style: &Style,
        id: &str,
    ) -> Response {
        let shape = &style.shape;
        let side = vec2(shape.width.unwrap_or(16.0), shape.height.unwrap_or(16.0));
        let galley =
            ui.painter()
                .layout_no_wrap(node.text.clone(), style.font(), Color32::PLACEHOLDER);
        let gap = 6.0;
        let size = vec2(side.x + gap + galley.size().x, side.y.max(galley.size().y));
        let (rect, response) = self.control(ui, node, size, id);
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
        if response.clicked() {
            self.events.push(Event::Toggle {
                id: id.into(),
                on: !node.on,
            });
        }
        response
    }

    fn field(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        node: &Node,
        style: &Style,
        id: &str,
    ) -> Response {
        let draft = self.drafts.entry(id.into()).or_insert_with(|| Draft {
            text: node.value.clone(),
            given: node.value.clone(),
        });
        // The script set another text. An answer that is behind the keyboard
        // repeats what was given before and changes nothing.
        if draft.given != node.value {
            draft.given.clone_from(&node.value);
            draft.text.clone_from(&node.value);
        }
        let shape = &style.shape;
        let size = vec2(
            shape
                .width
                .unwrap_or(200.0)
                .min(ui.available_width().max(1.0)),
            shape.height.unwrap_or(24.0),
        );
        let (_, rect) = ui.allocate_space(size);
        let field = Id::unique(("kscript", id));
        let hovered = ui.rect_contains_pointer(rect);
        let paint = style.paint(State {
            hover: hovered,
            focus: ui.memory(|memory| memory.has_focus(field)),
            disabled: node.disabled,
            ..State::default()
        });
        surface(&faded(ui, &paint), rect, &paint, look);
        let inner = rect.shrink2(vec2(shape.padding_x.unwrap_or(6.0), 0.0));
        let mut child = ui.new_child(UiBuilder::new().max_rect(inner));
        child.multiply_opacity(paint.opacity.unwrap_or(1.0));
        let edit = TextEdit::singleline(&mut draft.text)
            .id(field)
            .font(style.font())
            .text_color(look.colour(paint.color))
            .hint_text(&node.placeholder)
            .interactive(!node.disabled)
            .frame(egui::Frame::NONE)
            .margin(Margin::ZERO)
            .align(Align2::LEFT_CENTER)
            .min_size(inner.size())
            .desired_width(inner.width());
        let response = child.add(edit);
        if response.changed() {
            draft.given.clone_from(&draft.text);
            self.events.push(Event::Change {
                id: id.into(),
                value: draft.text.clone(),
            });
        }
        response.on_hover_cursor(CursorIcon::Text)
    }
}
