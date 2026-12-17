"""F6 typed form and JSON input: 422 paths on the VM and standalone.

Run with python3 -B tests/typed_input.py /path/to/kscript (a compiler with F6).
"""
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
    for name in ("http", "query", "router", "web"):
        package = f"kscript-{name}"
        shutil.copytree(ROOT / "libraries" / package, app / package)
        deps[f"kscript/{name}"] = {"path": package}
    (app / "kscript.json").write_text(json.dumps(dict(schemaVersion=1, dependencies=deps)), encoding="utf-8")
    source = app / "main.test.kscript"
    shutil.copyfile(ROOT / "tests/typed-input.test.kscript", source)

    def run(*args, failure=None):
        p = subprocess.run(args, cwd=app, capture_output=True, timeout=90)
        if failure:
            assert p.returncode and failure in p.stdout + p.stderr, p
        else:
            assert p.returncode == 0, p
        return p.stdout

    run(cli, "lock", source)
    assert json.loads(run(cli, "run", source, "--locked"))["result"]["output"] == "typed input passed"
    binary = app / "typed-input.exe"
    run(cli, "build", source, "--out", binary, "--locked")
    assert run(binary).strip() == b"typed input passed"
    # Without a catch the same boundary stays fatal.
    original = source.read_text(encoding="utf-8")
    source.write_text(original.replace("let note: NewNote = data.values catch Type => return ctx->unprocessable(err)",
                                       "let note: NewNote = data.values"), encoding="utf-8")
    run(cli, "run", source, "--locked", failure=b"KS_REFINEMENT")
    print("Verified typed form and JSON input on the VM and standalone")
