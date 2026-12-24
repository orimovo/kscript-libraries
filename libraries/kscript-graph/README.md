# kscript/graph

Find routes, order jobs by dependency, find loops and draw the result with this [KScript package](src/index.kscript). It has no dependencies or host capabilities. It is tested with KScript 0.16.0.

````kscript
import "kscript/graph" as graph

let roads = ```graph
London -- Oxford (57): toll, lanes 3
Oxford -- Bath (70)
London -- Reading (40)
Reading -- Bath (73)
Whitby // no roads yet
```
let route = graph.path(roads, from: "London", to: "Bath")
echo route?.cost // 113
echo route?.nodes // [London, Reading, Bath]
echo graph.path(roads, "Bath", "London", where: .toll) // null
echo graph.paths(roads, "London", "Bath")->map(.cost) // [113, 127]

let jobs = graph.fromEdges([["build", "test"], ["test", "deploy"]], directed)
echo graph.order(jobs) // [build, test, deploy]
````

Add it with `kscript lib add kscript/graph`. For a local copy, put this directory in the application as `kscript-graph` and add `"kscript/graph": {"path": "kscript-graph"}` under `dependencies` in `kscript.json`.

| I want to | Write |
| --- | --- |
| Find a route | `path(g, from, to)`, with the options below |
| Compare routes | `paths(g, from, to, limit: 3)`, cheapest first |
| Reach nodes | `walk(g, from)`, `reachable(g, from, to)`, `distances(g, from)`, `components(g)` |
| Order jobs | `order(g)`, or `topologicalOrder(g)` for `null` when a loop is in the way |
| Find the critical path | `path(g, from, to, longest)` |
| Find loops | `cycles(g, limit: 10)` |
| Join everything for least | `tree(g)`, or `tree(g, most)` for the most costly edges |
| Find the middle | `middle(g)`, `middle(g, total)`, `middle(g, between)` |
| Read nodes and edges | `g.nodes`, `edges(g)`, `edge(g, from, to)`, `neighbours(g, of)` |
| Change a graph | `add`, `connect`, `disconnect`, `without`, `only`, `reverse` |
| Draw it | `text(g, mermaid)`, `text(g, dot)`, or `text(g)` for a graph block |

Every call also works as a method: `g->path("London", "Bath")`.

## Graph blocks

Each line is a node or an edge. A block uses `--` for two-way edges or `->` for one-way edges, not both.

| Line | Meaning |
| --- | --- |
| `Whitby` | A node with no edges |
| `London -- Oxford` | An edge that costs 1 |
| `London -- Oxford (57)` | An edge that costs 57 |
| `London -- Oxford (57): toll, lanes 3, by 'the A40'` | An edge that also carries `toll: true`, `lanes: 3` and `by: "the A40"` |
| `London -- Oxford: not toll` | `toll: false`. A flag that any edge names is `false` on the edges that leave it out |
| `// roads in 2026` | A comment |

- A name with spaces, brackets, quotes, `//` or an operator needs single or double quotes. Inside quotes a backslash keeps the next character and `\n` is a line break.
- A number without quotes is a number: `1`, `1.0` and `'1'` are three nodes.
- A repeated edge replaces the earlier one and keeps its place.
- A fence with the import alias calls `graph.docblock(text)`, which you can call yourself. The text is read as data. Malformed text is a `GraphError` with its `line`.

## Your own records

`fromRecords` builds a graph from records with the fields `from` and `to`. Their type carries through every call, so `kscript check` and the editor know the fields of an edge.

```kscript
import "kscript/graph" as graph

struct Road { from: string, to: string, distance: int, toll: bool }

let listed: list<Road> = [
    {from: "London", to: "Oxford", distance: 57, toll: true},
    {from: "Oxford", to: "Bath", distance: 70, toll: false},
    {from: "London", to: "Bath", distance: 180, toll: false}
]
let roads: graph.Graph<string, Road> = graph.fromRecords(listed)
let route = graph.path(roads, "London", "Bath", by: .distance) ?? throw "No route"
for road in route.edges { echo "{road.from} to {road.to}: {road.distance}" }
echo graph.path(roads, "London", "Bath", by: .distance, where: fn(road) => not road.toll)?.cost // 180
```

| Build from | Call |
| --- | --- |
| Rows | `fromEdges(rows)` with `[node]`, `[from, to]`, `[from, to, 57]`, `[from, to, {distance: 57, toll: true}]` or `[from, [to, ...]]` |
| Records | `fromRecords(records)`. Pass `nodes: names` for nodes without edges, or to type the nodes |
| A grid | `fromGrid(grid, open: ".")`, shown below |

All of them build two-way graphs. Pass `directed` to `fromEdges` and `fromRecords` for one-way edges. A node is text, a number, a boolean or a record. Two records with the same fields are the same node.

A variable needs no type. Written out, the first type is that of the nodes and the second that of the edges.

