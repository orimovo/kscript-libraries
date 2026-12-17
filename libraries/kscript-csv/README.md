# Comma-separated text

`kscript/csv` reads and writes small rectangular tables in memory. Both operations are pure. The caller chooses where text comes from and where it goes.

```kscript
import "kscript/csv" as csv

let table: csv.Decoded = csv.decode("item,id\n\"tea, black\",007\n")
if table.error != null => throw Csv "Could not decode the input table"
let file: csv.Encoded = csv.encode(table.rows)
if file.error != null => throw Csv "Could not encode the output table"
echo file.text
```

`decode(text: string)` returns `rows: list<list<string>>` and `error: Error?`.
`encode(rows: list<list<string>>)` returns `text: string` and `error: Error?`.
A null error means success. On failure the result contains an empty list or empty string. Check `error` before using the data.

* All cells, including headings, are strings. Spaces, tabs, leading zeroes and Unicode are preserved.
* Separate rows with LF or CRLF. Double a quote inside a quoted field. Quoted fields can contain commas, CR and LF. Output uses CRLF between rows and doubles embedded quotes.
* Empty input means zero rows. A blank line means one empty cell. A final line break terminates the last row. A trailing comma adds an empty cell. The writer quotes a lone empty cell as `""` to distinguish it from an empty table.
* Both the source and the encoded output have a limit of 8,192 Unicode scalar values. Check the encoded result even after successful decoding because canonical line breaks and quoting can increase the size.

| Error | Reason |
| --- | --- |
| `csv.Error.quote` | Misplaced or unterminated quote, or text following a closing quote |
| `csv.Error.lineBreak` | Bare CR outside a quoted field |
| `csv.Error.character` | DEL or a C0 control other than tab, CR and LF |
| `csv.Error.columns` | A row has zero fields or a different width from the first row |
| `csv.Error.limit` | Too much text, more than 256 rows or more than 64 fields per row |

The writer preserves formula-like strings. Apply a spreadsheet policy separately if the destination evaluates cell contents.

See the [locked CSV and query example](../../examples/codecs/README.md) and [test cases](src/csv.test.kscript).
