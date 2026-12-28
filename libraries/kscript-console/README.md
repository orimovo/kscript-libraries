# Tables, Markdown, steps and timing in a terminal

`kscript/console` draws a list of records as a table, shows Markdown with styles, prints what each step of a script did and says where a run spends its time.

## Table

```kscript
import "kscript/console" as console
import "kscript/terminal" as terminal

let products = [{name: "Tea", price: GBP2.50, stock: 14}, {name: "Coffee", price: GBP12.00, stock: 3}]
terminal.print(console.table(products, columns: ["name", "stock", "price"], titles: {name: "Product"}))
```

```text
┌─────────┬───────┬──────────┐
│ Product │ stock │    price │
├─────────┼───────┼──────────┤
│ Tea     │    14 │  GBP2.50 │
│ Coffee  │     3 │ GBP12.00 │
└─────────┴───────┴──────────┘
```

| Name | Does |
| --- | --- |
| `columns: ["name", "price"]` | These columns, in this order. Without it, every name by the alphabet |
| `titles: {name: "Product"}` | Other headings. For rows that are lists, a list: `titles: ["x", "y"]` |
| `align: {stock: "center"}` | `left`, `center` or `right`. Numbers and money stand to the right without it. A row that is a list has the columns `"0"`, `"1"` |
| `borders: false` | Two spaces between columns, no lines |
| `width: terminal.width()` | The widest columns are cut, with `…`, until the table fits |

- A field that a record keeps `hidden` has no column.
- A line end in a cell is a space, and no cell can move the cursor or change a colour.
- Chinese, Japanese and emoji count as two places.
- At most 5,000 rows and 100 columns. More is `ConsoleError`.

## Markdown

```kscript
import "kscript/console" as console
import "kscript/terminal" as terminal

terminal.print(console.markdown("## Release\n\n- **Fixed** the login\n- [ ] Tell [the team](https://example.com/team)"))
```

Headings, bold and italic words, `code`, lists, tasks, quotes, code blocks, rules and tables. The address of a link stands after its words. Long lines are wrapped by the terminal.

## Steps

```kscript
import "kscript/console" as console

let total = console.step("Add up", fn() => [1, 2, 3]->sum())
echo total
```

```text
DONE Add up (0ms)
6
```

`step` gives back what the function gives. When it fails, `FAIL` is printed and the error goes on.

⚠️ A function that reads files, calls a service or starts a program needs one line in `kscript.json`, as for any function that a library calls:

```json
{"dependencies": {"kscript/console": {"path": "kscript-console", "handlers": true}}}
```

Without it, `kscript lock` says `KS_GRANT` and names the line. A step whose function gives nothing is written `console.step("Clean", fn() => clean())`.

## Timing

Where does a run spend its time? Say `lap` after each part.

```kscript
import "kscript/console" as console
import "kscript/terminal" as terminal

var watch = console.stopwatch()
let numbers = [5, 2, 9]
watch->lap("load")
echo numbers->sum()
watch->lap("add up")
terminal.print(watch->report())
```

| Call | Does |
| --- | --- |
| `watch->lap("load")` | Ends a part: the time since the lap before, or since the start. At most 10,000, more is `ConsoleError` |
| `watch->report()` | A table of the parts, the slowest first. Laps with one name count together |
| `watch->trace()` | The laps in the trace event format. Save it with `io.writeText("trace.json", watch->trace())` and open it in [Perfetto](https://ui.perfetto.dev) |

To time each call of a function, without changing its body:

```kscript
import "kscript/console" as console { timed }

fn total(numbers: list<int>): int->timed("total") => numbers->sum()
echo total([1, 2, 3])
```

```text
6
```

`TIME total (0ms)` goes to standard error, so what the script prints stays as it is. `timed("page", slow: 500ms)` says only the calls that took that long, which finds a slow page of a site that runs. Times have a whole millisecond.

Colours are left out for a file, a pipe and with `NO_COLOR`, as with [`kscript/terminal`](../kscript-terminal/README.md).

Check: `python3 -B tests/console.py /path/to/kscript`.
