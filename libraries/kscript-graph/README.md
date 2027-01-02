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

`for node in g` goes over the nodes in the order they were added, and `g->contains(node)` asks whether the graph has one.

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
- Only flags have a value on every edge. When some edges leave out another value, ask with `edge->get("lanes") ?? 1`.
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
| Records | `fromRecords(records)`. Pass `nodes: names` for nodes without edges, or to type the nodes. A field named `weight` must hold a number |
| A grid | `fromGrid(grid, open: ".")`, shown below |

All of them build two-way graphs. Pass `directed` to `fromEdges` and `fromRecords` for one-way edges. A node is text, a number, a boolean or a record. Two records with the same fields are the same node, and a record as text, such as a key of `distances`, lists its fields by name.

A variable needs no type. Written out, the first type is that of the nodes and the second that of the edges.

| Graph from | Type |
| --- | --- |
| Rows or a block | `graph.Graph<any, map>` |
| Records | `graph.Graph<any, Road>`, or `graph.Graph<string, Road>` on a variable to check the nodes too |
| A grid | `graph.Graph<graph.Cell, map>` |

To type a block, read its edges as records: `let listed: list<Road> = graph.edges(graph.docblock(text))`.

## Typed blocks

A block given to a typed graph is checked and converted: `let roads: graph.Graph<City, Road> = ` followed by a `graph` block. `kscript check` reports a node or edge that does not fit on its line, and an editor completes node names and edge value names. Nodes and edges get the checks a parsed value gets, so every field of `Road` is written on every edge and text never becomes a number. A number in brackets needs a field `weight` in `Road`.

This needs a KScript release newer than 0.19.0. That and older releases report that `Graph<any, map>` is not the typed graph; use `fromRecords` there.

`kscript check` of a KScript release newer than 0.19.0 also reports, with the line, a block that mixes `--` and `->`, a weight bracket left open, an edge with one end and another arrow. It does not look at the values after `:`.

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

`by` and `where` get the edge as it is read from the end you travel from. Costs may be below zero. When a loop on the way costs less than nothing there is no cheapest route, and the error names the loop.

Ties always go the same way, by the order the nodes were added, so a program gives the same answer each time it runs. The first of `paths` is the route that `path` gives. `middle` gives all ties.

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

`text` escapes names and values for the format it writes, so data cannot change a diagram. `docblock` reads back what `text(g)` writes, with the nodes and edges in the same order.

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

## Drawings

```kscript
import "kscript/graph" as graph

let office = graph.fromDrawing(```text
Hall --- Kitchen
 |          |
Study ---- 'Back door'
```)
echo graph.edges(office).length // 4
```

Names are joined by straight lines of `-`, `|`, `/` and `\`, which may cross at a `+`. An arrow head, `>`, `<`, `^` or `v`, makes the graph one-way, and then every line needs one. A name ends at a space or a line character, so write `'New-York'` in quotes. A name written twice is one node. Each character is one column, so use spaces and not tabs.

## Places and patterns

`layout(g)` gives each node of a grid-shaped graph a cell, `{node, x, y}`, so that each edge joins two cells side by side. Fix some of them with `pins`. For a graph of any shape, `layout(g, drawing: text)` takes the places from a drawing.

`matches(g, pattern)` finds every group of nodes joined as the pattern is, as `{patternNode: node}`:

```kscript
import "kscript/graph" as graph

let friends = graph.fromEdges([["Ada", "Bo"], ["Bo", "Cy"], ["Cy", "Ada"], ["Cy", "Di"]])
echo graph.matches(friends, graph.fromEdges([["x", "y"], ["y", "z"], ["z", "x"]])) // [{x: Ada, y: Bo, z: Cy}]
```

A group of nodes comes once. The graph may have more edges than the pattern. `limit` is 100 unless you say otherwise, and at most 1,000.

## Pictures

`svg(g)` draws the graph as SVG text in the colour of the text around it. Names are escaped. On a page write `view.unsafeRaw(graph.svg(g))`, and for a file `io.writeText("plan.svg", graph.svg(g))`. Pass `at: graph.layout(g)` to place the nodes yourself.

## JSON

```kscript
import "kscript/graph" as graph

let roads = graph.fromEdges([["Bath", "Bristol", 19]])
let saved = roads->toJson()
echo saved                                // {"directed":false,"nodes":["Bath","Bristol"],"edges":[{"from":"Bath","to":"Bristol","weight":19}]}
echo graph.fromJson(saved) == roads       // true
```

`toJson` writes every node and edge, and each node keeps its neighbours in the order it had them. `graph.fromJson` reads the text back as a graph of maps. For a graph of your own records, pass the parsed lists to `fromRecords`. A node or an edge that is wrong or written twice is a `GraphError` whose `line` counts it, from 1. At most 10,000 edges are written.

The graph that comes back has the same nodes, edges and neighbours. After an edge or a named value was removed or replaced, `==` can still tell the two apart, so compare `nodes` and `edges(g)`.

⚠️ Call `toJson` on a value typed as a graph. A graph held as `any`, or inside a map or a list, is written as its own fields without its edges, and `fromJson` refuses that text.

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
| Nodes with names of up to 30 characters | 10,000 |
| Weighted edges between 10,000 nodes with short names | 80,000 one-way or 40,000 two-way |
| Edges with two named values between them | 20,000 one-way or 15,000 two-way |
| Records with four fields | 10,000 |
| Open grid | 100 by 100, or 90 by 90 with corners and costs |
| `fromDrawing` | 20,000 characters, 200 lines, 200 names, 2,000 lines between them |
| `layout` without a drawing | 500 nodes |
| `svg` | 200 nodes and 1,000 edges |
| `matches` | 5,000 nodes, a pattern of 20, 100,000 tries and an answer of 500,000 bytes |

| With 10,000 nodes and 40,000 weighted edges | Steps |
| --- | --- |
| Build from rows | 16 million |
| Read from a block of 770 KB | 24 million |
| Cheapest route across | 4 million |
| Dependency order | 3.5 million |

- A list holds 10,000 rows, so build a larger graph from the first list and add the rest with `extend`.
- `edges(g)` returns one list. Above 10,000 edges, read them by node with `edges(g, from: node)`.
- `neighbours(g, of, incoming)` and `edges(g, to: node)` read every edge of a one-way graph. To ask often, ask `reverse(g)` for `neighbours` instead.
- `paths` and `cycles` can have more answers than anyone wants, so give a `limit`. More than 10,000 is an error without one.
- `middle` with `total` or `between` searches from every node. On an open grid of 484 cells `total` takes 32 million steps, and `between` needs a higher `--steps`.

## Moving from 0.1

| 0.1 | Now |
| --- | --- |
| `graph.Graph` as a type | `graph.Graph<any, map>` |
| `g.edges` in the order added | `graph.edges(g)`, by the node each edge leaves. A two-way edge is read from the node added first |
| `neighbours(g, of, incoming)` in the order of the edges | In the order of the nodes |
| `order(g)` took jobs as they became ready | Of the jobs that are ready, the one added first |
| Costs below zero were refused | They are costs like any other |
| At most 512 nodes, 1,024 edges and 8,192 characters | The sizes above |

## Checks

Run both from the repository root. The [locked application tests](../../tests/graph.py) compile standalone executables and need Rust and a native linker.

```sh
kscript test libraries/kscript-graph
python3 -B tests/graph.py /path/to/kscript
```
