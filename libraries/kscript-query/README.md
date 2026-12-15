# URL query pairs

`kscript/query` converts a query string to and from ordered key/value pairs without a host grant. Pass the raw query after the question mark, such as `request.query` from `kscript/http`. The caller separates the path and fragment first.

```kscript
import "kscript/query" as query

let data: query.Decoded = query.decode("tag=tea+time&tag=%E9%9B%AA&flag=", form: true)
assert(data.error == null and data.pairs == [["tag", "tea time"], ["tag", "雪"], ["flag", ""]])
let url: query.Encoded = query.encode(data.pairs)
assert(url.error == null and url.text == "tag=tea%20time&tag=%E9%9B%AA&flag=")
```

`decode(text: string, form: bool = false)` returns `pairs: string[][]` and `error: Error?`.
`encode(pairs: string[][], form: bool = false)` returns `text: string` and `error: Error?`.
Check for a null error before using the data. A failure returns an empty list or empty string.

* Each pair has exactly two strings. Order, duplicate keys, empty names and empty values survive a round trip. The empty query contains zero pairs. `=` contains one pair of empty strings.
* Split on raw `&` and the first raw `=` in each pair. Both hex cases are accepted. Decode percent escapes once as strict UTF-8, including escaped control characters. Apply application-specific validation before using decoded data.
* The default writer leaves ASCII letters, digits and `-._~` literal. All other bytes use uppercase percent escapes. A space becomes `%20`. A literal `+` in the input query means a plus sign.
* With `form: true`, a space becomes `+` and a raw plus sign decodes to a space. The writer leaves `*` literal and escapes `~`. Both modes encode a plus sign as `%2B`.
* Supply at most 128 pairs and 8,192 ASCII characters of query text. Check the result after encoding because canonical escaping can increase the length.

| Error | Reason |
| --- | --- |
| `query.Error.pair` | Missing equals sign, empty segment, or list with other than two strings |
| `query.Error.character` | A raw character outside the URL query alphabet, including whitespace, `#` or non-ASCII text |
| `query.Error.escape` | Incomplete or non-hex escape, or malformed UTF-8 |
| `query.Error.limit` | Too many pairs or too much encoded text |

This prerelease uses the KScript methods `utf8Bytes`, `utf8Text` and `divFloor`. See the [locked CSV and query example](../../examples/codecs/README.md) and [test cases](src/query.test.kscript).
