"""Run with python3 -B tests/graph.py /path/to/kscript."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-graph"
IMPORT = 'import "kscript/graph" as graph\n'
VALID = r"""
let roads: graph.Graph<any, map> = ```graph
London -- Oxford (57): toll, lanes 3
Oxford -- Bath (70)
London -- Reading (40)
Reading -- Bath (73)
'// {assert(false)}'
```
let route = graph.path(roads, from: "London", to: "Bath") ?? throw "No route"
assert(route.nodes == ["London", "Reading", "Bath"])
assert(route.cost == 113 and route.steps == 2)
assert(graph.edge(roads, "Oxford", "London")?.lanes == 3 and graph.edge(roads, "Bath", "Reading")?.toll == false)
assert(graph.path(roads, "Bath", "London", avoid: ["Reading"])?.cost == 127)
assert(graph.components(roads)[1] == ['// {assert(false)}'])
echo route.nodes->join(" -> ")
echo route.cost
let jobs = ```graph
install -> test
install -> lint
test -> deploy
lint -> deploy
```
assert(graph.order(jobs) == ["install", "test", "lint", "deploy"])
assert(graph.reachable(jobs, "install", "deploy"))
assert(not graph.reachable(jobs, "deploy", "install"))
assert(graph.components(jobs, strong).length == 4)
let loop = graph.docblock("1->2 (0)\n2->1\n2->3 (1.5)")
assert(graph.topologicalOrder(loop) == null)
assert(graph.components(loop, strong) == [[1, 2], [3]])
assert(graph.path(loop, 1, 3)?.cost == 1.5)
assert(graph.docblock("//" + "x"->repeat(20000)).nodes == [])
struct Road { from: string, to: string, distance: int, toll: bool }
let listed: list<Road> = [
    {from: "a", to: "b", distance: 3, toll: true}, {from: "b", to: "c", distance: 4, toll: false}, {from: "a", to: "c", distance: 9, toll: false}
]
let typed: graph.Graph<any, Road> = graph.fromRecords(listed, directed)
let way: graph.Route<any, Road> = graph.path(typed, "a", "c", by: .distance) ?? throw "No route"
for road in way.edges { assert(road.distance < 5) }
assert(way.cost == 7 and typed->path("a", "c", by: .distance, where: fn(road) => not road.toll)?.cost == 9)
assert(graph.docblock(graph.text(roads)).nodes == roads.nodes)
// The size a graph is made for: 10,000 nodes and 40,000 edges.
fn edges(step: int): list => (0..10000)->map(fn(i) => ["n{i}", "n{(i + step) % 10000}", i % 7 + 1])
var large = graph.fromEdges(edges(1), directed)
for step in [7, 131, 977] { large->extend(edges(step)) }
assert(large.nodes.length == 10000 and graph.path(large, "n0", "n5555")?.cost == 32)
let chain = graph.fromEdges((0..9999)->map(fn(i) => [i, i + 1]), directed)
assert(graph.path(chain, 0, 9999)?.steps == 9999)
assert(graph.order(chain) == (0..10000))
assert(graph.components(chain, strong).length == 10000)
"""
EXPECTED = "London -> Reading -> Bath\n113"
INVALID = [
    "a -- b\nb -> c", "a -> b\nb -- c", "a <-> b", "a ->", "-> b",
    "a -> b -> c", "a -> b extra", "a -- // b", "a -> ''", "a -> 'unterminated",
    'a -> "unclosed\\', "a -- b ()", "a -- b (1", "a -- b (1) (2)",
    "a -- b: ", "a -- b: 3", "a -- b: from 1", "a -- b: x, x", "a -- b: x (3)", "a: x", "a -- b (99999999999999999999)", "a -- b (NaN)", "a -- b (inf)", "a -- b (assert(false))",
    "a -- b (1, 2)", "a -- b (2) junk", "a -- b\x00",
]
BAD_CALLS = [
    r'graph.order(graph.docblock("a->b\nb->a"))',
    'graph.order(graph.docblock("a--b"))',
    'graph.path(graph.docblock("a--b"), "a", "unknown")',
    """graph.distances(graph.docblock("1--'1'"), 1)""",
    'graph.fromEdges([true])', 'graph.fromEdges([[]])',
    'graph.fromEdges([[null, "b"]])', 'graph.fromEdges([[1, 2, "3"]])',
    'graph.fromEdges([[1, 2, 3, 4]])', 'graph.fromEdges([[1, 2, {to: 3}]])',
    'graph.fromRecords([{from: 1}])', 'graph.fromGrid([1])', 'graph.text(graph.fromEdges([[true, 1]]))',
    'graph.path(graph.fromEdges([[1, 2, -3]]), 1, 2)', 'graph.path(graph.fromEdges([[1, 2]]), 1, 2, longest)',
    'graph.paths(graph.fromEdges([[1, 2]]), 1, 2, limit: 0)', 'graph.tree(graph.fromEdges([[1, 2]], directed))',
    'graph.middle(graph.fromEdges([[1], [2]]))',
]
# A record's fields are checked before the program runs, wherever the graph hands them on.
TYPED = """struct Road {{ from: string, to: string, distance: int }}
let listed: list<Road> = [{{from: "a", to: "b", distance: 3}}]
let roads = graph.fromRecords(listed)
{}"""


def check(kscript, root):
    app = root / "app"
    package = shutil.copytree(PACKAGE, app / PACKAGE.name)
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/graph": {"path": package.name}}}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    entry = app / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def probe(script):
        entry.write_text(IMPORT + script + "\n", encoding="utf-8", newline="\n")

    def cli(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        proc = subprocess.run([kscript, command, entry.name, *args, *flags],
                              cwd=app, env=env, capture_output=True, timeout=120)
        assert (proc.returncode == 0) == (error is None), (command, proc, entry.read_text())
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (entry.read_text(), doc)
        else:
            return doc["result"]

    def native(name, invalid=False):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", exe)
        proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)
        if invalid:
            assert proc.returncode and b"KS_THROW" in proc.stderr, proc
        else:
            assert proc.returncode == 0 and proc.stdout.decode() == EXPECTED + "\n", proc

    probe(VALID)
    cli("lock")
    dependency = cli("tree", "--why", "kscript/graph")
    assert dependency["origin"] == "local" and dependency["effectiveGrants"] == [], dependency
    cli("check")
    assert cli("run")["output"] == EXPECTED
    native("valid")

    malformed = ["```graph\n" + source + "\n```" for source in INVALID]
    for name, group in (("mixed", malformed), ("cycle", BAD_CALLS)):
        for index, call in enumerate(group):
            probe("echo " + call)
            cli("check")
            cli("run", error="KS_THROW")
            if index == 0:
                native(name, invalid=True)

    for script, error in (
        ("echo graph.order({directed: true, nodes: []})", "KS_FIELD"),
        ("echo graph.order({directed: true, nodes: [], index: {}})", "KS_PRIVATE"),
        ("echo graph.docblock('a')->set('nodes', [])", "KS_PRIVATE"),
        (TYPED.format('echo graph.path(roads, "a", "b", by: .distanc)'), "KS_FIELD"),
        (TYPED.format('echo graph.edges(roads, where: fn(road) => road.toll)'), "KS_FIELD"),
        (TYPED.format('for road in graph.edges(roads) { echo road.distanc }'), "KS_FIELD"),
        (TYPED.format('let net: graph.Graph<string, Road> = roads'), "KS_TYPE"),
        ("let net: graph.Graph = graph.docblock('a')", "KS_TYPE"),
        (TYPED.format('echo graph.edge(roads, "a", "b")?.distanc'), "KS_FIELD"),
        ("echo graph.docblock(42)", "KS_TYPE"),
        ("let text: string = ```graph\na--b\n```", "KS_TYPE"),
        ('echo graph.join({}, [])', "KS_PRIVATE"),
        ('echo hostRead("secret")', "KS_CALL"),
    ):
        probe(script)
        cli("check", error=error)
    probe("echo graph.docblock('a')")
    with (package / "src" / "index.kscript").open("a", encoding="utf-8") as source:
        source.write("\n// changed after lock\n")
    cli("run", error="KS_LOCK_DRIFT")
    print("Locked graph app, a 10,000-node chain and 40,000 edges passed on VM and standalone without grants. "
          f"Rejected {len(INVALID) + len(BAD_CALLS)} invalid cases on VM, two also on standalone.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
