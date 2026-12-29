//! Added by KScript: what [`super`] needs to lay out right-to-left text.

use core::iter;

use super::{Glyph, Paragraph, ShapingContext, TextRun, missing_glyph};
use crate::text::{
    font_face::ShapedGlyph,
    fonts::FontsImpl,
    glyph_atlas::{GlyphAllocation, OutlineGlyph},
    styled_metrics::StyledMetrics,
};

/// Emit a right-to-left run: cluster by cluster in the order of the text, which
/// is the reverse of the order of the shaper. The glyphs of one cluster keep
/// their places among themselves. [`bidi::reorder`] moves the clusters.
pub(super) fn layout_rtl_run(
    fonts: &mut FontsImpl,
    run: &TextRun,
    run_text: &str,
    glyph_buffer: &harfrust::Buffer,
    face_metrics: &StyledMetrics,
    ctx: &mut ShapingContext,
    paragraph: &mut Paragraph,
) {
    let px_scale = face_metrics.px_scale_factor;
    let infos = glyph_buffer.glyph_infos();
    let positions = glyph_buffer.glyph_positions();
    let mut end = infos.len();
    let mut start_byte = 0;
    while 0 < end {
        let cluster = infos[end - 1].cluster;
        let mut start = end - 1;
        while 0 < start && infos[start - 1].cluster == cluster {
            start -= 1;
        }
        let next_byte = if 0 < start {
            infos[start - 1].cluster as usize
        } else {
            run_text.len()
        };
        let Some(text) = run_text.get(start_byte..next_byte.max(start_byte)) else {
            break;
        };
        let Some(first) = text.chars().next() else {
            break;
        };
        if !ctx.is_first_glyph_in_section {
            paragraph.cursor_x_px += ctx.extra_letter_spacing * ctx.pixels_per_point;
        }
        ctx.is_first_glyph_in_section = false;

        let from = paragraph.glyphs.len();
        let missing = infos[start..end]
            .iter()
            .any(|info| info.glyph_id == skrifa::GlyphId::NOTDEF.to_u32());
        if missing {
            let glyph = missing_glyph(
                fonts,
                run_text,
                cluster,
                first,
                face_metrics,
                ctx,
                paragraph,
            );
            paragraph.glyphs.push(glyph);
        } else {
            let left_px = paragraph.cursor_x_px;
            let mut pen_px = left_px;
            let mut shaped = Vec::with_capacity(end - start);
            for (info, pos) in iter::zip(&infos[start..end], &positions[start..end]) {
                let mut advance_px = pos.x_advance as f32 * px_scale;
                if first == '\t' {
                    let tweak = fonts.face(run.font_key).map(|face| face.tweak());
                    let tab_size = tweak.map_or(4.0, |t| t.tab_size);
                    let (_, space) = fonts.glyph_info(ctx.family, ' ', face_metrics);
                    advance_px = tab_size * space.advance_width_unscaled.0 * px_scale;
                }
                let OutlineGlyph {
                    mut allocation,
                    x_px,
                } = fonts.allocate_glyph(
                    run.font_key,
                    face_metrics,
                    &ShapedGlyph {
                        glyph_id: skrifa::GlyphId::new(info.glyph_id),
                        h_pos: pen_px + pos.x_offset as f32 * px_scale,
                        is_cjk: false,
                    },
                );
                allocation.uv_rect.offset.y -=
                    pos.y_offset as f32 * px_scale / ctx.pixels_per_point;
                shaped.push((x_px, allocation));
                pen_px += advance_px;
            }
            paragraph.cursor_x_px = pen_px;

            // The last glyph of the shaper is the base of the cluster.
            let mut chars = text.chars();
            let left = left_px.round() / ctx.pixels_per_point;
            let right = pen_px.round() / ctx.pixels_per_point;
            for (at, (x_px, mut allocation)) in shaped.into_iter().rev().enumerate() {
                let ink = x_px as f32 / ctx.pixels_per_point;
                let x = if at == 0 { left } else { right };
                allocation.uv_rect.offset.x += ink - x;
                let chr = chars.next();
                let mut glyph = ctx.glyph(chr.unwrap_or(first), 0, 0.0, face_metrics, allocation);
                glyph.pos.x = x;
                if at == 0 {
                    glyph.advance_width = right - left;
                }
                if chr.is_some() {
                    paragraph.glyphs.push(glyph);
                } else {
                    paragraph.extra.push((from, glyph));
                }
            }
        }
        // A glyph for each character that got none.
        for chr in text.chars().skip(paragraph.glyphs.len() - from) {
            let x = paragraph.cursor_x_px.round() / ctx.pixels_per_point;
            let mut glyph = ctx.glyph(chr, 0, 0.0, face_metrics, GlyphAllocation::default());
            glyph.pos.x = x;
            paragraph.glyphs.push(glyph);
        }
        start_byte = next_byte;
        end = start;
    }
}

/// The extra glyphs of the glyphs in `range`, for the row that holds them.
pub(super) fn extras(
    paragraph: &Paragraph,
    range: core::ops::Range<usize>,
    shift: f32,
) -> Vec<(usize, Glyph)> {
    paragraph
        .extra
        .iter()
        .filter(|(owner, _)| range.contains(owner))
        .map(|&(owner, mut glyph)| {
            glyph.pos.x -= shift;
            (owner - range.start, glyph)
        })
        .collect()
}
