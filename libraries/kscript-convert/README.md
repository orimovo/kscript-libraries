# Reading fenced text

Install `kscript/csv` and `kscript/convert`. Import the extension under an alias distinct from the fence labels. Each fence keeps its text until the call to `convert`. CSV uses the first row as column names by default. Use `not header` to keep every row as a list.

````kscript
import "kscript/convert" as formats

let settings = ```yaml
theme: dark
size: 12
services:
  - name: web
    ports:
      - 8080
      - 8443
  - name: cache
    enabled: true
```
let config = settings->convert(from: yaml)
assert(config.size == 12)
assert(config.services[0].ports == [8080, 8443])
assert(config.services[1].enabled)

let prices = ```csv
fruit,price
apple,3
plum,5
```
assert(prices->convert(from: csv)[0].fruit == "apple")
assert(prices->convert(from: csv, not header)[0] == ["fruit", "price"])

let order = '{"fruit":"apple","count":3}'->convert(from: json)
assert(order.count == 3)
let fallback = "bad input"->convert(from: json) catch Json => err.type
assert(fallback == "Json")
````

Inputs are limited to 8,192 characters. JSON accepts nested objects and arrays to depth 32 and rejects duplicate keys. YAML supports block maps and sequences nested up to 32 levels. Start at column one and indent children with spaces. Use plain keys and plain text, numbers, booleans, null or double-quoted JSON strings as values. An empty mapping value with no children stays an empty string. Blank lines and whole-line comments are ignored. Quote strings containing a colon followed by a space. Inline collections, anchors and multiline scalars are outside this subset. CSV uses the limits and quoting rules of `kscript/csv`. Conversion failures can be handled with `catch Json`, `catch Csv`, `catch Yaml` or `catch Limit`.