| Graph from | Type |
| --- | --- |
| Rows or a block | `graph.Graph<any, map>` |
| Records | `graph.Graph<any, Road>`, or `graph.Graph<string, Road>` on a variable to check the nodes too |
| A grid | `graph.Graph<graph.Cell, map>` |

To type a block, read its edges as records: `let listed: list<Road> = graph.edges(graph.docblock(text))`.

## Routes

A route has `nodes`, `edges`, `steps` and `cost`. No route is `null`, and a node reaches itself in 0 steps.

| Option of `path` | Effect | Also in |
| --- | --- | --- |
| `by: .distance` | The cost of an edge, instead of its `weight` or 1 | `paths`, `distances`, `tree`, `middle` |
| `where: fn(road) => not road.toll` | Use only these edges | `paths`, `distances`, `walk`, `middle` |
| `fewest` | Count edges, whatever they cost | `paths` |
| `avoid: ["Oxford"]` | Leave nodes out | `paths` |
| `within: 200` | Give up on routes that cost more | `paths`, `distances` |
| `via: ["Reading"]` | Pass through these nodes in order | |
| `longest` | The most costly route of a one-way graph without loops | |
| `guess: fn(node) => ...` | A cost left that is never too high, to search a large map faster | |

`by` and `where` get the edge as it is read from the end you travel from. Costs may be below zero. A loop that costs less than nothing has no cheapest route, and the error names it.

When routes, trees or orders tie, the node added first wins, so a program gives the same answer each time it runs. `middle` gives all ties.

## Change and draw

A graph does not change in place. Each call returns a new graph, and on a line of its own it updates the `var` it is called on.

```kscript
import "kscript/graph" as graph

var net = graph.fromEdges([["web", "api"], ["api", "database"]], directed)
net->connect("api", "cache", {timeout: 5})
net->disconnect("api", "database")
echo graph.edges(net)->map(.to) // [api, cache]
echo net->without(["cache"]).nodes // [web, api, database]
echo graph.text(net)
echo graph.text(net, mermaid)
```

| Call | Result |
| --- | --- |
| `add(g, node)` | One more node |
| `connect(g, from, to, value)` | An edge, with a weight or named values. Nodes that are new are added |
| `extend(g, rows)` | Many edges at once, from rows or records. Much faster than `connect` in a loop |
| `disconnect(g, from, to)` | Without that edge |
| `without(g, nodes)`, `only(g, nodes)` | Without these nodes, or with no others |
| `reverse(g)` | One-way edges turned round |

`text` escapes names and values for the format it writes, so data cannot change a diagram. `docblock` reads back what `text(g)` writes.

## Grids

```kscript
import "kscript/graph" as graph

let maze = graph.fromGrid([
    "..#.",
    ".#..",
    "...."
], open: ".")
let route = graph.path(maze, graph.cell(0, 0), graph.cell(0, 3)) ?? throw "No route"
echo route.steps // 7
for cell in route.nodes { echo "{cell.row}, {cell.column}" }
```

`fromGrid` takes lines of text or lists of values. `open` is the value to stand on, or a list of them. Pass `diagonal` to join corners, and `by: fn(from, to) => ...` for what a move costs.

## Errors

Bad input and questions with no answer throw `graph.GraphError`.

| Field | Holds |
| --- | --- |
| `line` | The line of a block, or the row of a list, from 1 |
| `node`, `closest` | The node the error is about, and the closest name when it is unknown: `Unknown node 'Londn'. Did you mean 'London'?` |
| `loop` | The loop that stops an order or a route, such as `[a, b, a]` |

## Size

The library sets no limit of its own. KScript limits one list to 10,000 items, one value to 1 MiB of text and one run to 50,000,000 steps.

| Graph | Fits |
| --- | --- |
| Nodes | 10,000 |
| Weighted edges between 10,000 nodes with short names | 80,000 one-way |
| Edges with two named values | 20,000 |
| Records with four fields | 10,000 |
| Open grid | 100 by 100, or 90 by 90 with corners and costs |

| With 10,000 nodes and 40,000 weighted edges | Steps |
| --- | --- |
| Build from rows | 15 million |
| Read from a block of 770 KB | 24 million |
| Cheapest route across | 2.5 million |
| Dependency order | 3.3 million |

- A list holds 10,000 rows, so build a larger graph from the first list and add the rest with `extend`.
- `edges(g)` returns one list. Above 10,000 edges, read them by node with `edges(g, from: node)`.
- `neighbours(g, of, incoming)` and `edges(g, to: node)` read every edge of a one-way graph. To ask often, ask `reverse(g)` for `neighbours` instead.
- `paths` and `cycles` can have more answers than anyone wants, so give a `limit`.
- `middle` with `total` or `between` searches from every node. On an open grid of 484 cells `total` takes 26 million steps, and `between` needs a higher `--steps`.

## Checks

Run both from the repository root. The [locked application tests](../../tests/graph.py) compile standalone executables and need Rust and a native linker.

```sh
kscript test libraries/kscript-graph
python3 -B tests/graph.py /path/to/kscript
```
