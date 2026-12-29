"""Tests of packages that need the next KScript release.

Their tests are skipped on an older compiler. A branch of kscript-lang
understands them before its version number changes, so ask the compiler and not
its number. For the same reason no package here has a "kscript" range: the
catalogue would leave it out until after the release that should bring it.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from releases import packages

LIBRARY = """export interface Model { table: string }
export interface FieldType { name: string, nullable: bool, refinement: string?, default: any }
export fn block(name: string): Model => {table: name}
export fn field(self: Model, name: string, type: FieldType): Model => self
export fn where(self: Model, test: Self.Filter): Model => self
"""
PROGRAM = """import "./library.kscript" as model
model Book { id: int }
echo Book->where(.id > 1).table
"""


def understands(cli):
    """Whether this compiler has what the models of this tree use."""
    with tempfile.TemporaryDirectory() as tmp:
        for name, source in (("library.kscript", LIBRARY), ("main.kscript", PROGRAM)):
            (Path(tmp) / name).write_text(source, encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "check", "main.kscript"], cwd=tmp, capture_output=True).returncode == 0
    if not found:
        print("::warning title=Skipped test::Skipped: the models of this tree need the next KScript release")
    return found


PAIRS = """import "./library.kscript" as model
model Book { id: int, pages: int }
echo Book->where(.pages > .id).table
"""


def compares(cli):
    """Whether a condition of this compiler may name two fields."""
    with tempfile.TemporaryDirectory() as tmp:
        for name, source in (("library.kscript", LIBRARY), ("main.kscript", PAIRS)):
            (Path(tmp) / name).write_text(source, encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "check", "main.kscript"], cwd=tmp, capture_output=True).returncode == 0
    if not found:
        print("::warning title=Skipped test::Skipped: a condition on two fields needs the next KScript release")
    return found


WORKED = """import "./library.kscript" as model
model Book { id: int, title: string }
echo Book->where(.title->trim() == "a").table
"""


def works(cli):
    """Whether a condition of this compiler may work a side out."""
    with tempfile.TemporaryDirectory() as tmp:
        for name, source in (("library.kscript", LIBRARY), ("main.kscript", WORKED)):
            (Path(tmp) / name).write_text(source, encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "check", "main.kscript"], cwd=tmp, capture_output=True).returncode == 0
    if not found:
        print("::warning title=Skipped test::Skipped: a worked out side of a condition needs the next KScript release")
    return found


DIVIDED = """import "./library.kscript" as model
model Book { id: int, pages: int }
echo Book->where(.pages / 2 > 1.0).table
"""


def divides(cli):
    """Whether a condition of this compiler may divide."""
    with tempfile.TemporaryDirectory() as tmp:
        for name, source in (("library.kscript", LIBRARY), ("main.kscript", DIVIDED)):
            (Path(tmp) / name).write_text(source, encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "check", "main.kscript"], cwd=tmp, capture_output=True).returncode == 0
    if not found:
        print("::warning title=Skipped test::Skipped: division in a condition needs the next KScript release")
    return found


KEYED = """import "./library.kscript" as model
model Country { id: model.Uuid, name: string }
let at: Country.Id = "7f2c0b54-6a0e-4a3b-9a1e-0d3c5b6a7f10"
echo at
"""


def keys(cli):
    """Whether this compiler gives a model with a `Uuid` key its own ID."""
    with tempfile.TemporaryDirectory() as tmp:
        library = LIBRARY + "export type Uuid with [string] { min: 36, max: 36 }\n"
        for name, source in (("library.kscript", library), ("main.kscript", KEYED)):
            (Path(tmp) / name).write_text(source, encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "check", "main.kscript"], cwd=tmp, capture_output=True).returncode == 0
    if not found:
        print("::warning title=Skipped test::Skipped: a uuid key needs the next KScript release")
    return found


CODED = """import "./library.kscript" as model
model Country { id: model.Code, name: string }
let at: Country.Id = "fr"
echo at
"""


def codes(cli):
    """Whether this compiler gives a model with a `Code` key its own ID."""
    with tempfile.TemporaryDirectory() as tmp:
        library = LIBRARY + "export type Code with [string] { min: 1, max: 191 }\n"
        for name, source in (("library.kscript", library), ("main.kscript", CODED)):
            (Path(tmp) / name).write_text(source, encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "check", "main.kscript"], cwd=tmp, capture_output=True).returncode == 0
    if not found:
        print("::warning title=Skipped test::Skipped: a code key needs the next KScript release")
    return found


STEPS = """import "./library.kscript" as model
model Book { id: int }
fn late(self: Book.Query): Book.Query => self->where(.id > 1)
echo Book->late().table
"""


def steps(cli):
    """Whether a function of this compiler may take the rows of a model."""
    with tempfile.TemporaryDirectory() as tmp:
        for name, source in (("library.kscript", LIBRARY), ("main.kscript", STEPS)):
            (Path(tmp) / name).write_text(source, encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "check", "main.kscript"], cwd=tmp, capture_output=True).returncode == 0
    if not found:
        print("::warning title=Skipped test::Skipped: steps of your own on a model need the next KScript release")
    return found


CHECKS = """export interface Model { asked: bool }
export interface FieldType { name: string, nullable: bool, refinement: string?, default: any, fits?: fn(any): bool }
export fn block(name: string): Model => {asked: false}
export fn field(self: Model, name: string, type: FieldType): Model => {asked: type.fits != null}
export fn asked(self: Model): bool => self.asked
"""


def checks(cli):
    """Whether this compiler gives a library the check of a stored value."""
    with tempfile.TemporaryDirectory() as tmp:
        program = 'import "./library.kscript" as model\nstruct Name { text: string }\nmodel Book { name: Name }\necho Book->asked()\n'
        for name, source in (("library.kscript", CHECKS), ("main.kscript", program)):
            (Path(tmp) / name).write_text(source, encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "run", "main.kscript"], cwd=tmp, capture_output=True, text=True).stdout
    given = '"output":"true' in found
    if not given:
        print("::warning title=Skipped test::Skipped: the check of a stored value needs the next KScript release")
    return given


def lists(cli):
    """Whether this compiler takes the application's list of further databases."""
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "sql").mkdir()
        spec = {"schemaVersion": 1, "kind": "library", "name": "kscript/sql", "version": "1.0.0", "exports": {".": "index.kscript"}}
        (Path(tmp) / "sql/kscript.json").write_text(json.dumps(spec), encoding="utf-8")
        (Path(tmp) / "sql/index.kscript").write_text("export fn one(): int => 1\n", encoding="utf-8")
        record = {"path": "sql", "service": True, "databases": ["reports"]}
        manifest = {"schemaVersion": 1, "dependencies": {"kscript/sql": record}}
        (Path(tmp) / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        (Path(tmp) / "main.kscript").write_text('import "kscript/sql" as sql\necho sql.one()\n', encoding="utf-8")
        found = subprocess.run([str(Path(cli).resolve()), "lock", "main.kscript"], cwd=tmp, capture_output=True).returncode == 0
    if not found:
        print("::warning title=Skipped test::Skipped: the list of further databases needs the next KScript release")
    return found


def names(cli):
    """Whether this compiler knows that a model may name a further database."""
    with tempfile.TemporaryDirectory() as tmp:
        deps = {}
        for slug in ("service", "sql", "orm"):
            shutil.copytree(ROOT / "libraries" / f"kscript-{slug}", Path(tmp) / slug)
            loosen(Path(tmp) / slug)
            deps[f"kscript/{slug}"] = {"path": slug, "service": True}
        deps["kscript/sql"]["databases"] = ["reports"]
        (Path(tmp) / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
        source = 'import "kscript/orm" as orm\norm Sale(database: "unlisted") { id: orm.Id }\necho 1\n'
        (Path(tmp) / "main.kscript").write_text(source, encoding="utf-8")
        run = lambda *words: subprocess.run([str(Path(cli).resolve()), *words], cwd=tmp, capture_output=True, text=True).stdout
        run("lock", "main.kscript")
        found = "KS_GRANT" in run("check", "main.kscript")
    if not found:
        print("Skipped: a model on a further database needs the next KScript release")
    return found


def loosen(folder):
    """Let a copied package run on a branch compiler that still has the old number."""
    path = folder / "kscript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.pop("kscript", None):
        path.write_text(json.dumps(data), encoding="utf-8")


def catalogue(output):
    """The catalogue under test with the packages that its compiler version left out."""
    data = json.loads(Path(os.environ["KSCRIPT_CATALOG"]).read_text(encoding="utf-8"))
    for folder in packages(ROOT / "libraries").values():
        name = f"{folder.name}/kscript.json"
        if name in data["files"]:
            continue
        spec = json.loads((folder / "kscript.json").read_text(encoding="utf-8"))
        spec.pop("kscript", None)
        data["files"][name] = json.dumps(spec)
        for part in ["src/index.kscript", *spec.get("parts", [])]:
            data["files"][f"{folder.name}/{part}"] = (folder / part).read_bytes().decode("utf-8")
    output.write_text(json.dumps(data), encoding="utf-8")
