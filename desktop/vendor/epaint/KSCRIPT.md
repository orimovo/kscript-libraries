# epaint, with right-to-left text

This is [epaint](https://github.com/emilk/egui/tree/0.38.1/crates/epaint) 0.38.1 as published on crates.io (MIT or Apache-2.0, both texts are here), with a patch of KScript. `desktop/Cargo.toml` puts it in the place of the published crate. Upstream has no right-to-left layout.

The commit that added this folder holds the crate unchanged, so `git diff` from it shows the whole patch.

| File | Change |
| --- | --- |
| `Cargo.toml` | Adds `unicode-bidi`, nothing else |
| `src/text/bidi.rs` | New: levels, scripts, the order of a row, the caret and arrows |
| `src/text/bidi_layout.rs` | New: right-to-left runs, laid out in the order of the text |
| `src/text/text_layout.rs` | Hunks only: runs split by level and script, rows reordered |
| `src/text/text_layout_types.rs` | `Glyph::level`, `Row::rtl`, `Row::extra` |
| `src/text/mod.rs`, `src/shapes/text_shape.rs` | The new module and fields |

Text without right-to-left characters takes the old path.

## Not covered

| What | How it behaves |
| --- | --- |
| Layout of the window | Rows, check boxes and sliders stay left to right |
| Selection over text of both directions, or over several rows from the right | egui draws the highlight from the two carets, so it can cover the wrong part. Copying gives the right text |
| Arrows by word | They move in the order of the text |
| Arrows where the direction changes | Two places in the text share one spot on screen, and one of them is passed over |
| Kashida justification, underline and background of reordered text | Not supported. KScript uses neither |

## A new version of egui

Take the patch with `git diff COMMIT -- desktop/vendor/epaint`, where COMMIT added the unchanged crate. Copy the new published crate (`~/.cargo/registry/src/*/epaint-VERSION`) over this folder, commit it unchanged, then apply the patch with `git apply --3way`. Change the version above. `desktop/tests/rtl/mod.rs` shows what it has to do.
