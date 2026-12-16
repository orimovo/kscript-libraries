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
let roads: graph.Graph = ```graph
London -- Oxford (57)
Oxford -- Bath (70)
London -- Reading (40)
Reading -- Bath (73)
'// {assert(false)}'
```
let route = graph.path(roads, from: "London", to: "Bath") ?? {}
assert(route.nodes == ["London", "Reading", "Bath"])
assert(route.cost == 113 and route.steps == 2)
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
assert(graph.components(jobs, strong)->count() == 4)
let loop = graph.docblock("1->2 (0)\n2->1\n2->3 (1.5)")
assert(graph.topologicalOrder(loop) == null)
assert(graph.components(loop, strong) == [[1, 2], [3]])
assert(graph.path(loop, 1, 3)?.cost == 1.5)
assert(graph.docblock("//" + "x"->repeat(8190)).nodes == [])
var links = []
for i in 0..511 { links = links->push([i, i + 1]) }
let chain = graph.fromEdges(links, directed)
assert(graph.path(chain, 0, 511)?.steps == 511)
assert(graph.order(chain) == (0..512))
assert(graph.components(chain, strong)->count() == 512)
"""
EXPECTED = "London -> Reading -> Bath\n113"
INVALID = [
    "a -- b\nb -> c", "a -> b\nb -- c", "a <-> b", "a ->", "-> b",
    "a -> b -> c", "a -> b extra", "a -- // b", "a -> ''", "a -> 'unterminated",
    'a -> "unclosed\\', "a -- b ()", "a -- b (1", "a -- b (1) (2)",
    "a -- b (-1)", "a -- b (NaN)", "a -- b (inf)", "a -- b (assert(false))",
    "a -- b (1, 2)", "a -- b (2) junk", "a -- b\x00", "☀" * 257, "x" * 8193,
]
BAD_CALLS = [
    r'graph.order(graph.docblock("a->b\nb->a"))',
    'graph.order(graph.docblock("a--b"))',
    'graph.path(graph.docblock("a--b"), "a", "unknown")',
    """graph.distances(graph.docblock("1--'1'"), 1)""",
    'graph.fromEdges([true])', 'graph.fromEdges([[]])',
    'graph.fromEdges([[true, "b"]])', 'graph.fromEdges([[1, 2, "3"]])',
    'graph.fromEdges([[1, 2, -3]])', 'graph.fromEdges([[1, 2, 3, 4]])',
    'graph.fromEdges([[0, 1..513]])', 'graph.fromEdges([[0, 1..1026]])',
    'graph.path(graph.fromEdges([[1, 2]], directed)->set("edges", [{from: 1, to: 2, weight: -1}]), 1, 2)',
]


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
        ("echo graph.docblock(42)", "KS_TYPE"),
        ("let text: string = ```graph\na--b\n```", "KS_TYPE"),
        ('echo graph.slot({}, "a")', "KS_PRIVATE"),
        ('echo hostRead("secret")', "KS_CALL"),
    ):
        probe(script)
        cli("check", error=error)
    probe("echo graph.docblock('a')")
    with (package / "src" / "index.kscript").open("a", encoding="utf-8") as source:
        source.write("\n// changed after lock\n")
    cli("run", error="KS_LOCK_DRIFT")
    print("Locked graph app and 512-node chain passed on VM and standalone without grants. "
          f"Rejected {len(INVALID) + len(BAD_CALLS)} invalid cases on VM, two also on standalone.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
