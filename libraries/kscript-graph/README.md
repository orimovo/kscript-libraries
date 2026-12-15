# kscript/graph

Use this [KScript package](src/index.kscript) to find a route, check which nodes are connected or order jobs by dependency. It has no dependencies or host capabilities.

````kscript
import "kscript/graph" as graph

let roads: graph.Graph = ```graph
London -- Oxford (57)
Oxford -- Bath (70)
London -- Reading (40)
Reading -- Bath (73)
Whitby // isolated
```
let route: graph.Route? = graph.path(roads, from: "London", to: "Bath")
assert(route?.cost == 113)
assert(route?.nodes == ["London", "Reading", "Bath"])
assert(graph.path(roads, "London", "Whitby") == null)

let jobs = graph.fromEdges([["build", "test"], ["test", "deploy"]], directed)
assert(graph.order(jobs) == ["build", "test", "deploy"])
````

## Create a graph

Copy this directory into the application as `kscript-graph` and add `"kscript/graph": {"path": "kscript-graph"}` under `dependencies` in the application's `kscript.json`. Use `kscript lock main.kscript`, review the dependency and run `kscript run main.kscript --locked`.

A fence matching the import alias calls `graph.docblock(source)` at runtime. Pass an existing string to that function directly. The parser treats the contents as data.

- Write one node or edge per line. Use `--` for two-way edges or `->` for one-way edges throughout a block. Empty blocks and blocks containing only nodes are undirected.
- An unquoted integer is an integer node. Quote text containing spaces, operators, parentheses or `//` with single or double quotes. Inside quotes a backslash escapes the next character. Outside quotes `//` starts a comment. Integer `1` and text `'1'` are different nodes.
- A weight in parentheses is a nonnegative integer or finite floating-point number. The default cost is 1. A repeated edge replaces its weight and keeps its original position. Self-loops are allowed.
- For data already in memory, `graph.fromEdges(rows, directed: false)` accepts rows of the form `[node]`, `[from, to]`, `[from, to, weight]` or `[from, [to, ...]]`. Use the `directed` flag for one-way edges.

Both constructors return a map with `.directed`, `.nodes` and `.edges`. Nodes keep first appearance order. Each edge has `.from`, `.to` and `.weight`. Pass the complete map to queries so its adjacency indexes stay consistent. Use a constructor to validate new data.

## Query a graph

| Call | Result |
| --- | --- |
| `graph.neighbours(g, of: node)` | Outgoing neighbours in edge order. Pass `incoming` for predecessors. |
| `graph.edge(g, from, to)` | An edge oriented from the requested end, or `null` if absent. |
| `graph.walk(g, from)` | Breadth-first discovery order, including the starting node. |
| `graph.reachable(g, from, to)` | Whether a route exists, including the zero-step route to the same node. |
| `graph.path(g, from, to)` | A cheapest route with `.nodes`, `.edges`, `.steps` and `.cost`, or `null` if unreachable. Pass `fewest` to charge 1 per edge or `avoid: ["Oxford"]` to exclude nodes. |
| `graph.distances(g, from)` | Minimum costs for all reachable nodes, keyed by their text. A collision such as integer `1` and text `'1'` fails. |
| `graph.components(g)` | Connected components in node order. The default ignores direction. Pass `strong` to require mutual reachability. |
| `graph.topologicalOrder(g)` | For a directed graph, the dependency order or `null` if a cycle exists. Ready nodes are processed in queue order. |
| `graph.order(g)` | The same ordering, with an assertion failure for a cycle. |

Shortest paths use Dijkstra's algorithm with a linear scan of pending nodes. Equal costs keep the first route found. Traversal, strongly connected components and dependency ordering use iterative algorithms.

## Limits and checks

The parser accepts up to 8,192 Unicode characters. Constructors accept up to 1,024 rows, 1,024 edge declarations after expanding neighbour lists, and 512 distinct nodes. A node is an integer or a nonempty string of up to 256 characters. The avoidance list holds up to 512 nodes. Named edge fields, arbitrary node records and negative weights are outside this subset.

Malformed syntax, mixed arrows, unsupported weights, unknown query endpoints and ordering an undirected graph fail with `KS_ASSERT`. KScript's numeric range and overflow checks apply. Use `graph.topologicalOrder` when a cycle is an expected result.

Run both checks from the repository root. The [unit tests](src/graph.test.kscript) need a CLI with testing enabled. The [locked application tests](../../tests/graph.py) compile standalone executables and require Rust and a native linker.

```sh
kscript test libraries/kscript-graph
python3 -B tests/graph.py /path/to/kscript
```
