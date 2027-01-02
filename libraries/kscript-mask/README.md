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
echo trees.length // 2
echo trees[0].points->pluck("column") // [0, 2, 0, 2]

let mirror = mask.define("Mirror", "xyyx", {x: mask.capture(), y: mask.capture()})
let match = mask.find("ioxxoj", mirror)[0]
echo match.captures // {x: "o", y: "x"}
echo match.points[0] // {column: 1, row: 0, layer: 0, symbol: "x", value: "o"}
````

Copy this directory into your application as `kscript-mask`. Add `"kscript/mask": {"path": "kscript-mask"}` under `dependencies` in the application manifest. Run `kscript lock main.kscript`, review the lock and use `kscript run main.kscript --locked`.

## Draw a pattern

A fence labelled with the import alias calls `mask.docblock(source)` at runtime. The body stays literal, including braces and backslashes. Each Unicode scalar is one cell. Drawings drop their shared leading spaces. Blank lines separate layers. The default kind is `"Mask"` and every character matches itself.

Use `mask.define(kind, layout, symbols: ...)` to name a drawing or change its symbols. The layout can be a string or another drawing. Overrides preserve other rules and leave the original unchanged. Each key is one character used in the drawing.

| Symbol rule | Meaning |
| --- | --- |
| `{t: "taken", f: "free"}` | Match complete cell values. For example, `"tfft"` selects two free seats between taken seats in a list of words. |
| `{"#": ["#", "."]}` | Accept any listed value independently at each occurrence. |
| `{".": mask.any()}` | Ignore these cells. A symbol may not be `null`. They can extend beyond the input edge and contribute no points. |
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

Runs read each layer by row, then by column with `rotated`. With `repeated`, supply a single row to find its shortest repeating prefix. For example, `mask.find("rgbrgbrgbr", mask.run("Colours", "rgb"), repeated)` returns three points and four copies. Adding `rotated` also tries the row backwards. Runs support explicit alphabets only. A layout with parts, such as letters and then digits, is a [pattern of the language](https://github.com/orimovo/kscript-lang/blob/main/docs/native-types.md#regular-expressions): `text->findAll(/[A-Z]+\d+/)`. A text given to this package is always a drawing, never a pattern.

## Shapes

```kscript
import "kscript/mask" as mask

let plan = "####\n#..#\n####"
echo mask.find(plan, mask.rectangle(4, 3)).length          // 1

// A list of points is searched as a grid.
let points = [{column: 1, row: 1}, {column: 2, row: 2}, {column: 3, row: 3}]
echo mask.find(mask.plot(points), mask.diagonal(3), rotated).length   // 1
```

| Call | Draws |
| --- | --- |
| `line(length)` | A row of cells. With `rotated` also a column |
| `diagonal(length)` | A slanting row. With `rotated` both ways |
| `rectangle(width, height, filled)`, `square(side, filled)` | The edge, or all of it with `filled` |
| `diamond(radius)` | A square on a corner |
| `circle(radius)` | A ring of the cells that are `radius` from the middle. `circle(1)` is the four cells beside it |

Cells of a shape are `#`, and cells beside it may hold anything. A shape is a drawing of at most 256 cells: a square has up to 16 a side, a diamond or circle a radius up to 7. `plot(points)` takes `{column, row}` from 0 and gives a grid of at most 40,000 cells.

## Limits and checks

Use nonempty rectangular inputs and drawings, or give `find` a `pad` value for input with short rows: `mask.find("##\n#", pattern, pad: " ")`. All layers must have equal dimensions. Each cell must be a string, integer, float or Boolean. Matching uses KScript equality. Empty or ragged layouts, tabs in drawings, unused symbol keys, all-ignored masks, extra drawing layers and invalid options fail validation. Structural checks run during execution and report `MaskError`. Invalid argument types can report `KS_TYPE`.

| Item | Maximum |
| --- | --- |
| Source text | 8,192 Unicode scalars |
| Input | 4,096 cells, or up to 40,000 with `most: 40000` |
| Drawing or repeated run | 256 cells |
| String cell, run alphabet or choice list | 256 scalars or choices |
| Kind or run symbol | 128 scalars |
| Patterns per call | 32 |

KScript's execution and aggregate value limits still apply to large searches and result sets. Run the [unit cases](src/mask.test.kscript) from the repository root with a testing-enabled CLI. The [locked VM and standalone checks](../../tests/mask.py) require Rust and a native linker.

```sh
kscript test libraries/kscript-mask
python3 -B tests/mask.py /path/to/kscript
```
