# Reading fenced text

Install `kscript/csv` and `kscript/convert`. Import the extension under an alias distinct from the fence labels. Each fence keeps its text until the call to `convert`. CSV uses the first row as column names by default. Use `not header` to keep every row as a list.

````kscript
import "kscript/convert" as formats

let settings = ```yaml
theme: dark
size: 12
```
assert(settings->convert(from: yaml).size == 12)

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

Inputs are limited to 8,192 characters. JSON accepts nested objects and arrays to depth 32 and rejects duplicate keys. YAML supports a flat settings map with plain text, numbers, booleans, null and double-quoted JSON strings. Use JSON for nested data. CSV uses the limits and quoting rules of `kscript/csv`. Conversion failures can be handled with `catch Json`, `catch Csv`, `catch Yaml` or `catch Limit`.
