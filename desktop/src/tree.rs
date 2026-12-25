//! What the script asks for: data only. A handler stays in the script and the
//! window names the element that was used.
use crate::{
    menu::{Keys, coded},
    style::{Style, System},
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};

const NODES: usize = 4096;
const DEPTH: usize = 32;
const TITLE: usize = 256;
const SIDE: f32 = 8192.0;
/// Beyond this a screen coordinate is no longer exact.
const TALL: f32 = 16_000_000.0;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    #[default]
    Column,
    Row,
    Box,
    Spacer,
    Text,
    Button,
    Field,
    Check,
    Select,
    Slider,
    /// Several lines to type in.
    Area,
    Grid,
    /// Draws nothing and speaks up again and again.
    Timer,
    /// A line for a number, which refuses other text.
    Number,
    /// Rows of one height. Only those near the screen are here.
    List,
    /// Draws nothing. The window has its text as title.
    Title,
    /// A menu of the window, or one inside another. `menu.rs` shows it.
    Menu,
    Item,
    /// The line between two items.
    Line,
}

impl Kind {
    /// Whether it stands in a menu and nowhere else.
    fn listed(self) -> bool {
        matches!(self, Self::Item | Self::Line)
    }
}

/// Where the children of a column or a row stand across it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Align {
    Start,
    Center,
    End,
    Stretch,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
