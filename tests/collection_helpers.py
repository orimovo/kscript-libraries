"""Exercise kscript/collections with python3 -B tests/collection_helpers.py /path/to/kscript."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-collections"
IMPORT = 'import "kscript/collections" as collections\n'
INVALID = ['"a"->padStart(3, "")', "55296->fromCodePoint()", "1114112->fromCodePoint()", "(0 - 1)->bitAnd(1)",
           "[1]->combinations(-1)", "[1]->percentile(101)"]


def check(kscript, root):
    package = shutil.copytree(PACKAGE, root / PACKAGE.name)
    entry = root / "main.test.kscript"
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/collections": {"path": package.name}}}
    (root / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(root / "config"))

    def cli(command, *args, error=None):
        lock = [] if command == "lock" else ["--locked"]
        proc = subprocess.run([kscript, command, entry.name, *args, *lock], cwd=root,
                              env=env, capture_output=True, timeout=300)
        assert (proc.returncode == 0) == (error is None), (proc, entry.read_text(encoding="utf-8"))
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (entry.read_text(encoding="utf-8"), doc)
        else:
            return doc["result"]

    def probe(script):
        entry.write_text(IMPORT + script + "\n", encoding="utf-8", newline="\n")

    readme = (package / "README.md").read_text(encoding="utf-8")
    example = readme.split("````kscript\n", 1)[1].split("\n````", 1)[0]
    expected = ("6\n[1, 2, 3]\n0007\na%20b%26c\nhtml_parser\n[[1, 2], [1, 3], [2, 3]]\n[[a, b], [b, a]]\n"
                "{db: {host: a, size: 9}}\n25.0\n[0, 4, 16]")
    probe(example[len(IMPORT):])
    cli("lock")
    graph = cli("tree", "--why", "kscript/collections")
    assert graph["origin"] == "local" and graph["effectiveGrants"] == [], graph
    cli("check")
    assert cli("run")["output"] == expected
    exe = root / ("app.exe" if os.name == "nt" else "app")
    cli("build", "--out", exe)
    proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)
    assert proc.returncode == 0 and proc.stdout.decode() == expected + "\n", proc

    for source in INVALID:
        probe("echo " + source)
        cli("run", error="KS_THROW")
    probe('echo ' + INVALID[0] + ' catch CollectionError => "caught"')
    assert cli("run")["output"] == "caught"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        check(str(Path(sys.argv[1]).resolve()), Path(directory).resolve())
    print("kscript/collections: passed")
