//! What the script asks for: data only. A handler stays in the script and the
//! window names the element that was used.
use crate::style::{Style, System};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

const NODES: usize = 4096;
const DEPTH: usize = 32;
const TITLE: usize = 256;
const SIDE: f32 = 8192.0;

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
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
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
    pub scheme: Scheme,
    /// The system to look like. This one, unless named.
    pub system: Option<System>,
    /// Changes to the sheet of the system, by control name.
    pub styles: BTreeMap<String, Style>,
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
            scheme: Scheme::System,
            system: None,
            styles: BTreeMap::new(),
            root: Node::default(),
        }
    }
}

/// The system draws the title, and obeys characters that reverse what follows.
fn misleading(c: char) -> bool {
    c.is_control() || matches!(c, '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}')
}

impl Window {
    pub fn parse(text: &str) -> Result<Self, &'static str> {
        let window: Self = serde_json::from_str(text).map_err(|_| "input")?;
        let side = |n: f32| (1.0..=SIDE).contains(&n);
        let bounds = [
            window.min_width,
            window.min_height,
            window.max_width,
            window.max_height,
        ];
        if window.title.len() > TITLE
            || window.title.chars().any(misleading)
            || !side(window.width)
            || !side(window.height)
            || !bounds.into_iter().flatten().all(side)
        {
            return Err("input");
        }
        window.root.check()?;
        Ok(window)
    }
}

impl Node {
    pub fn parse(text: &str) -> Result<Self, &'static str> {
        let node: Self = serde_json::from_str(text).map_err(|_| "input")?;
        node.check()?;
        Ok(node)
    }

    fn check(&self) -> Result<(), &'static str> {
        let mut left = NODES;
        let mut open = vec![(self, 1)];
        while let Some((node, depth)) = open.pop() {
            left = left.checked_sub(1).ok_or("limit")?;
            if depth > DEPTH {
                return Err("limit");
            }
            let sound = match node.kind {
                Kind::Timer => (16..=86_400_000).contains(&node.every),
                Kind::Slider => {
                    node.min < node.max && (node.max - node.min).is_finite() && node.step >= 0.0
                }
                Kind::Grid => (1..=64).contains(&node.columns),
                Kind::Area => node.rows <= 200,
                Kind::Select => node.chosen.is_none_or(|at| at < node.options.len()),
                _ => true,
            };
            let gap = node.gap.is_none_or(|n| (0.0..=SIDE).contains(&n));
            if !sound || !gap {
                return Err("input");
            }
            left = left.checked_sub(node.options.len()).ok_or("limit")?;
            open.extend(node.children.iter().map(|child| (child, depth + 1)));
        }
        Ok(())
    }
}
