"""Exercise kscript/mask with python3 -B tests/mask.py /path/to/kscript."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-mask"
IMPORT = 'import "kscript/mask" as mask\n'
INVALID = [
    "echo ```mask\n##\n#\n```",
    'echo mask.docblock("")',
    'echo mask.docblock("  \\n  ")',
    'echo mask.docblock("a\\tb")',
    'echo mask.docblock("ab\\ncd\\n\\nef")',
    'echo mask.docblock("a"->repeat(257))',
    'echo mask.docblock(" "->repeat(8192) + "a")',
    'echo mask.define("", "x")',
    'echo mask.define("Empty", ".", {".": mask.any()})',
    'echo mask.define("Multi", "xy", {xy: 1})',
    'echo mask.define("Unused", "x", {y: 1})',
    'echo mask.define("Unknown", "x", {x: {any: false}})',
    'echo mask.define("Null", "x", {x: null})',
    'echo mask.define("NoOptions", "x", {x: []})',
    'echo mask.capture([])',
    'echo mask.capture([{}])',
    'echo mask.find("x", {layout: "x"})',
    'echo mask.find("x", [])',
    'echo mask.find("x", [mask.docblock("x"), 1])',
    'echo mask.find("a", mask.docblock("a\\n\\nb"))',
    'echo mask.find("ab\\nc", mask.docblock("a"))',
    'echo mask.find([], mask.docblock("a"))',
    'echo mask.find([[]], mask.docblock("a"))',
    'echo mask.find([["a"], "b"], mask.docblock("a"))',
    'echo mask.find([1, null], mask.docblock("a"))',
    'echo mask.find("a"->repeat(4097), mask.docblock("a"))',
    'echo mask.find("a", mask.docblock("a"), blank: {})',
    'echo mask.find(["a"->repeat(257)], mask.docblock("a"))',
    'echo mask.find("x", [' + ", ".join(['mask.docblock("x")'] * 33) + "])",
    'echo mask.find("a", mask.run("Run", ""))',
    'echo mask.run("Run", "abc", symbol: " ")',
    'echo mask.find("a\\nb", mask.run("Run", "ab"), repeated)',
    'echo mask.find("a"->repeat(257), mask.run("Run", "a"), repeated)',
    'echo mask.find("a", mask.run("Run", "abc")->set("symbols", {}))',
]


def check(kscript, root):
    package = shutil.copytree(PACKAGE, root / PACKAGE.name)
    entry = root / "main.test.kscript"
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/mask": {"path": package.name}}}
    (root / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(root / "config"))

    def cli(command, *args, error=None):
        lock = [] if command == "lock" else ["--locked"]
        proc = subprocess.run([kscript, command, entry.name, *args, *lock], cwd=root,
                              env=env, capture_output=True, timeout=120)
        assert (proc.returncode == 0) == (error is None), (proc, entry.read_text(encoding="utf-8"))
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (entry.read_text(encoding="utf-8"), doc)
        else:
            return doc["result"]

    def probe(script):
        entry.write_text(IMPORT + script + "\n", encoding="utf-8", newline="\n")

    def native(name, output=None):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", exe)
        proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)
        if output is None:
            assert proc.returncode and b"KS_THROW" in proc.stderr, proc
        else:
            assert proc.returncode == 0 and proc.stdout.decode() == output + "\n", proc

    # Run the same assertions against a locked install and a standalone executable.
    cases = (package / "src" / "mask.test.kscript").read_text(encoding="utf-8")
    names = re.findall(r"^fn (test[A-Z]\w*)\(\)", cases, re.MULTILINE)
    assert names and cases.startswith('import "./index.kscript" as mask\n')
    readme = (package / "README.md").read_text(encoding="utf-8")
    example = readme.split("````kscript\n", 1)[1].split("\n````", 1)[0]
    assert example.startswith(IMPORT)
    calls = "\n".join(name + "()" for name in names)
    probe(example[len(IMPORT):] + "\n" + cases.split("\n", 1)[1] + "\n" + calls + '\necho "passed"')
    cli("lock")
    graph = cli("tree", "--why", "kscript/mask")
    assert graph["origin"] == "local" and graph["effectiveGrants"] == [], graph
    cli("check")
    # The README prints the matches before the test suite's success marker.
    expected = """2
[0, 2, 0, 2]
{x: o, y: x}
{column: 1, layer: 0, row: 0, symbol: x, value: o}
passed"""
    actual = cli("run")["output"]
    assert actual == expected, (actual, expected)
    native("positive", expected)

    for index, source in enumerate(INVALID):
        probe(source)
        cli("check")
        cli("run", error="KS_THROW")
        if index == 0:
            native("ragged")

    # A run describes a sequence. Rotation requires all fields of a drawing.
    probe('echo mask.rotate(mask.run("Run", "abc"))')
    cli("run", error="KS_FIELD")

    for script, code in (
        ("echo mask.docblock(42)", "KS_TYPE"),
        ("let wrong: string = ```mask\nx\n```", "KS_TYPE"),
        ('echo mask.grid("x")', "KS_PRIVATE"),
        ('echo hostRead("secret")', "KS_CALL"),
    ):
        probe(script)
        cli("check", error=code)

    probe('echo mask.docblock("x")')
    with (package / "src" / "index.kscript").open("a", encoding="utf-8") as source:
        source.write("\n// modified after locking\n")
    cli("run", error="KS_LOCK_DRIFT")
    print(f"Mask passed {len(names)} suites on locked VM and standalone, "
          f"{len(INVALID)} malformed inputs rejected on VM, one on standalone. "
          "Checked type, visibility, effect and lock failures.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
