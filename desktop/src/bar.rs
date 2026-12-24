//! The menu bar drawn inside the window, where the system has none to give.
use crate::{
    menu::{self, Does, Entry},
    style::{Look, State},
    view::{Event, View, frame, state, surface},
};
use eframe::egui::{
    self, Color32, Id, Key, Popup, PopupCloseBehavior, Pos2, Rect, Response, Role, Sense, Stroke,
    Ui, UiBuilder, Vec2, WidgetInfo,
    containers::menu::{MenuConfig, SubMenu},
    vec2,
};

/// Between the text of an item and its keys.
const APART: f32 = 28.0;
const OUTSIDE: PopupCloseBehavior = PopupCloseBehavior::CloseOnClickOutside;

impl View {
    /// Tells the script of an item that was chosen in a menu bar of the system.
    pub fn choose(&mut self, does: &Does) {
        match does {
            Does::Click(path) => {
                let path = path.clone();
                self.send(Event::Click { path });
            }
            Does::About => self.asked = true,
            _ => {}
        }
    }

    /// Chooses the item whose keys were pressed.
    pub(crate) fn shortcuts(&mut self, ui: &Ui, menus: &[Entry]) {
        let hit = |keys: menu::Keys| {
            ui.input_mut(|input| {
                let ours = |event: &egui::Event| {
                    matches!(event, egui::Event::Key { key, pressed: true, repeat: false, modifiers, .. }
                        if *key == keys.key() && modifiers.matches_exact(keys.modifiers()))
                };
                let before = input.events.len();
                input.events.retain(|event| !ours(event));
                input.events.len() < before
            })
        };
        if let Some(entry) = menu::pressed(menus, &hit) {
            self.choose(&entry.does);
        }
    }

    /// Draws the bar at the top of the window and returns how high it is.
    pub(crate) fn bar(&mut self, ui: &mut Ui, look: &Look, menus: &[Entry], room: Rect) -> f32 {
        let style = look.style("menubar", None, None);
        let size = vec2(room.width(), style.shape.height.unwrap_or(30.0));
        let rect = Rect::from_min_size(room.min, size);
        surface(ui.painter(), rect, &style.paint(State::default()), look);
        let mut ui = ui.new_child(UiBuilder::new().max_rect(rect));
        ui.shrink_clip_rect(rect);
        let mut left = rect.left() + style.shape.padding_x.unwrap_or(0.0);
        let mut titles = vec![];
        for (at, entry) in menus.iter().enumerate() {
            let response = title(
                &mut ui,
                look,
                entry,
                at,
                Pos2::new(left, rect.top()),
                size.y,
            );
            left = response.rect.right();
            titles.push(response);
        }
        if ui.is_enabled()
            && ui.input_mut(|input| input.consume_key(egui::Modifiers::NONE, Key::F10))
            && let Some(first) = titles.first()
        {
            first.request_focus();
        }
        let context = ui.ctx().clone();
        let open =
            |title: &Response| Popup::is_id_open(&context, Popup::default_response_id(title));
        // Once one is open, the others open as the pointer goes over them.
        if titles.iter().any(open)
            && let Some(next) = titles.iter().find(|title| title.hovered() && !open(title))
        {
            Popup::open_id(&context, Popup::default_response_id(next));
        }
        let mut chosen = None;
        for (entry, title) in menus.iter().zip(&titles) {
            let menu = Popup::menu(title).gap(2.0).frame(frame(look));
            // A press on an item that is switched off leaves it open.
            menu.close_behavior(OUTSIDE).show(|ui| {
                items(ui, look, entry.inner(), title.id, &mut chosen);
            });
        }
        if let Some(does) = chosen {
            Popup::close_all(&context);
            self.choose(&does);
        }
        size.y
    }
}

