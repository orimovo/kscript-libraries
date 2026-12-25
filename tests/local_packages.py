"""Packages of this tree for a test application.

A package that waits for a later KScript is refused by an earlier one, and
tests/readme_examples.py checks that. The compiler that the tests use can
already have what the package needs, so the copies here have no range.
"""

import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = ROOT / "libraries"


def drop_range(path):
    spec = json.loads(path.read_text(encoding="utf-8"))
    if spec.pop("kscript", None):
        path.write_text(json.dumps(spec), encoding="utf-8")
    return spec


HOST = {"routes": {"listen": True}, "client": {"service": True}, "mail": {"service": True}, "ai": {"service": True}}


def application(app, names, sources):
    """An application with these packages, those they need, and its own files."""
    app.mkdir(parents=True)
    found, waiting = {}, list(names)
    while waiting:
        name = waiting.pop()
        if name in found:
            continue
        folder = f"kscript-{name}"
        shutil.copytree(LIBRARIES / folder, app / folder)
        spec = drop_range(app / folder / "kscript.json")
        found[name] = {"path": folder, **HOST.get(name, {})}
        waiting += [other.partition("/")[2] for other in spec["dependencies"]]
    manifest = {"schemaVersion": 1, "dependencies": {f"kscript/{name}": value for name, value in found.items()}}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    for name, text in sources.items():
        (app / name).write_text(text, encoding="utf-8", newline="\n")
    return app
