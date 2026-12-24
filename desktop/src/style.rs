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
        let (r, g, b) = match text {
            "transparent" => return Some(Self::Fixed(Color32::TRANSPARENT)),
            "black" => (0, 0, 0),
            "white" => (255, 255, 255),
            "gray" | "grey" => (128, 128, 128),
            "red" => (255, 59, 48),
            "orange" => (255, 149, 0),
            "yellow" => (255, 204, 0),
            "green" => (52, 199, 89),
            "teal" => (48, 176, 199),
            "blue" => (0, 122, 255),
            "indigo" => (88, 86, 214),
            "purple" => (175, 82, 222),
            "pink" => (255, 45, 85),
            "brown" => (162, 132, 94),
            _ => return None,
        };
        Some(Self::Fixed(Color32::from_rgb(r, g, b)))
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
        Self::parse(&text).ok_or_else(|| serde::de::Error::custom("unknown colour"))
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Weight {
    #[default]
    Regular,
    Medium,
    Bold,
}

impl Weight {
    pub const ALL: [Self; 3] = [Self::Regular, Self::Medium, Self::Bold];

    pub fn family(self) -> FontFamily {
        match self {
            Self::Regular => FontFamily::Proportional,
            Self::Medium => FontFamily::Name("medium".into()),
            Self::Bold => FontFamily::Name("bold".into()),
        }
    }

    /// The value of a variable font's `wght` axis.
    pub fn axis(self) -> f32 {
        match self {
            Self::Regular => 400.0,
            Self::Medium => 510.0,
            Self::Bold => 700.0,
        }
    }
}

macro_rules! overlaid {
    ($(#[$meta:meta])* $name:ident { $($(#[$fmeta:meta])* $field:ident: $kind:ty),* $(,)? }) => {
        $(#[$meta])*
        #[derive(Clone, Debug, Default, PartialEq, Deserialize)]
        #[serde(default, deny_unknown_fields, rename_all = "camelCase")]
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
    }
);

#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default, deny_unknown_fields)]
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
