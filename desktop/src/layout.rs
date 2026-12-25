//! Where elements stand. Each one is drawn at a place it is given and says how
//! large it is. What has to be known before that, such as the height of a row
//! whose elements stand in its middle, is taken from the drawing before.
//! `View::show` draws once more when a size has changed since.
use crate::{
    style::{Look, State},
    tree::{Align, Kind, Node},
    view::{Event, Place, View, faded, scrolls, shapes, state},
};
use eframe::egui::{
    self, Pos2, Rect, Response, Role, Sense, Shape, Ui, UiBuilder, Vec2, WidgetInfo, vec2,
};

/// The least height of something that scrolls, when its window has no more.
const PEEK: f32 = 60.0;

/// The room an element is given.
#[derive(Clone, Copy, Default)]
pub struct Room {
    /// It can be as wide as this.
    pub max: f32,
    /// The width to stand in, where that is known: text can be in the middle.
    pub span: Option<f32>,
    /// It takes that width, also when it needs less.
    pub fill: bool,
    /// It takes this height.
    pub high: Option<f32>,
    /// A button is around it, and gets the presses.
    pub pressed: bool,
}

#[derive(Clone, Copy, Default)]
pub struct Size {
    /// What the element needs.
    pub asked: Vec2,
    /// What it took of its room.
    pub shown: Vec2,
    /// It, or something inside, has another size than the last time.
    pub moved: bool,
}

impl Size {
    pub fn new(asked: Vec2, shown: Vec2) -> Self {
        let moved = false;
        Self {
            asked,
            shown,
            moved,
        }
    }
}

/// Draws nothing, and takes no gap.
fn silent(node: &Node) -> bool {
    matches!(node.kind, Kind::Timer | Kind::Title | Kind::Menu)
}

/// Whether it has a width of its own, which text beside it has to leave free.
fn rigid(node: &Node) -> bool {
    use Kind::{Button, Check, Field, Number, Select, Slider};
    matches!(node.kind, Button | Check | Field | Number | Select | Slider)
        || node
            .style
            .as_ref()
            .is_some_and(|style| style.shape.width.is_some())
}

/// What is left of a side for something smaller, by where that stands.
fn offset(align: Align, side: f32, own: f32) -> f32 {
    match align {
        Align::Start | Align::Stretch => 0.0,
        Align::Center => ((side - own) / 2.0).max(0.0),
        Align::End => (side - own).max(0.0),
    }
}

/// The text inside, for a button that has none of its own.
fn words(node: &Node, all: &mut Vec<String>) {
    if node.kind == Kind::Text {
        all.push(node.text.clone());
    }
    node.children.iter().for_each(|child| words(child, all));
}

impl View {
    fn last(&self, place: &Place) -> Size {
        self.sizes.get(&place.id).copied().unwrap_or_default()
    }

    /// Draws an element with its margin, and keeps its size.
    pub(crate) fn node(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        place: &Place,
        at: Pos2,
        room: Room,
    ) -> Size {
        let node = place.node;
        self.alive.insert(place.id);
        let control = match node.kind {
            Kind::Spacer => {
                let side = Vec2::splat(node.gap.unwrap_or(8.0));
                return Size::new(side, side);
            }
            Kind::Timer => {
                self.timer(ui, place);
                return Size::default();
            }
            Kind::Title | Kind::Menu | Kind::Item | Kind::Line => return Size::default(),
            Kind::Column | Kind::Row | Kind::Grid | Kind::List => "group",
            Kind::Box => "box",
            Kind::Text => "text",
            Kind::Button => "button",
            Kind::Field | Kind::Number => "field",
            Kind::Area => "area",
            Kind::Check => "check",
            Kind::Select => "select",
            Kind::Slider => "slider",
        };
        let style = look.style(control, node.variant.as_deref(), node.style.as_deref());
        let margin = Vec2::splat(style.shape.margin.unwrap_or(0.0));
        let inner = Room {
            max: (room.max - 2.0 * margin.x).max(1.0),
            span: room.span.map(|side| (side - 2.0 * margin.x).max(1.0)),
            high: room.high.map(|side| (side - 2.0 * margin.y).max(1.0)),
            ..room
        };
        let spot = at + margin;
        let (response, mut size) = match node.kind {
            Kind::Text => self.text(ui, look, place, &style, spot, inner),
            Kind::Button => self.button(ui, look, place, &style, spot, inner),
            Kind::Field | Kind::Area | Kind::Number => {
                self.field(ui, look, place, &style, spot, inner)
            }
            Kind::Check => self.check(ui, look, place, &style, spot, inner),
            Kind::Select => self.select(ui, look, place, &style, spot, inner),
            Kind::Slider => self.slider(ui, look, place, &style, spot, inner),
            _ => self.group(ui, look, place, &style, spot, inner),
        };
        if let Some(tip) = &node.tooltip {
            ui.ctx()
                .accesskit_node_builder(response.id, |shown| shown.set_description(tip.as_str()));
            response.on_hover_text(tip);
        }
        size.asked += 2.0 * margin;
        size.shown += 2.0 * margin;
        let last = self.sizes.insert(place.id, size);
        let close = |last: Size| {
            let far = (last.asked - size.asked).abs() + (last.shown - size.shown).abs();
            far.max_elem() < 0.5
        };
        size.moved |= !last.is_some_and(close);
        size
    }

