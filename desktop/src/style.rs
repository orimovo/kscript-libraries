//! One mechanism for the look of the system and the look an application asks
//! for: a stylesheet of controls and states. An application's own style is laid
//! over the system's, field by field.
use eframe::egui::{Color32, FontFamily, FontId};
use serde::{Deserialize, Deserializer};
use std::{collections::BTreeMap, sync::LazyLock};

/// A fixed colour, or the accent colour of the system at some opacity.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Colour {
    Fixed(Color32),
    Accent(u8),
}

impl Colour {
    pub fn parse(text: &str) -> Option<Self> {
        if let Some(rest) = text.strip_prefix("accent") {
            let Some(percent) = rest.strip_prefix('/') else {
                return rest.is_empty().then_some(Self::Accent(100));
            };
            return percent.parse().ok().filter(|p| *p <= 100).map(Self::Accent);
        }
        if text.starts_with('#') {
            return Color32::from_hex(text).ok().map(Self::Fixed);
        }
        if text == "transparent" {
            return Some(Self::Fixed(Color32::TRANSPARENT));
        }
        crate::names::named(text).map(Self::Fixed)
    }

    pub fn resolve(self, accent: Color32) -> Color32 {
        match self {
            Self::Fixed(colour) => colour,
            Self::Accent(percent) => accent.gamma_multiply(f32::from(percent) / 100.0),
        }
    }
}

impl<'de> Deserialize<'de> for Colour {
    fn deserialize<D: Deserializer<'de>>(input: D) -> Result<Self, D::Error> {
        let text = String::deserialize(input)?;
        // `tree::refused` hands these words to the script.
        Self::parse(&text).ok_or_else(|| {
            let name: String = text.chars().filter(char::is_ascii_alphanumeric).collect();
            serde::de::Error::custom(format!("colour-{name}"))
        })
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Weight {
    Light,
    #[default]
    Regular,
    Medium,
    Bold,
}

impl Weight {
    pub const ALL: [Self; 4] = [Self::Light, Self::Regular, Self::Medium, Self::Bold];

    pub fn family(self) -> FontFamily {
        match self {
            Self::Light => FontFamily::Name("light".into()),
            Self::Regular => FontFamily::Proportional,
            Self::Medium => FontFamily::Name("medium".into()),
            Self::Bold => FontFamily::Name("bold".into()),
        }
    }

    /// The value of a variable font's `wght` axis.
    pub fn axis(self) -> f32 {
        match self {
            Self::Light => 300.0,
            Self::Regular => 400.0,
            Self::Medium => 510.0,
            Self::Bold => 700.0,
        }
    }
}

/// Where text stands between left and right.
#[derive(Clone, Copy, Debug, PartialEq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum TextAlign {
    Start,
    Center,
    End,
}

