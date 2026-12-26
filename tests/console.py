"""Run with python3 -B tests/console.py /path/to/kscript."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = ROOT / "libraries"
IMPORT = 'import "kscript/console" as console\n'
def project(app, source):
    """An application with the package and what it needs."""
    dependencies, pending = {}, ["console"]
    while pending:
        slug = pending.pop()
        if f"kscript/{slug}" in dependencies:
            continue
        folder = LIBRARIES / f"kscript-{slug}"
        shutil.copytree(folder, app / folder.name, dirs_exist_ok=True)
        dependencies[f"kscript/{slug}"] = {"path": folder.name}
        manifest = json.loads((folder / "kscript.json").read_text(encoding="utf-8"))
        pending += [name.split("/")[1] for name in manifest["dependencies"]]
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}), encoding="utf-8")
    (app / "main.kscript").write_text(IMPORT + source, encoding="utf-8")


def call(app, *command, **options):
    return subprocess.run(command, cwd=app, capture_output=True, text=True, encoding="utf-8", timeout=300, **options)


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
    print("console ok")


if __name__ == "__main__":
    main()
