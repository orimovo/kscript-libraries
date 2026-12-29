//! Added by KScript: right-to-left text (UAX #9). See `KSCRIPT.md`.
//!
//! [`super::Row::glyphs`] stays in the order of the text, one glyph for each
//! `char`, so a column is still a character. Only the positions are reordered.

use unicode_bidi::BidiInfo;

use super::text_layout_types::{Glyph, Row};

/// Is there anything here that a left-to-right layout gets wrong?
/// Text without it takes the path it always took.
pub(super) fn needs_bidi(text: &str) -> bool {
    text.chars().any(|c| {
        matches!(c,
            '\u{0590}'..='\u{08FF}'
            | '\u{200F}' | '\u{202B}' | '\u{202E}' | '\u{2067}'
            | '\u{FB1D}'..='\u{FDFF}'
            | '\u{FE70}'..='\u{FEFC}'
            | '\u{10800}'..='\u{10FFF}'
            | '\u{1E800}'..='\u{1EFFF}')
    })
}

/// The levels of the characters and of the paragraphs of one text.
pub(super) fn resolve(text: &str) -> Option<BidiInfo<'_>> {
    needs_bidi(text).then(|| BidiInfo::new(text, None))
}

/// Does the paragraph that holds this byte read from the right?
pub(super) fn paragraph_is_rtl(info: &BidiInfo<'_>, byte: usize) -> bool {
    info.paragraphs
        .iter()
        .find(|paragraph| paragraph.range.contains(&byte))
        .is_some_and(|paragraph| paragraph.level.is_rtl())
}

/// A shaping run holds one script, or the second one is not joined or formed.
/// Digits, spaces and punctuation go with their neighbours.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Script {
    Hebrew,
    Arabic,
    Other,
}

pub(super) fn script(cluster: &str) -> Option<Script> {
    cluster.chars().find(|c| c.is_alphabetic()).map(|c| match c {
        '\u{0590}'..='\u{05FF}' | '\u{FB1D}'..='\u{FB4F}' => Script::Hebrew,
        '\u{0600}'..='\u{06FF}'
        | '\u{0750}'..='\u{077F}'
        | '\u{0870}'..='\u{08FF}'
        | '\u{FB50}'..='\u{FDFF}'
        | '\u{FE70}'..='\u{FEFC}' => Script::Arabic,
        _ => Script::Other,
    })
}