    fn group(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        place: &Place,
        style: &crate::style::Style,
        at: Pos2,
        room: Room,
    ) -> (Response, Size) {
        let (node, shape) = (place.node, &style.shape);
        let id = place.widget();
        let plain = style.paint(State::default());
        let edge = plain.border_width.unwrap_or(0.0);
        let pad = vec2(
            shape.padding_x.unwrap_or(0.0) + edge,
            shape.padding_y.unwrap_or(0.0) + edge,
        );
        // Before what is inside, so that a button there gets its own presses.
        let mut paint = plain;
        let mut pressed = None;
        if node.clicks {
            let rect = Rect::from_min_size(at, self.last(place).shown);
            let response = self.control(ui, node, rect, place);
            let mut text = vec![];
            if node.text.is_empty() {
                words(node, &mut text);
            } else {
                text.push(node.text.clone());
            }
            let info = || WidgetInfo::labeled(Role::Button, !node.disabled, text.join(" "));
            response.widget_info(info);
            paint = style.paint(state(&response, node.disabled, false));
            pressed = Some(response.on_hover_cursor(egui::CursorIcon::PointingHand));
        }
        let back = ui.painter().add(Shape::Noop);

        let align = node.align.unwrap_or(match node.kind {
            Kind::Row => Align::Center,
            _ => Align::Start,
        });
        // A width that is known now, and else the one it needed the last time.
        let width = shape.width.or(room.span);
        let takes = shape.width.is_some()
            || room.span.is_some()
                && (room.fill
                    || matches!(node.kind, Kind::Column | Kind::List) && align != Align::Start
                    || node.scroll);
        let needed = self.last(place).asked.x - 2.0 * shape.margin.unwrap_or(0.0);
        let span = width.or((needed > 0.0).then_some(needed.min(room.max)));
        let less = |side: f32| (side - 2.0 * pad.x).max(1.0);
        let high = match (node.scroll, shape.height, room.high) {
            (true, Some(own), _) => Some(own),
            (_, own, Some(high)) => Some(high.max(own.unwrap_or(0.0))),
            (_, own, None) => own,
        };
        let inner = Room {
            max: less(shape.width.unwrap_or(room.max)),
            span: span.map(less),
            fill: false,
            high: high.map(|high| (high - 2.0 * pad.y).max(1.0)),
            pressed: room.pressed || node.clicks,
        };
        let from = at + pad;
        let children = self.inside(place);
        let opacity = ui.opacity();
        ui.multiply_opacity(paint.opacity.unwrap_or(1.0));
        let behind = self.back;
        if paint.background.is_some() {
            self.back = look.colour(paint.background);
        }
        let flow = (node.gap.unwrap_or(8.0), align);
        let mut size = match node.kind {
            Kind::Row if node.wrap == Some(true) => {
                self.lines(ui, look, &children, from, inner, flow)
            }
            Kind::Row => self.row(ui, look, &children, from, inner, flow),
            Kind::Grid => {
                let columns = (flow.0, node.columns);
                self.grid(ui, look, &children, from, inner, columns)
            }
            Kind::List => self.list(ui, look, &children, from, inner, place),
            _ if node.scroll && inner.high.is_some() => {
                self.scrolled(ui, look, &children, from, (inner, id), flow)
            }
            _ => self.column(ui, look, &children, from, inner, flow),
        };
        ui.set_opacity(opacity);
        self.back = behind;
        size.asked += 2.0 * pad;
        size.shown += 2.0 * pad;
        if let Some(width) = shape.width {
            (size.asked.x, size.shown.x) = (width, width);
        } else if let (true, Some(width)) = (takes, width) {
            size.shown.x = width;
        }
        if let Some(height) = shape.height {
            let least = |own: f32| if node.scroll { height } else { height.max(own) };
            (size.asked.y, size.shown.y) = (least(size.asked.y), least(size.shown.y));
        }
        if let Some(high) = room.high.filter(|_| shape.height.is_none()) {
            size.shown.y = size.shown.y.max(high);
        }
        let rect = Rect::from_min_size(at, size.shown);
        // Below what was drawn inside since.
        faded(ui, &paint).set(back, Shape::Vec(shapes(rect, &paint, look)));
        let response = pressed.unwrap_or_else(|| ui.interact(rect, id, Sense::hover()));
        if node.clicks && self.clicked(&response, place) {
            let path = place.path();
            self.send(Event::Click { path });
        }
        (response, size)
    }

