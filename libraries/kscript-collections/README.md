# kscript/collections

List, text and number helpers written in KScript. No host permissions.

````kscript
import "kscript/collections" as collections

echo [1, 2, 3]->reduce(fn(total, x) => total + x, 0)
echo [3, 1, 2]->sortWith(fn(a, b) => a - b)
echo "7"->padStart(4, "0")
echo "a b&c"->urlEncode()

echo "HTMLParser"->snakeCase()                        // html_parser
echo [1, 2, 3]->combinations(2)                       // [[1, 2], [1, 3], [2, 3]]
echo ["a", "b"]->permutations()                       // [[a, b], [b, a]]
echo {db: {host: "a", size: 1}}->deepMerge({db: {size: 9}})   // {db: {host: a, size: 9}}
echo [40, 10, 30, 20]->percentile(50)                 // 25.0

// Only as many numbers are read as the three results need.
let squares = collections.numbers(0, 1000000000)->filter(fn(n) => n % 2 == 0)->map(fn(n) => n * n)
echo squares->take(3)                                 // [0, 4, 16]
````

| On | Methods |
| --- | --- |
| list | `reduce(combine, start)`, `flatMap(map)`, `find(test)`, `findLast(test)`, `any(test)`, `all(test)`, `sortWith(compare)`, `scan(combine, start)`: `reduce` with every running total, and without `start` from the first item |
| list | `combinations(size)`, `permutations()`, `permutations(size)`, `percentile(percent)` |
| list | `groupBy(key)`, `countBy(key)`, `toMap(key, value)`: a map, with each key as text |
| list | `reject(test)`, `partition(test)`, `uniqueBy(key)`, `takeWhile(test)`, `skipWhile(test)` |
| list | `commonBy(key, count)`: one item of each key, the most frequent first. `leastCommon(count)`: each item once, the least frequent first. Without `count` all of them |
| list | `differenceBy(other, key)`: the first item of each key that no item of `other` has |
| list of lists | `positionsOf(item)`: `{row, column}` of every cell equal to `item`, or for which `item`, a function, is true |
| list | `indexed()`: `{index, item}` for each item, for a callback that needs the position |
| map | `filterValues(test)`, `mapValues(change)`, `filterEntries(test)` and `mapEntries(change)` (the callback takes the name and the value), `pick(keys)`, `omit(keys)` |
| map | `deepMerge(more)`, and `mergeWith(more, fn(mine, theirs, name))` for a name that both have |
| string | `padStart(width, fill)`, `padEnd(width, fill)`, `stripPrefix(text)`, `stripSuffix(text)`, `urlEncode()` |
| string | `graphemes()`: the characters as a reader sees them |
| string | `trimStart(letters)`, `trimEnd(letters)`, without `letters` the white space, and `capitalize()` |
| string | `snakeCase()`, `kebabCase()`, `camelCase()`, `pascalCase()` |
| file path | `folder()`: the folder it is in, or null for a name alone. `segments()`: its names |
| int | `fromCodePoint()`, `bitAnd(other)`, `bitOr(other)`, `clamp(low, high)` |

| Behaviour | Detail |
| --- | --- |
| `sortWith` | stable. The language's `sortBy(key)` is faster when a key is enough |
| Name cases | Words end at spaces and punctuation, before a capital that follows a small letter or a digit, and before the last capital of a run: `XMLHttp` is `xml`, `http`. Apostrophes are dropped |
| `combinations`, `permutations` | Items keep their places, so two equal items count twice. The result is a list of lists, `pick[0]` is the first item of one. It grows fast: 8 items have 40,320 orders |
| Keys compared by value | `commonBy`, `leastCommon` and `differenceBy` compare keys as `==` does: map fields in any order, `null` apart from `"null"`, `1` equal to `1.0`. Each item is compared with the keys so far, so a long list with many different keys costs about their square |
| Keys as text | `groupBy`, `countBy`, `toMap` and `uniqueBy` hold a key as text. A null key, such as a field an item does not have, is `"null"`, the same as the text |
| `deepMerge` | Maps inside maps are merged. Lists and every other value of `more` replace the old one |
| `percentile` | 0 to 100. It lies between the two nearest numbers when it falls there. `null` for an empty list |
| Cost | results are built with `push`, so very long lists can reach the step limit |
| Errors | an empty `padStart` or `padEnd` fill, a bad code point, a negative bit operand, pick size or count, or a percentile outside 0 to 100 throws `CollectionError` |

## Lazy pipelines

`collections.lazy(list)` and `collections.numbers(from, until)` read an item only when a result needs it, so a filter and a map over a long range cost only what you take. `until` is not part of the range.

| Call | Gives |
| --- | --- |
| `filter(test)`, `map(change)` | A longer pipeline. Nothing is read yet |
| `take(count)` | The first results as a list |
| `first()` | The first result, or `null` |
| `toList()` | Every result |