/// Moves the glyphs of one wrapped row from the order of the text to the order
/// on screen. Rules L1 and L2 of UAX #9.
pub(super) fn reorder(row: &mut Row) {
    let paragraph = u8::from(row.rtl);
    if paragraph == 0 && row.glyphs.iter().all(|g| g.level == 0) {
        return;
    }
    // Spaces at the end of a row stand at the end of the paragraph.
    for glyph in row.glyphs.iter_mut().rev() {
        if !glyph.chr.is_whitespace() {
            break;
        }
        glyph.level = paragraph;
    }

    // A glyph with no width of its own stays with the one before it: a mark, or
    // the second letter of a ligature.
    let starts: Vec<usize> = (0..row.glyphs.len())
        .filter(|&i| i == 0 || row.glyphs[i].advance_width > 0.0)
        .collect();
    let Some(left) = row.glyphs.first().map(|g| g.pos.x) else {
        return;
    };
    let end = |unit: usize| starts.get(unit + 1).copied().unwrap_or(row.glyphs.len());
    let width = |unit: usize| {
        let next = starts.get(unit + 1).map_or_else(
            || {
                row.glyphs[starts[unit]..]
                    .iter()
                    .map(Glyph::max_x)
                    .fold(f32::MIN, f32::max)
            },
            |&i| row.glyphs[i].pos.x,
        );
        next - row.glyphs[starts[unit]].pos.x
    };
    let level = |unit: usize| row.glyphs[starts[unit]].level;

    let mut order: Vec<usize> = (0..starts.len()).collect();
    let highest = (0..starts.len()).map(level).max().unwrap_or(0);
    for at_least in (1..=highest).rev() {
        let mut from = 0;
        while from < order.len() {
            let mut to = from;
            while to < order.len() && level(order[to]) >= at_least {
                to += 1;
            }
            order[from..to].reverse();
            from = to + 1;
        }
    }

    // How far each unit goes, and where in it the glyphs of no width stand.
    let mut moves = vec![0.0; starts.len()];
    let mut x = left;
    for &unit in &order {
        moves[unit] = x - row.glyphs[starts[unit]].pos.x;
        x += width(unit);
    }
    let mut placed = Vec::with_capacity(row.glyphs.len());
    for unit in 0..starts.len() {
        let start = row.glyphs[starts[unit]].pos.x;
        let (span, rtl) = (width(unit), level(unit) % 2 == 1);
        for glyph in &row.glyphs[starts[unit]..end(unit)] {
            let inside = glyph.pos.x - start;
            let inside = if rtl {
                span - inside - glyph.advance_width
            } else {
                inside
            };
            placed.push((start + moves[unit] + inside, moves[unit]));
        }
    }
    let mut owner_moves = Vec::with_capacity(placed.len());
    for (glyph, (at, moved)) in row.glyphs.iter_mut().zip(placed) {
        // The picture moves with the unit, wherever the box of the glyph goes.
        glyph.uv_rect.offset.x += glyph.pos.x + moved - at;
        glyph.pos.x = at;
        owner_moves.push(moved);
    }
    for (owner, glyph) in &mut row.extra {
        glyph.pos.x += owner_moves.get(*owner).copied().unwrap_or(0.0);
    }
}

impl Row {
    /// Is any part of this row read from the right?
    pub(crate) fn is_bidi(&self) -> bool {
        self.rtl || self.glyphs.iter().any(|g| g.level > 0)
    }

    /// Where the caret before this column stands in a row with right-to-left text.
    pub(crate) fn bidi_x_offset(&self, column: usize) -> f32 {
        if let Some(glyph) = self.glyphs.get(column) {
            if glyph.level % 2 == 1 {
                glyph.max_x()
            } else {
                glyph.pos.x
            }
        } else {
            match self.glyphs.last() {
                Some(last) if last.level % 2 == 1 => last.pos.x,
                Some(last) => last.max_x(),
                None => self.size.x,
            }
        }
    }

    /// The column a click at `x` asks for.
    pub(crate) fn bidi_column_at(&self, x: f32) -> usize {
        let away = |g: &Glyph| (g.pos.x - x).max(x - g.max_x()).max(0.0);
        let Some((column, glyph)) = self
            .glyphs
            .iter()
            .enumerate()
            .filter(|(_, g)| g.advance_width > 0.0)
            .min_by(|(_, a), (_, b)| away(a).total_cmp(&away(b)))
        else {
            return self.glyphs.len();
        };
        let right_half = x >= glyph.pos.x + glyph.advance_width / 2.0;
        if right_half == (glyph.level % 2 == 1) {
            return column;
        }
        self.glyphs[column + 1..]
            .iter()
            .position(|g| g.advance_width > 0.0)
            .map_or(self.glyphs.len(), |next| column + 1 + next)
    }

    /// The column whose caret is the next one to the left or right on screen.
    pub(crate) fn column_beside(&self, column: usize, right: bool) -> Option<usize> {
        let here = self.bidi_x_offset(column);
        (0..=self.glyphs.len())
            .map(|c| (c, self.bidi_x_offset(c) - here))
            .map(|(c, away)| (c, if right { away } else { -away }))
            .filter(|&(_, away)| away > 0.5)
            .min_by(|a, b| {
                a.1.total_cmp(&b.1)
                    .then(a.0.abs_diff(column).cmp(&b.0.abs_diff(column)))
            })
            .map(|(c, _)| c)
    }
}
