"""Exercise kscript/router with python3 -B tests/router.py /path/to/kscript."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-router"
IMPORT = 'import "kscript/router" as router\n'
INVALID = [
    'echo router.table([router.route("GET", "/:x", "show"), router.route("GET", "/:y", "other")])',
    'echo router.table([router.route("GET", "/", "a"), router.route("GET", "/", "b")])',
    'echo router.table([router.route("TRACE", "/", "home")])',
    'echo router.table([router.route("GET", "/", "bad name")])',
    'echo router.table([router.route("GET", "/", "x"->repeat(65))])',
    'echo router.table([router.route("GET", "/a"->repeat(33), "long")])',
    'echo router.table([router.route("GET", "/" + "a"->repeat(2048), "long")])',
    'echo router.table(router.group("/:x", [router.route("GET", "/:x", "show")]))',
    'echo router.group("/../x", [])',
    'echo router.group("/api", [router.route("GET", "x", "bad")])',
    'echo router.table([router.route("GET", "/:x*", "a"), router.route("GET", "/:y*", "b")])',
    'echo router.table([{}])',
    'echo router.table([42])',
    'echo router.table(0..257)',
] + [
    f'echo router.table([router.route("GET", "{path}", "bad")])'
    for path in ("", "x", "/:", "/:0", "/:a-b", "/:a/:a", "/a:", "/a/", "//x",
                 "/.", "/..", "/%2f", "/x?y", "/#x", "/*", "/:" + "a" * 65,
                 "/:a*/x", "/:a*/:b*", "/:*", "/:a**", "/a*")
]


def check(kscript, root):
    package = shutil.copytree(PACKAGE, root / PACKAGE.name)
    entry = root / "main.test.kscript"
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/router": {"path": package.name}}}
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
    cases = (package / "src" / "router.test.kscript").read_text(encoding="utf-8")
    names = re.findall(r"^fn (test[A-Z]\w*)\(\)", cases, re.MULTILINE)
    assert names and cases.startswith('import "./index.kscript" as router\n')
    readme = (package / "README.md").read_text(encoding="utf-8")
    example = readme.split("```kscript\n", 1)[1].split("\n```", 1)[0]
    assert example.startswith(IMPORT)
    calls = "\n".join(name + "()" for name in names)
    probe(example[len(IMPORT):] + "\n" + cases.split("\n", 1)[1] + "\n" + calls + '\necho "passed"')
    cli("lock")
    graph = cli("tree", "--why", "kscript/router")
    assert graph["origin"] == "local" and graph["effectiveGrants"] == [], graph
    cli("check")
    assert cli("run")["output"] == "passed"
    native("positive", "passed")

    for index, source in enumerate(INVALID):
        probe(source)
        cli("check")
        cli("run", error="KS_THROW")
        if index == 0:
            native("ambiguous")

    for script, code in (
        ("echo router.table(42)", "KS_TYPE"),
        ('echo router.match({}, "GET", "/")', "KS_FIELD"),
        ('echo router.segments("/", false)', "KS_PRIVATE"),
        ('echo hostRead("secret")', "KS_CALL"),
    ):
        probe(script)
        cli("check", error=code)

    probe('echo router.table([])')
    with (package / "src" / "index.kscript").open("a", encoding="utf-8") as source:
        source.write("\n// modified after locking\n")
    cli("run", error="KS_LOCK_DRIFT")
    print(f"Router passed {len(names)} suites on locked VM and standalone, "
          f"{len(INVALID)} malformed inputs rejected on VM, one on standalone. "
          "Checked type, visibility, effect and lock failures.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
