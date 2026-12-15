# kscript/mask

Find overlapping patterns in text, rows of values and rectangular grids or volumes. The [package](src/index.kscript) uses pure KScript with no dependencies or host permissions.

````kscript
import "kscript/mask" as mask

let corners: mask.Mask = ```mask
    #.#
    ...
    #.#
```
let tree = mask.define("Tree", corners, {".": mask.any()})
let trees = mask.find("#.#.#\n.#...\n#.#.#", tree)
assert(trees.length == 2)
assert(trees[0].points->pluck("column") == [0, 2, 0, 2])

let mirror = mask.define("Mirror", "xyyx", {x: mask.capture(), y: mask.capture()})
let match = mask.find("ioxxoj", mirror)[0]
assert(match.captures == {x: "o", y: "x"})
assert(match.points[0] == {column: 1, row: 0, layer: 0, symbol: "x", value: "o"})
````

Copy this directory into your application as `kscript-mask`. Add `"kscript/mask": {"path": "kscript-mask"}` under `dependencies` in the application manifest. Run `kscript lock main.kscript`, review the lock and use `kscript run main.kscript --locked`.

## Draw a pattern

A fence labelled with the import alias calls `mask.docblock(source)` at runtime. The body stays literal, including braces and backslashes. Each Unicode scalar is one cell. Drawings drop their shared leading spaces. Blank lines separate layers. The default kind is `"Mask"` and every character matches itself.

Use `mask.define(kind, layout, symbols: ...)` to name a drawing or change its symbols. The layout can be a string or another drawing. Overrides preserve other rules and leave the original unchanged. Each key is one character used in the drawing.

| Symbol rule | Meaning |
| --- | --- |
| `{t: "taken", f: "free"}` | Match complete cell values. For example, `"tfft"` selects two free seats between taken seats in a list of words. |
| `{"#": ["#", "."]}` | Accept any listed value independently at each occurrence. |
| `{".": mask.any()}` | Ignore these cells. They can extend beyond the input edge and contribute no points. |
| `{x: mask.capture()}` | Bind the value as `.captures.x`. All occurrences of x must agree. Different capture symbols must hold distinct known values. |
| `{x: mask.capture(["a", "b"])}` | Bind a value from a nonempty list of choices. |

`mask.rotate(pattern, turns: 1)` turns each layer clockwise by a number of quarter turns. Negative turns go anticlockwise. `mask.mirror(pattern)` reverses the columns of each row. Both return new drawings.

## Search

Call `mask.find(input, pattern)` with one pattern or a list. Text input preserves spaces. Empty lines separate layers. LF, CRLF and CR are accepted. A flat list represents one row, a list of rows represents one grid, and a list of grids represents a volume. A string in a list is one complete cell. Use `text->grid()` for a single grid of characters.

Each match has `.kind`, `.points`, `.captures` and `.copies` (normally 1). Each point has a zero-based `.column`, `.row` and `.layer`, plus the drawing's `.symbol` and the matched `.value`. Results follow pattern order, then orientation order (original first), then layer, row and column. Rotations covering the same cells count once per pattern. An unsuccessful search returns `[]`.

- Add `rotated` to try the reverse of a row, all four quarter turns of a grid, or all 24 rotations in a volume.
- Add `blank: "?"` to treat that input value as unknown. A known capture or corresponding tile cell fills a blank. Otherwise it stays blank and adds no capture.
- Add `repeated` to tile from the origin. The first tile must fit. Later copies can be clipped at the edges. Corresponding occupied cells agree across copies. The result describes the first tile and counts every copy, including partial ones.

## Read runs

`mask.run(kind, alphabet, symbol: "cell")` matches maximal spans of one or more whole cells. Every character of a cell's text must belong to the alphabet. For example, `mask.run("PartNumber", "0123456789", symbol: "digit")` finds both `12` and `34` in `"12.34"` and treats `["12", "34"]` as one run of two cells.

Runs read each layer by row, then by column with `rotated`. With `repeated`, supply a single row to find its shortest repeating prefix. For example, `mask.find("rgbrgbrgbr", mask.run("Colours", "rgb"), repeated)` returns three points and four copies. Adding `rotated` also tries the row backwards. Runs support explicit alphabets only. General regex syntax, predicate callbacks and geometric shape detection are outside this package.

## Limits and checks

Use nonempty rectangular inputs and drawings. All layers must have equal dimensions. Each cell must be a string, integer, float or Boolean. Matching uses KScript equality. Empty or ragged layouts, tabs in drawings, unused symbol keys, all-ignored masks, extra drawing layers and invalid options fail validation. Structural checks run during execution and report `KS_ASSERT`. Invalid argument types can report `KS_TYPE`.

| Item | Maximum |
| --- | --- |
| Source text | 8,192 Unicode scalars |
| Input | 4,096 cells |
| Drawing or repeated run | 256 cells |
| String cell, run alphabet or choice list | 256 scalars or choices |
| Kind or run symbol | 128 scalars |
| Patterns per call | 32 |

KScript's execution and aggregate value limits still apply to large searches and result sets. Run the [unit cases](src/mask.test.kscript) from the repository root with a testing-enabled CLI. The [locked VM and standalone checks](../../tests/mask.py) require Rust and a native linker.

```sh
kscript test libraries/kscript-mask
python3 -B tests/mask.py /path/to/kscript
```
