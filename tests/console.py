"""Run with python3 -B tests/console.py /path/to/kscript."""

import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = ROOT / "libraries"
IMPORT = 'import "kscript/console" as console\nimport "kscript/io" as io\n'
STEPS = """let sum = console.step("Add", fn() => 1 + 2)
fn say() { echo "inside" }
console.step("Say", fn() => say())
echo sum
console.step("Break \\u{1b}[31m", fn(): int => throw Type "no")
echo "not reached"
"""
WRITES = 'console.step("Save", fn() => io.writeText("made.txt", "yes"))\necho io.readText("made.txt")\n'


def project(app, source, **rights):
    """An application with the package and what it needs."""
    dependencies, pending = {}, ["console", "io"]
    while pending:
        slug = pending.pop()
        if f"kscript/{slug}" in dependencies:
            continue
        folder = LIBRARIES / f"kscript-{slug}"
        shutil.copytree(folder, app / folder.name, dirs_exist_ok=True)
        dependencies[f"kscript/{slug}"] = {"path": folder.name}
        manifest = json.loads((folder / "kscript.json").read_text(encoding="utf-8"))
        pending += [name.split("/")[1] for name in manifest["dependencies"]]
    dependencies["kscript/console"].update(rights)
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}), encoding="utf-8")
    (app / "main.kscript").write_text(IMPORT + source, encoding="utf-8")


def call(app, *command, **options):
    return subprocess.run(command, cwd=app, capture_output=True, text=True, encoding="utf-8", timeout=300, **options)


def commands(kscript, app):
    """The script on the VM and as a program of its own."""
    locked = call(app, kscript, "lock", "main.kscript")
    assert locked.returncode == 0, locked.stdout
    program = app / ("app" + (".exe" if os.name == "nt" else ""))
    built = call(app, kscript, "build", "main.kscript", "--out", program)
    assert built.returncode == 0, built.stdout
    return [[kscript, "main.kscript"], [str(program)]]


def steps(kscript):
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, STEPS)
        for command in commands(kscript, app):
            done = call(app, *command)
            # The failure of a step is the failure of the script.
            assert done.returncode != 0, done
            lines = done.stdout.splitlines()
            said = [re.sub(r"\d+ms|\d+\.\ds", "T", line) for line in lines]
            assert said[:5] == ["DONE Add (T)", "inside", "DONE Say (T)", "3", "FAIL Break [31m (T)"], done
            assert "not reached" not in done.stdout and "\x1b" not in done.stdout, done


PROGRESS = """for done in [0, 1, 2] { console.progress(done, 2, "Copy \\u{1b}[31m\\n") }
console.progress(5, 0)
console.progress(2, 2, "x"->repeat(500))
"""


def progress(kscript):
    """Without a terminal only a finished bar is written, and it stays on one line."""
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, PROGRESS)
        for command in commands(kscript, app):
            done = call(app, *command)
            assert done.returncode == 0, done
            lines = done.stdout.splitlines()
            assert len(lines) == 3 and "\x1b" not in done.stdout, done
            assert lines[0].startswith("Copy [31m") and lines[0].endswith("100% (2/2)"), done
            assert lines[1].startswith("[#") and lines[1].endswith("100%"), done
            assert len(lines[2]) < 80 and lines[2].endswith("100% (2/2)"), done


def drawn(kscript):
    """At a terminal the bar is drawn again in place, and the last one stays."""
    import pty

    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, "console.progress(1, 2)\nconsole.progress(2, 2)\n")
        for command in commands(kscript, app):
            main, side = pty.openpty()
            env = {**os.environ, "TERM": "xterm"}
            child = subprocess.Popen(command, cwd=app, env=env, stdin=side, stdout=side, stderr=side)
            shown = b""
            while child.poll() is None or select.select([main], [], [], 0.1)[0]:
                if select.select([main], [], [], 0.05)[0]:
                    shown += os.read(main, 65536)
            os.close(main)
            os.close(side)
            text = shown.decode()
            assert child.returncode == 0, text
            half = "\x1b[2K[##########          ] 50% (1/2)\x1b[1A\r\n"
            full = "\x1b[2K[####################] 100% (2/2)\r\n"
            assert text == half + full, repr(text)


def rights(kscript):
    """A step that uses a right needs `handlers`, as any function a library calls."""
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, WRITES)
        refused = call(app, kscript, "lock", "main.kscript")
        assert refused.returncode, refused.stdout
        assert json.loads(refused.stdout)["diagnostics"][0]["code"] == "KS_GRANT", refused.stdout
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, WRITES, handlers=True)
        assert call(app, kscript, "lock", "main.kscript").returncode == 0
        done = call(app, kscript, "main.kscript", "--read", ".", "--write", ".")
        assert done.returncode == 0 and "DONE Save" in done.stdout and done.stdout.endswith("yes\n"), done


def cases(kscript):
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, "")
        shutil.copy(ROOT / "tests/console.test.kscript", app / "main.test.kscript")
        (app / "main.kscript").unlink()
        locked = call(app, kscript, "lock", "--tests")
        assert locked.returncode == 0, locked.stdout
        done = call(app, kscript, "test", "main.test.kscript")
        assert done.returncode == 0, done.stdout


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    cases(kscript)
    steps(kscript)
    rights(kscript)
    progress(kscript)
    if os.name != "nt":
        drawn(kscript)
    print("console ok")


if __name__ == "__main__":
    main()