pub struct Node {
    pub kind: Kind,
    /// Keeps an element the same one when its neighbours change.
    pub key: Option<String>,
    pub text: String,
    /// The text of a field.
    pub value: String,
    pub placeholder: String,
    /// A ticked box.
    pub on: bool,
    pub disabled: bool,
    pub variant: Option<String>,
    pub tooltip: Option<String>,
    pub gap: Option<f32>,
    /// Boxed: a frame can name far more nodes than `check` lets through.
    pub style: Option<Box<Style>>,
    pub options: Vec<String>,
    pub chosen: Option<usize>,
    pub number: f64,
    pub min: f64,
    pub max: f64,
    pub step: f64,
    /// Milliseconds between two ticks of a timer.
    pub every: u64,
    pub columns: usize,
    pub rows: usize,
    pub align: Option<Align>,
    /// A row that goes on below, or a text that does. A text does unless told.
    pub wrap: Option<bool>,
    /// A column that takes the height that is left, and scrolls inside it.
    pub scroll: bool,
    /// A box that is a button.
    pub clicks: bool,
    /// The keys that choose an item, such as mod+n.
    pub keys: Option<String>,
    /// A menu whose items stand in the one macOS names after the program.
    pub app: bool,
    /// Whether the script hears of each letter, and of the text once it is done.
    pub live: Option<bool>,
    pub leaves: bool,
    /// How many rows a list has, and the number of the first one here.
    pub count: usize,
    pub from: usize,
    pub row_height: f32,
    pub children: Vec<Node>,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Scheme {
    #[default]
    System,
    Light,
    Dark,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Titlebar {
    #[default]
    System,
    /// The edge of a window without its title bar.
    Border,
    None,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
pub struct Window {
    pub title: String,
    pub width: f32,
    pub height: f32,
    pub min_width: Option<f32>,
    pub min_height: Option<f32>,
    pub max_width: Option<f32>,
    pub max_height: Option<f32>,
    pub resizable: bool,
    pub minimizable: bool,
    pub maximizable: bool,
    pub titlebar: Titlebar,
    pub taskbar: bool,
    pub scheme: Scheme,
    /// The system to look like. This one, unless named.
    pub system: Option<System>,
    /// Changes to the sheet of the system, by control name.
    pub styles: BTreeMap<String, Style>,
    /// A question or a message: as high as its content, and Escape closes it.
    pub dialog: bool,
    pub root: Node,
}

impl Default for Window {
    fn default() -> Self {
        Self {
            title: "KScript".into(),
            width: 480.0,
            height: 320.0,
            min_width: None,
            min_height: None,
            max_width: None,
            max_height: None,
            resizable: true,
            minimizable: true,
            maximizable: true,
            titlebar: Titlebar::System,
            taskbar: true,
            scheme: Scheme::System,
            system: None,
            styles: BTreeMap::new(),
            dialog: false,
            root: Node::default(),
        }
    }
}

/// The code that says why a window or a drawing was refused.
fn refused(error: serde_json::Error) -> String {
    let error = error.to_string();
    let (reason, _) = error.split_once(" at line ").unwrap_or((&error, ""));
    let known = reason.starts_with("colour-") && reason.len() <= 48;
    (if known { reason } else { "input" }).into()
}

/// The system draws the title, and obeys characters that reverse what follows.
fn misleading(c: char) -> bool {
    c.is_control() || matches!(c, '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}')
}

fn title(text: &str) -> Result<(), String> {
    let sound = text.len() <= TITLE && !text.chars().any(misleading);
    sound.then_some(()).ok_or_else(|| "title".into())
}

impl Window {
    pub fn parse(text: &str) -> Result<Self, String> {
        let window: Self = serde_json::from_str(text).map_err(refused)?;
        title(&window.title)?;
        let side = |n: f32| (1.0..=SIDE).contains(&n);
        let bounds = [
            window.min_width,
            window.min_height,
            window.max_width,
            window.max_height,
        ];
        if !side(window.width) || !side(window.height) || !bounds.into_iter().flatten().all(side) {
            return Err("input".into());
        }
        window.root.check()?;
        Ok(window)
    }
}

impl Node {
    pub fn parse(text: &str) -> Result<Self, String> {
        let node: Self = serde_json::from_str(text).map_err(refused)?;
        node.check()?;
        Ok(node)
    }

    /// The last title in the drawing.
    pub fn title(&self) -> Option<&str> {
        let own = (self.kind == Kind::Title).then_some(self.text.as_str());
        own.or_else(|| self.children.iter().rev().find_map(Self::title))
    }

    /// Whether it takes the height that is left, for something that scrolls.
    pub fn grows(&self) -> bool {
        let fixed = self
            .style
            .as_ref()
            .is_some_and(|style| style.shape.height.is_some());
        !fixed && (self.scroll || self.children.iter().any(Self::grows))
    }

    fn check(&self) -> Result<(), String> {
        let mut left = NODES;
        let mut open = vec![(self, 1, false)];
        let mut taken = HashSet::new();
        while let Some((node, depth, menu)) = open.pop() {
            left = left.checked_sub(1).ok_or("limit")?;
            if depth > DEPTH {
                return Err("limit".into());
            }
            if node.kind == Kind::Title {
                title(&node.text)?;
            }
            if let Some(text) = &node.keys {
                let keys = Keys::parse(text)?;
                if !taken.insert(keys) {
                    return Err(coded("same", text));
                }
            }
            let rows = node.from.checked_add(node.children.len());
            let sound = match node.kind {
                Kind::Timer => (16..=86_400_000).contains(&node.every),
                Kind::Slider | Kind::Number => {
                    node.min < node.max && (node.max - node.min).is_finite() && node.step >= 0.0
                }
                Kind::Grid => (1..=64).contains(&node.columns),
                Kind::Area => node.rows <= 200,
                Kind::List => {
                    (1.0..=SIDE).contains(&node.row_height)
                        && node.count as f32 * node.row_height <= TALL
                        && rows.is_some_and(|end| end <= node.count)
                }
                // Its lines have different heights.
                Kind::Row => node.wrap != Some(true) || node.align != Some(Align::Stretch),
                Kind::Select => node.chosen.is_none_or(|at| at < node.options.len()),
                _ => true,
            };
            let own = node.kind == Kind::Menu;
            let sound = sound
                && if menu {
                    own || node.kind.listed()
                } else {
                    !node.kind.listed()
                };
            let gap = node.gap.is_none_or(|n| (0.0..=SIDE).contains(&n));
            if !sound || !gap {
                return Err("input".into());
            }
            left = left.checked_sub(node.options.len()).ok_or("limit")?;
            open.extend(node.children.iter().map(|child| (child, depth + 1, own)));
        }
        Ok(())
    }
}
