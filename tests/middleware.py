"""Exercise route policies against the same checked graph in the VM and standalone."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
cli = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as work:
    app = Path(work)
    deps = {}
    for name in ("middleware", "http", "query", "router", "web"):
        package = f"kscript-{name}"
        shutil.copytree(ROOT / "libraries" / package, app / package)
        deps[f"kscript/{name}"] = {"path": package}
    (app / "kscript.json").write_text(json.dumps(dict(schemaVersion=1, dependencies=deps)), encoding="utf-8")
    source = app / "main.test.kscript"
    shutil.copyfile(ROOT / "tests/middleware.test.kscript", source)

    def run(*args, failure=None):
        p = subprocess.run(args, cwd=app, capture_output=True, timeout=90)
        if failure:
            assert p.returncode and failure in p.stdout + p.stderr, p
        else:
            assert p.returncode == 0, p
        return p.stdout

    run(cli, "lock", source)
    binary = app / "middleware.exe"
    assert json.loads(run(cli, "run", source, "--locked"))["result"]["output"] == "middleware passed"
    run(cli, "build", source, "--out", binary, "--locked")
    assert run(binary).strip() == b"middleware passed"
    original = source.read_text(encoding="utf-8")
    for invalid, expected in (
        ('guard(false, http.ok)', b'KS_REFINEMENT'),
        ('use(gate.block(), {allowed: false, failure: http.ok})', b'KS_REFINEMENT'),
        ('pipeline([gate.group([web.route(http.Method.GET, "/", "home")])], [' + ','.join(['gate.guard(true)'] * 65) + '])', b'KS_THROW'),
        ('pipeline([gate.group([' + ','.join(['web.route(http.Method.GET, "/", "home")'] * 257) + '])])', b'KS_THROW'),
        ('pipeline([gate.group([web.route(http.Method.GET, "/x", "same")]), '
        'gate.group([web.route(http.Method.POST, "/y", "same")], [gate.guard(false)])])', b'KS_THROW'),
    ):
        source.write_text(original + f"\nlet invalid = gate.{invalid}\n", encoding="utf-8")
        run(cli, "run", source, "--locked", failure=expected)
    for invalid, expected in (
        ("use(true)", b"KS_TYPE"),
        ("signedIn(true)", b"KS_SIGNATURE"),
    ):
        source.write_text(original + "\nlet bad = gate { " + invalid + " }\n", encoding="utf-8")
        run(cli, "check", source, "--locked", failure=expected)
    print("Verified public, guest, signed-in, ownership, rate and error middleware")