fn title(ui: &mut Ui, look: &Look, entry: &Entry, at: usize, from: Pos2, height: f32) -> Response {
    let style = look.style("menutitle", None, None);
    let pad = style.shape.padding_x.unwrap_or(8.0);
    let text = ui
        .painter()
        .layout_no_wrap(entry.text.clone(), style.font(), Color32::PLACEHOLDER);
    let size = vec2(text.size().x + 2.0 * pad, height);
    let rect = Rect::from_min_size(from, size);
    let sense = if entry.disabled {
        Sense::hover()
    } else {
        Sense::click()
    };
    let response = ui.interact(rect, Id::unique(("kscript-menu", at)), sense);
    let info = || WidgetInfo::labeled(Role::MenuItem, !entry.disabled, &entry.text);
    response.widget_info(info);
    let open = Popup::is_id_open(ui.ctx(), Popup::default_response_id(&response));
    let paint = style.paint(state(&response, entry.disabled, open));
    let mut painter = ui.painter().clone();
    painter.multiply_opacity(paint.opacity.unwrap_or(1.0));
    surface(&painter, rect.shrink2(vec2(0.0, 3.0)), &paint, look);
    let at = Pos2::new(rect.left() + pad, rect.center().y - text.size().y / 2.0);
    painter.galley(at, text, look.colour(paint.color));
    response
}

/// The items of an open menu, below each other.
fn items(ui: &mut Ui, look: &Look, entries: &[Entry], above: Id, chosen: &mut Option<Does>) {
    ui.spacing_mut().item_spacing = Vec2::ZERO;
    let style = look.style("item", None, None);
    let pad = style.shape.padding_x.unwrap_or(8.0);
    let write = |ui: &Ui, text: String| {
        ui.painter()
            .layout_no_wrap(text, style.font(), Color32::PLACEHOLDER)
    };
    let lines: Vec<_> = entries
        .iter()
        .map(|entry| {
            let keys = entry.keys.map(|keys| keys.label()).unwrap_or_default();
            (entry, write(ui, entry.text.clone()), write(ui, keys))
        })
        .collect();
    let wide = |(_, text, keys): &(
        &Entry,
        std::sync::Arc<egui::Galley>,
        std::sync::Arc<egui::Galley>,
    )| { text.size().x + APART + keys.size().x + 2.0 * pad };
    let width = lines.iter().map(wide).fold(120.0, f32::max);
    for (at, (entry, text, keys)) in lines.into_iter().enumerate() {
        let line = matches!(entry.does, Does::Line);
        let high = if line {
            9.0
        } else {
            style.shape.height.unwrap_or(text.size().y + 8.0)
        };
        let (_, rect) = ui.allocate_space(vec2(width, high));
        if line {
            let paint = look.style("menu", None, None).paint(State::default());
            let stroke = Stroke::new(1.0, look.colour(paint.border));
            ui.painter().hline(rect.x_range(), rect.center().y, stroke);
            continue;
        }
        let sense = if entry.disabled {
            Sense::hover()
        } else {
            Sense::click()
        };
        let response = ui.interact(rect, above.with(at), sense);
        let info = || WidgetInfo::labeled(Role::MenuItem, !entry.disabled, &entry.text);
        response.widget_info(info);
        let paint = style.paint(state(&response, entry.disabled, false));
        let mut painter = ui.painter().clone();
        painter.multiply_opacity(paint.opacity.unwrap_or(1.0));
        surface(&painter, rect, &paint, look);
        let colour = look.colour(paint.color);
        let middle = |height: f32| rect.center().y - height / 2.0;
        let (own, right) = (text.size(), keys.size());
        painter.galley(Pos2::new(rect.left() + pad, middle(own.y)), text, colour);
        let faint = colour.gamma_multiply(0.6);
        painter.galley(
            Pos2::new(rect.right() - pad - right.x, middle(right.y)),
            keys,
            faint,
        );
        if let Does::Menu(inner) = &entry.does {
            let tip = Pos2::new(rect.right() - pad, rect.center().y);
            let wing = [vec2(-4.0, -4.0), vec2(-4.0, 4.0)];
            let arrow = vec![tip + wing[0], tip, tip + wing[1]];
            painter.line(arrow, Stroke::new(1.5, colour));
            if !entry.disabled {
                ui.scope(|ui| {
                    ui.style_mut().visuals.window_fill = look.colour(
                        look.style("menu", None, None)
                            .paint(State::default())
                            .background,
                    );
                    let config = MenuConfig::new().close_behavior(OUTSIDE);
                    SubMenu::new().config(config).show(ui, &response, |ui| {
                        items(ui, look, inner, response.id, chosen);
                    });
                });
            }
        } else if response.clicked() {
            *chosen = Some(entry.does.clone());
        }
    }
}