    /// The elements of a column, or what a box holds.
    fn column(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        children: &[Place],
        from: Pos2,
        room: Room,
        (gap, align): (f32, Align),
    ) -> Size {
        let real = || children.iter().filter(|child| !silent(child.node));
        // Those that scroll share what the others leave.
        let growing = real().filter(|child| child.node.grows()).count();
        let share = room.high.filter(|_| growing > 0).map(|high| {
            let used: f32 = real()
                .filter(|child| !child.node.grows())
                .map(|child| self.last(child).shown.y)
                .sum();
            let gaps = real()
                .filter(|child| child.node.kind != Kind::Spacer)
                .count();
            let left = high - used - gap * gaps.saturating_sub(1) as f32;
            (left / growing as f32).max(PEEK)
        });
        let widest = real().map(|child| self.last(child).shown.x);
        let side = room.span.unwrap_or(widest.fold(0.0, f32::max));
        let mut all = Size::default();
        let mut first = true;
        for child in children {
            let node = child.node;
            if !silent(node) && node.kind != Kind::Spacer && !std::mem::take(&mut first) {
                all.asked.y += gap;
                all.shown.y += gap;
            }
            let left = offset(align, side, self.last(child).shown.x);
            let inner = Room {
                fill: align == Align::Stretch,
                high: share.filter(|_| node.grows()),
                ..room
            };
            let size = self.node(ui, look, child, from + vec2(left, all.shown.y), inner);
            all.asked = vec2(all.asked.x.max(size.asked.x), all.asked.y + size.asked.y);
            all.shown = vec2(all.shown.x.max(size.shown.x), all.shown.y + size.shown.y);
            all.moved |= size.moved;
        }
        all
    }

    /// Elements next to each other, on one line.
    fn row(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        children: &[Place],
        from: Pos2,
        room: Room,
        (gap, align): (f32, Align),
    ) -> Size {
        let tallest = children.iter().map(|child| self.last(child).asked.y);
        let high = room.high.unwrap_or(tallest.fold(0.0, f32::max));
        let after = |view: &Self, at: usize| -> f32 {
            children[at + 1..]
                .iter()
                .filter(|child| !silent(child.node))
                .map(|child| {
                    let own = rigid(child.node) || child.node.kind == Kind::Spacer;
                    let gap = if child.node.kind == Kind::Spacer {
                        0.0
                    } else {
                        gap
                    };
                    gap + if own { view.last(child).asked.x } else { 0.0 }
                })
                .sum()
        };
        let mut all = Size::default();
        let mut first = true;
        for (at, child) in children.iter().enumerate() {
            let node = child.node;
            if !silent(node) && node.kind != Kind::Spacer && !std::mem::take(&mut first) {
                all.asked.x += gap;
                all.shown.x += gap;
            }
            let last = self.last(child).shown.y;
            let tall = align == Align::Stretch || room.high.is_some() && node.grows();
            let inner = Room {
                max: (room.max - all.shown.x - after(self, at)).max(1.0),
                span: None,
                fill: false,
                high: (tall && high > 0.0).then_some(high),
                pressed: room.pressed,
            };
            let top = if tall { 0.0 } else { offset(align, high, last) };
            let size = self.node(ui, look, child, from + vec2(all.shown.x, top), inner);
            all.asked = vec2(all.asked.x + size.asked.x, all.asked.y.max(size.asked.y));
            all.shown = vec2(all.shown.x + size.shown.x, all.shown.y.max(size.shown.y));
            all.moved |= size.moved;
        }
        all
    }

    /// A row that goes on below where the next element does not fit.
    fn lines(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        children: &[Place],
        from: Pos2,
        room: Room,
        flow: (f32, Align),
    ) -> Size {
        let mut all = Size::default();
        let (mut start, mut wide) = (0, 0.0);
        for at in 0..=children.len() {
            let next = children.get(at).map(|child| self.last(child).asked.x);
            let full = next.is_some_and(|next| wide > 0.0 && wide + next > room.max + 0.5);
            if at == children.len() || full {
                let top = all.shown.y + if start > 0 { flow.0 } else { 0.0 };
                let line = &children[start..at];
                let inner = Room { high: None, ..room };
                let size = self.row(ui, look, line, from + vec2(0.0, top), inner, flow);
                all.asked.x = all.asked.x.max(size.asked.x);
                all.shown = vec2(all.shown.x.max(size.shown.x), top + size.shown.y);
                all.moved |= size.moved;
                (start, wide) = (at, 0.0);
            }
            if let (Some(next), Some(child)) = (next, children.get(at)) {
                let bare = silent(child.node) || child.node.kind == Kind::Spacer;
                wide += next + if bare { 0.0 } else { flow.0 };
            }
        }
        all.asked.y = all.shown.y;
        all
    }

