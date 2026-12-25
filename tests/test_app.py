"""kscript/test-app: a test asks the app of its project, and kscript/test shows both values of a failed check.

Run with python3 -B tests/test_app.py /path/to/kscript. Opens no port.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from compiler_range import satisfies  # noqa: E402

LIBRARIES = ROOT / "libraries"
EDGE = '''import "kscript/test" as test
import "kscript/test-app" as app

fn testReply() {
    let reply = app.get("/people", headers: {"Accept": "text/html", "X-Note": 7})
    test.contains(reply->header("Content-Type") ?? "none", "application/json")
    test.equal(reply->header("nothing"), null)
    test.equal(reply.bytes->utf8Text(), reply.body)
}
fn testAnswers() {
    test.equal(app.post("/people", "tea").status, 422)
    test.equal(app.delete("/people").status, 405)
    test.equal(app.request("HEAD", "/people").body, "")
}
fn testValues() { test.equal(app.get("/people").status, 500) }
fn badLine() { app.get("/people", headers: {"X-Note": "a\\r\\nHost: other"}) }
fn testHeaderLine() { badLine() }
fn testHeaderName() { app.get("/people", headers: {"X Note": "a"}) }
fn testPathLine() { app.get("/people HTTP/1.1\\r\\nX: y") }
fn testPath() { app.get("people") }
fn testMethod() { app.request("GET /people", "/") }
fn testTwoBodies() { app.post("/people", "tea", json: {a: 1}) }
'''
REFUSED = {"testHeaderLine", "testHeaderName", "testPathLine", "testPath", "testMethod", "testTwoBodies"}


def project(root):
    """The example of the guide, with its packages."""
    root.mkdir()
    code = re.findall(r"^```kscript\n(.*?)^```$", (LIBRARIES / "kscript-test-app/README.md").read_text(encoding="utf-8"),
                      re.M | re.S)
    assert len(code) == 2, code
    deps, pending = {}, re.findall(r'^import "([^"]+)"', "".join(code), re.M)
    while pending:
        name = pending.pop()
        if name in deps:
            continue
        folder = LIBRARIES / name.replace("/", "-")
        shutil.copytree(folder, root / folder.name)
        deps[name] = {"path": folder.name}
        pending.extend(json.loads((folder / "kscript.json").read_text(encoding="utf-8"))["dependencies"])
    deps["kscript/routes"]["listen"] = True
    manifest = {"schemaVersion": 1, "main": "main.kscript", "dependencies": deps}
    (root / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "main.kscript").write_text(code[0], encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests/people.test.kscript").write_text(code[1], encoding="utf-8")
    (root / "tests/edge.test.kscript").write_text(EDGE, encoding="utf-8")


def check(kscript, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root.parent / "home"))
    env.pop("KSCRIPT_ENV", None)

    def cli(*args):
        proc = subprocess.run([kscript, *args], cwd=root, env=env, capture_output=True, timeout=120)
        return json.loads(proc.stdout)

    def cases(path):
        return {c["name"]: c for c in cli("test", path, "--locked", "--json")["result"]["cases"]}

    for args in (["lock", "--env", "dev"], ["lock", "--tests"]):
        reply = cli(*args)
        assert not reply.get("diagnostics"), (args, reply)
    guide = cases("tests/people.test.kscript")
    assert len(guide) == 3 and all(c["passed"] for c in guide.values()), guide
    edge = cases("tests/edge.test.kscript")
    failed = {name for name, case in edge.items() if not case["passed"]}
    assert failed == REFUSED | {"testValues"}, edge
    for name in REFUSED:
        # Refused before the app was asked.
        assert edge[name]["diagnostic"]["code"] == "KS_THROW" and not edge[name].get("requests"), edge[name]
    values = edge["testValues"]["diagnostic"]
    assert (values["expected"], values["actual"]) == ("500", "200"), values
    print("A test asked the app of its project, and both values of a failed check were reported")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    cli_path = parser.parse_args().kscript.resolve(strict=True)
    version = json.loads(subprocess.check_output([cli_path, "context", "--json"]))["result"]["version"]
    needed = json.loads((LIBRARIES / "kscript-test-app/kscript.json").read_text(encoding="utf-8"))["kscript"]
    if not satisfies(version, needed):
        print(f"skipped: kscript/test-app needs kscript {needed}")
        raise SystemExit
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve() / "app"
        project(root)
        check(cli_path, root)
