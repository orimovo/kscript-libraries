//! What the script asks for: data only. A handler stays in the script and the
//! window names the element that was used.
use crate::style::{Style, System};
use serde::Deserialize;
use std::collections::BTreeMap;

const NODES: usize = 4096;
const DEPTH: usize = 32;
const TITLE: usize = 256;
const SIDE: f32 = 8192.0;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize)]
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
    pub style: Option<Style>,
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

#[derive(Clone, Debug, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Window {
    pub title: String,
    pub width: f32,
    pub height: f32,
    pub resizable: bool,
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
            resizable: true,
            scheme: Scheme::System,
            system: None,
            styles: BTreeMap::new(),
            root: Node::default(),
        }
    }
}

impl Window {
    pub fn parse(text: &str) -> Result<Self, &'static str> {
        let window: Self = serde_json::from_str(text).map_err(|_| "input")?;
        let side = |n: f32| (1.0..=SIDE).contains(&n);
        if window.title.len() > TITLE
            || window.title.chars().any(char::is_control)
            || !side(window.width)
            || !side(window.height)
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
            open.extend(node.children.iter().map(|child| (child, depth + 1)));
        }
        Ok(())
    }
}
