# URL query pairs

`kscript/query` converts a query string to and from ordered key/value pairs without a host grant. Pass the raw query after the question mark, such as `request.query` from `kscript/http`. The caller separates the path and fragment first.

```kscript
import "kscript/query" as query

let data: query.Decoded = query.decode("tag=tea+time&tag=%E9%9B%AA&flag=", form: true)
if data.error != null => throw Query "Could not decode the form"
let url: query.Encoded = query.encode(data.pairs)
if url.error != null => throw Query "Could not encode the query pairs"
echo url.text
```

`decode(text: string, form: bool = false)` returns `pairs: list<list<string>>` and `error: Error?`.
`encode(pairs: list<list<string>>, form: bool = false)` returns `text: string` and `error: Error?`.
Check for a null error before using the data. A failure returns an empty list or empty string.

* Each pair has exactly two strings. Order, duplicate keys, empty names and empty values survive a round trip. The empty query contains zero pairs. `=` contains one pair of empty strings.
* Without `form: true`, `draft` is a name with an empty value and `a=1&` holds one pair, as browsers read a URL.
* Split on raw `&` and the first raw `=` in each pair. Both hex cases are accepted. Decode percent escapes once as strict UTF-8, including escaped control characters. Apply application-specific validation before using decoded data.
* The default writer leaves ASCII letters, digits and `-._~` literal. All other bytes use uppercase percent escapes. A space becomes `%20`. A literal `+` in the input query means a plus sign.
* With `form: true`, a space becomes `+` and a raw plus sign decodes to a space. The writer leaves `*` literal and escapes `~`. Both modes encode a plus sign as `%2B`.
* Supply at most 128 pairs and 8,192 ASCII characters of query text. Check the result after encoding because canonical escaping can increase the length.

| Error | Reason |
| --- | --- |
| `query.Error.pair` | With `form: true`, a missing equals sign or an empty segment. From `encode`, a list with other than two strings |
| `query.Error.character` | A raw character outside the URL query alphabet, including whitespace, `#` or non-ASCII text |
| `query.Error.escape` | Incomplete or non-hex escape, or malformed UTF-8 |
| `query.Error.limit` | Too many pairs or too much encoded text |

This prerelease uses the KScript methods `utf8Bytes`, `utf8Text` and `divFloor`. See the [locked CSV and query example](../../examples/codecs/README.md) and [test cases](src/query.test.kscript).

## Path segments

`query.pathSegments("/a%20b/%40me")` returns `["a b", "@me"]`: it splits on `/` first, then decodes each segment once as strict UTF-8. An escaped unreserved character or `%2F` is refused. It returns null for a path to answer with 400, as listed in [kscript/routes](../kscript-routes/README.md#paths-wildcards-and-methods).