    /// Columns of one width.
    fn grid(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        children: &[Place],
        from: Pos2,
        room: Room,
        (gap, columns): (f32, usize),
    ) -> Size {
        let width = room.span.unwrap_or(room.max);
        let cell = ((width - gap * (columns - 1) as f32) / columns as f32).max(1.0);
        let (still, real): (Vec<_>, Vec<_>) = children.iter().partition(|child| silent(child.node));
        for child in still {
            self.node(ui, look, child, from, room);
        }
        let mut all = Size::default();
        for (nth, line) in real.chunks(columns).enumerate() {
            let top = all.shown.y + if nth > 0 { gap } else { 0.0 };
            let tallest = line.iter().map(|child| self.last(child).shown.y);
            let high = tallest.fold(0.0, f32::max);
            let mut bottom = top;
            for (at, child) in line.iter().enumerate() {
                let own = self.last(child).shown.y;
                let spot = vec2(
                    at as f32 * (cell + gap),
                    top + offset(Align::Center, high, own),
                );
                let inner = Room {
                    max: cell,
                    span: Some(cell),
                    high: None,
                    ..room
                };
                let size = self.node(ui, look, child, from + spot, inner);
                bottom = bottom.max(top + size.shown.y);
                all.moved |= size.moved;
            }
            all.shown.y = bottom;
        }
        all.shown.x = width;
        all.asked = all.shown;
        all
    }

    /// Rows of one height, of which only those near the screen are here.
    fn list(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        children: &[Place],
        from: Pos2,
        room: Room,
        place: &Place,
    ) -> Size {
        let node = place.node;
        let mut all = Size::default();
        for (nth, child) in children.iter().enumerate() {
            let top = (node.from + nth) as f32 * node.row_height;
            let own = self.last(child).shown.y;
            let spot = vec2(0.0, top + offset(Align::Center, node.row_height, own));
            let inner = Room {
                fill: true,
                high: None,
                ..room
            };
            let size = self.node(ui, look, child, from + spot, inner);
            all.asked.x = all.asked.x.max(size.asked.x);
            all.shown.x = all.shown.x.max(size.shown.x);
            all.moved |= size.moved;
        }
        all.asked.y = node.count as f32 * node.row_height;
        all.shown.y = all.asked.y;
        if node.count == 0 {
            return all;
        }
        let screen = ui.clip_rect();
        let row = |y: f32| ((y - from.y) / node.row_height).clamp(0.0, (node.count - 1) as f32);
        let (first, last) = (row(screen.top()) as usize, row(screen.bottom()) as usize);
        let near = (last - first) / 2 + 1;
        let end = node.from + children.len();
        let ready = node.from <= first.saturating_sub(near) && end >= (last + near).min(node.count);
        // A list that is off the screen can wait, and one that was not given the
        // rows it asked for does not ask again and again.
        let shown = Rect::from_min_size(from, all.shown).intersects(screen);
        if !ready && shown && self.seen.insert(place.id, (first, last)) != Some((first, last)) {
            let path = place.path();
            self.send(Event::Seen { path, first, last });
        }
        all
    }

    /// A column that is as high as its room, and scrolls inside.
    fn scrolled(
        &mut self,
        ui: &mut Ui,
        look: &Look,
        children: &[Place],
        from: Pos2,
        (room, id): (Room, egui::Id),
        flow: (f32, Align),
    ) -> Size {
        let size = vec2(room.span.unwrap_or(room.max), room.high.unwrap_or(PEEK));
        let rect = Rect::from_min_size(from, size);
        let mut child = ui.new_child(
            UiBuilder::new()
                .id_salt(id)
                .max_rect(rect)
                .ui_stack_info(scrolls(self.back)),
        );
        let mut all = Size::default();
        egui::ScrollArea::vertical()
            .auto_shrink(false)
            .show(&mut child, |ui| {
                let width = ui.available_width();
                let inner = Room {
                    max: width,
                    span: Some(width),
                    high: None,
                    ..room
                };
                let at = ui.cursor().min;
                all = self.column(ui, look, children, at, inner, flow);
                ui.allocate_rect(Rect::from_min_size(at, all.shown), Sense::hover());
            });
        all.asked.y = all.asked.y.min(PEEK);
        all.shown = size;
        all
    }
}
