# JSON, YAML and CSV as data

`kscript/convert` reads text as lists, maps, numbers and text, and writes them back. Add `kscript/csv` too. Import it under a name that no fence label uses. A fence keeps its text until the call to `convert`.

````kscript
import "kscript/convert" as formats

let settings = ```yaml
theme: dark
size: 12          # a comment
services:
- name: web
  ports: [8080, 8443]
  run: |
    install
    start
- {name: cache, enabled: true, note: ~}
```
let config = settings->convert(from: yaml)
echo config.size
echo config.services[0].ports
echo config.services[1].enabled

interface Fruit { fruit: string, price: float? }
let prices = "fruit;price\napple;3.5\nplum;"
let fruit: list<Fruit> = prices->convert(from: csv, separator: semicolon, numbers: ["price"])
echo fruit[0].price
echo prices->convert(from: csv, not header, separator: semicolon)[0]

let order = '{"fruit":"apple","count":3}'->convert(from: json)
echo order.count

fn read(text: string): any => text->convert(from: yaml) catch Yaml => "{err.message} ({err.line})"
echo read("ports:\n  - 80\n  - &web 443")
````

```kscript
import "kscript/convert" as formats

let config = {name: "web", ports: [80, 443], ready: "yes", run: "install\nstart\n"}
echo formats.encode(config, to: yaml)
echo formats.encode(config, to: json, indented)
echo formats.encode([{fruit: "apple", price: 3}], to: csv)
// The format that the name of a file says.
echo formats.encodeFor(config, "settings.yaml")
echo formats.decodeText("Café"->toBytes())
```

| Call | Gives |
| --- | --- |
| `text->convert(from: json)` | The value |
| `text->convert(from: yaml)` | The value of one document |
| `text->convert(from: csv)` | A list of maps under the names in the first row, all text |
| `..., not header` | A list of lists, the first row included |
| `..., numbers: ["price"]` | Numbers in those columns, and null for an empty cell |
| `..., separator: semicolon` | Cells split at `comma`, `semicolon`, `tab` or `pipe`. `csv.separatorOf(text)` from `kscript/csv` finds the one a file uses |
| `formats.encode(value, to: json, indented)` | JSON with two spaces a level. Compact without `indented` |
| `formats.encode(value, to: yaml)` | YAML on lines. Text is quoted when a reader could take it for something else |
| `formats.encodeFor(value, name, indented)` | The text for a file of this name: `.json`, `.yaml` or `.yml`, `.csv`, or `.tsv` with tabs. Another name is `FileFormat` |
| `formats.decodeText(data)` | The text of a file from its bytes: UTF-8 with or without a byte order mark, or UTF-16 that begins with one, as Excel and Windows tools write it. The mark is left out. Null for other bytes |
| `formats.encode(rows, to: csv)` | CSV from a list of lists, or of maps. Names become the first row in order of the alphabet |

`header`, `separator` and `numbers` are for CSV. With JSON or YAML they are a `FileFormat` error.

| `formats.encode(rows, to: markdown)` | A Markdown table. The first row is the heading, and each cell shows as it stands |
| `formats.encode(rows, to: latex)` | A LaTeX `tabular` of left columns with rules |

What `encode` writes as JSON, YAML or CSV, `convert` reads back as the same value, within the limits below. YAML has a line for each item, so write a value of more than 10,000 items as JSON. CSV keeps no types, so its cells come back as text, and null as an empty cell. Fields marked `hidden` stay out, as they do with `toJson`.

## Files

With `kscript/io`, one line reads a file that Excel saved and one writes a file in the format its name says. Run it with `--read .` and `--write .`.

```text
let text = formats.decodeText(io.readBytes("export.csv"))
io.writeText("prices.yaml", formats.encodeFor(prices, "prices.yaml"))
```

## YAML

| Read | Refused with an error |
| --- | --- |
| Maps and lists by indentation, also a list at the indent of its key | Tabs as indentation, also between a dash and an entry |
| `[a, b]` and `{a: 1}`, over several lines too | `[a: 1]`, `{a}` and `{a: }` |
| Plain, `'single'` and `"double"` quoted text, over several lines too | A quote that is never closed, an unknown escape |
| `|` and `>` with `-`, `+` or an indentation | Other marks after `|` and `>` |
| Comments after a space or on their own line | |
| `~`, `null`, `true`, `false` and decimal numbers | `007`, `0x1F`, `0o17`, `.inf`, `.nan` and whole numbers beyond 64 bits. Quote them |
| One document, with `---` before and `...` after it | Several documents. Split the text first |
| | Anchors (`&a`), aliases (`*a`), tags (`!t`), merge keys (`<<`), `? ` keys and a key that is there twice |

`yes`, `no`, `on`, `off`, dates and times such as `12:30` are text. A key without a value is an empty string, and `- ` without a value is an error. A tag or formula is never run. Spaces around plain text are dropped, the wide ones of Unicode too. Quote text to keep them.

## Errors and limits

| Error | Reason |
| --- | --- |
| `Json`, `Yaml`, `Csv` | Text that cannot be read, or a value that is no table |
| `Limit` | More than one value can hold, or UTF-16 of more than 512 KiB |
| `FileFormat` | `encodeFor` does not know the ending of the name |

`err.message` says what is wrong. `err.line` or `err.row` says where, counted from 1, and is null when it is not known. `row` is for CSV: a cell that holds no number, or a row that cannot be written. The heading is row 1.

| Format | Most |
| --- | --- |
| All | 1 MiB of text, and of the value it becomes |
| JSON | 48 levels, 10,000 items in one list or object, 100,000 values |
| YAML | 48 levels, 10,000 items in one list or map, 10,000 lines, 100,000 items and brackets in all |
| CSV | 10,000 rows with the heading, 10,000 cells in a row. As maps, each row repeats the names, so read a table of many short cells with `not header` |

These are the limits of a single value in KScript. Reading takes time in proportion to the text.
