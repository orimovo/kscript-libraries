# Comma-separated text

`kscript/csv` reads and writes tables as text. Both operations are pure: you choose where the text comes from and where it goes. Use [kscript/convert](../kscript-convert/README.md) to read rows as maps, with numbers.

```kscript
import "kscript/csv" as csv

let table = csv.decode("item;id\n\"tea; black\";007\n", separator: semicolon)
if table.error != null => throw Csv(message: table.message ?? "", line: table.line)
echo table.rows

let file = csv.encode(table.rows)
if file.error != null => throw Csv(message: file.message ?? "", row: file.row)
echo file.text

let broken = csv.decode("item,id\ntea,\"007\nmilk,8")
echo broken.error
echo broken.message

// A file with numbers and spaces, and no header. Spaces are looked for only when you ask.
let sizes = "12  40\n 8 25\n"
let rows = csv.decode(sizes, separator: csv.separatorOf(sizes, spaces: true)).rows
echo rows                  // [[12, 40], [8, 25]]
echo csv.hasHeader(rows)   // false
```

| Call | Gives |
| --- | --- |
| `decode(text, separator: comma, not uneven)` | `rows: list<list<string>>`, or no rows with `error`, `line` and `message` |
| `encode(rows, separator: comma)` | `text: string`, or no text with `error`, `row` and `message` |
| `separatorOf(text, spaces: false)` | The separator that the first line uses most, else `comma`. Pass it to `decode` when a file can hold either. With `spaces: true` it gives `space` for numbers with spaces between them |
| `hasHeader(rows)` | `false` when the first row holds a number or the same name twice, and for no rows. Use it for a file that may come without a header |

Check `error` before you use the data. It is null on success. `line` counts lines of the text from 1, so a row whose cells hold line breaks takes several.

| Rule | Detail |
| --- | --- |
| Separators | `comma`, `semicolon`, `tab`, `pipe` and `space`. Only the one you name splits cells. With `space`, a run of spaces counts as one and spaces at the ends of a line are dropped; an empty cell is written `""` |
| Cells | Always text, headings included. Spaces, leading zeroes and Unicode stay. `"007"` stays `"007"` |
| Quotes | A quoted cell can hold separators and line breaks. Double a quote inside it. Quotes stand around a whole cell |
| Rows | End with LF or CRLF. Output uses CRLF between rows |
| Blank lines | Skipped when the first row that is not blank has several cells. Otherwise one empty cell, which the writer spells `""` |
| Row lengths | All the same, unless you pass `uneven` |
| Byte order mark | Dropped at the start |
| Formulas | Text such as `=1+1` is kept as it is and never run. A spreadsheet can run it, so check cells from strangers before you hand it one |

| Error | Reason |
| --- | --- |
| `csv.Error.quote` | A quote inside a plain cell, text after a closing quote, or a quote that is never closed. `line` is where it opened |
| `csv.Error.lineBreak` | A CR without an LF outside quotes |
| `csv.Error.character` | DEL or a control character other than tab, CR and LF |
| `csv.Error.columns` | A row without cells, or with more or fewer than the first |
| `csv.Error.limit` | More than one value can hold: 10,000 rows, 10,000 cells in a row or 1 MiB. `message` names which |

Reading takes time in proportion to the text. Rows count toward the size too, with about 2 bytes for each cell and each row, so many short cells reach 1 MiB before the text does.

See the [locked CSV and query example](../../examples/codecs/README.md) and [test cases](src/csv.test.kscript).