macro_rules! overlaid {
    ($(#[$meta:meta])* $name:ident { $($(#[$fmeta:meta])* $field:ident: $kind:ty),* $(,)? }) => {
        $(#[$meta])*
        #[derive(Clone, Debug, Default, PartialEq)]
        pub struct $name { $($(#[$fmeta])* pub $field: Option<$kind>),* }
        impl $name {
            /// Every field that `top` sets replaces this one's.
            pub fn over(mut self, top: &Self) -> Self {
                $(if top.$field.is_some() { self.$field = top.$field.clone(); })*
                self
            }
        }
    };
}

overlaid!(
    /// What a control looks like in one state.
    Paint {
        background: Colour,
        /// The lower end of a vertical gradient that starts at `background`.
        background_end: Colour,
        color: Colour,
        border: Colour,
        border_width: f32,
        radius: f32,
        shadow: Colour,
        shadow_y: f32,
        shadow_blur: f32,
        /// Drawn outside the border, as a focus ring.
        ring: Colour,
        ring_width: f32,
        opacity: f32,
    }
);

overlaid!(
    /// Sizes and text, which do not change with the state.
    Shape {
        width: f32,
        height: f32,
        min_width: f32,
        padding_x: f32,
        padding_y: f32,
        margin: f32,
        size: f32,
        weight: Weight,
        align: TextAlign,
    }
);

#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(try_from = "Written")]
pub struct Style {
    pub shape: Shape,
    pub normal: Paint,
    pub hover: Paint,
    pub pressed: Paint,
    pub focus: Paint,
    pub disabled: Paint,
    /// On or chosen: a ticked box, a switch that is on.
    pub selected: Paint,
}

/// A style as a sheet or a script writes it: every field side by side, and one
/// block for each state that differs.
#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields, rename_all = "camelCase")]
struct Written {
    width: Option<f32>,
    height: Option<f32>,
    min_width: Option<f32>,
    padding_x: Option<f32>,
    padding_y: Option<f32>,
    margin: Option<f32>,
    size: Option<f32>,
    weight: Option<Weight>,
    align: Option<TextAlign>,
    background: Option<Colour>,
    background_end: Option<Colour>,
    color: Option<Colour>,
    border: Option<Colour>,
    border_width: Option<f32>,
    radius: Option<f32>,
    shadow: Option<Colour>,
    shadow_y: Option<f32>,
    shadow_blur: Option<f32>,
    ring: Option<Colour>,
    ring_width: Option<f32>,
    opacity: Option<f32>,
    hover: Option<Box<Written>>,
    pressed: Option<Box<Written>>,
    focus: Option<Box<Written>>,
    disabled: Option<Box<Written>>,
    selected: Option<Box<Written>>,
}

impl Written {
    fn paint(&self) -> Paint {
        Paint {
            background: self.background,
            background_end: self.background_end,
            color: self.color,
            border: self.border,
            border_width: self.border_width,
            radius: self.radius,
            shadow: self.shadow,
            shadow_y: self.shadow_y,
            shadow_blur: self.shadow_blur,
            ring: self.ring,
            ring_width: self.ring_width,
            opacity: self.opacity,
        }
    }

    fn shape(&self) -> Shape {
        Shape {
            width: self.width,
            height: self.height,
            min_width: self.min_width,
            padding_x: self.padding_x,
            padding_y: self.padding_y,
            margin: self.margin,
            size: self.size,
            weight: self.weight,
            align: self.align,
        }
    }

    /// Lengths end up in layout and in texture sizes.
    fn sound(&self) -> bool {
        let lengths = [
            self.width,
            self.height,
            self.min_width,
            self.padding_x,
            self.padding_y,
            self.margin,
            self.border_width,
            self.radius,
            self.shadow_y,
            self.shadow_blur,
            self.ring_width,
        ];
        lengths
            .into_iter()
            .flatten()
            .all(|n| (0.0..=8192.0).contains(&n))
            && self.size.is_none_or(|n| (1.0..=400.0).contains(&n))
            && self.opacity.is_none_or(|n| (0.0..=1.0).contains(&n))
    }
}

impl TryFrom<Written> for Style {
    type Error = &'static str;

    fn try_from(from: Written) -> Result<Self, Self::Error> {
        let state = |of: &Option<Box<Written>>| match of {
            // Sizes stay the same, so that a control does not move under the pointer.
            Some(of) if of.shape() != Shape::default() || !of.sound() => Err("a state"),
            Some(of) => Ok(of.paint()),
            None => Ok(Paint::default()),
        };
        if !from.sound() {
            return Err("a length");
        }
        Ok(Self {
            shape: from.shape(),
            normal: from.paint(),
            hover: state(&from.hover)?,
            pressed: state(&from.pressed)?,
            focus: state(&from.focus)?,
            disabled: state(&from.disabled)?,
            selected: state(&from.selected)?,
        })
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub struct State {
    pub hover: bool,
    pub pressed: bool,
    pub focus: bool,
    pub disabled: bool,
    pub selected: bool,
}

impl Style {
    pub fn over(self, top: &Self) -> Self {
        Self {
            shape: self.shape.over(&top.shape),
            normal: self.normal.over(&top.normal),
            hover: self.hover.over(&top.hover),
            pressed: self.pressed.over(&top.pressed),
            focus: self.focus.over(&top.focus),
            disabled: self.disabled.over(&top.disabled),
            selected: self.selected.over(&top.selected),
        }
    }

    /// The states that apply, from the least to the most specific.
    pub fn paint(&self, state: State) -> Paint {
        let mut paint = self.normal.clone();
        for (on, layer) in [
            (state.selected, &self.selected),
            (state.hover && !state.disabled, &self.hover),
            (state.focus && !state.disabled, &self.focus),
            (state.pressed && !state.disabled, &self.pressed),
            (state.disabled, &self.disabled),
        ] {
            if on {
                paint = paint.over(layer);
            }
        }
        paint
    }

    pub fn font(&self) -> FontId {
        FontId::new(
            self.shape.size.unwrap_or(14.0),
            self.shape.weight.unwrap_or_default().family(),
        )
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum System {
    Macos,
    Windows,
    Gnome,
}

impl System {
    pub fn here() -> Self {
        if cfg!(target_os = "macos") {
            Self::Macos
        } else if cfg!(windows) {
            Self::Windows
        } else {
            Self::Gnome
        }
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Sheet {
    /// Used when the system does not name one.
    accent: Colour,
    controls: BTreeMap<String, Style>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Theme {
    light: Sheet,
    dark: Sheet,
}

static THEMES: LazyLock<[Theme; 3]> = LazyLock::new(|| {
    [
        include_str!("../themes/macos.json"),
        include_str!("../themes/windows.json"),
        include_str!("../themes/gnome.json"),
    ]
    .map(|text| serde_json::from_str(text).expect("a theme shipped with the program"))
});

/// The sheet in use: the system's, its accent and the application's changes.
#[derive(Clone, Debug)]
pub struct Look {
    pub system: System,
    pub dark: bool,
    pub accent: Color32,
    sheet: Sheet,
}

impl Look {
    pub fn new(
        system: System,
        dark: bool,
        accent: Option<Color32>,
        own: &BTreeMap<String, Style>,
    ) -> Self {
        let theme = &THEMES[system as usize];
        let mut sheet = if dark { &theme.dark } else { &theme.light }.clone();
        for (name, style) in own {
            let base = sheet.controls.remove(name).unwrap_or_default();
            sheet.controls.insert(name.clone(), base.over(style));
        }
        let accent = accent.unwrap_or_else(|| sheet.accent.resolve(Color32::BLUE));
        Self {
            system,
            dark,
            accent,
            sheet,
        }
    }

    /// `button` and then `button.primary` over it, then the element's own.
    pub fn style(&self, control: &str, variant: Option<&str>, own: Option<&Style>) -> Style {
        let mut style = self
            .sheet
            .controls
            .get(control)
            .cloned()
            .unwrap_or_default();
        if let Some(variant) = variant
            && let Some(top) = self.sheet.controls.get(&format!("{control}.{variant}"))
        {
            style = style.over(top);
        }
        match own {
            Some(own) => style.over(own),
            None => style,
        }
    }

    pub fn colour(&self, colour: Option<Colour>) -> Color32 {
        colour.map_or(Color32::TRANSPARENT, |c| c.resolve(self.accent))
    }
}
