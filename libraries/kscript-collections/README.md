# kscript/collections

List, text and number helpers written in KScript. No host permissions.

````kscript
import "kscript/collections" as collections

echo [1, 2, 3]->reduce(fn(total, x) => total + x, 0)
echo [3, 1, 2]->sortWith(fn(a, b) => a - b)
echo "7"->padStart(4, "0")
echo "a b&c"->urlEncode()
````

| On | Methods |
| --- | --- |
| list | `reduce(combine, start)`, `flatMap(map)`, `find(test)`, `any(test)`, `all(test)`, `sortWith(compare)` |
| string | `padStart(width, fill)`, `padEnd(width, fill)`, `stripPrefix(text)`, `stripSuffix(text)`, `urlEncode()` |
| int | `fromCodePoint()`, `bitAnd(other)`, `bitOr(other)` |

| Behaviour | Detail |
| --- | --- |
| `sortWith` | stable. The language's `sortBy(key)` is faster when a key is enough |
| Cost | results are built with `push`, so very long lists can reach the step limit |
| Errors | an empty `padStart` or `padEnd` fill, a bad code point or a negative bit operand throws `CollectionError` |
