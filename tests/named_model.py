"""A model whose header names a database of `databases` reads and writes there
only, under the application's list, and reaches no table of the other one.

  named_model.py KSCRIPT KSCRIPT_SERVICES
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import newer


ROOT = Path(__file__).resolve().parents[1]
HEAD = 'import "kscript/sql" as sql { atomic }\nimport "kscript/orm" as orm\n'
NOTES = 'sql.migration(1, ["CREATE TABLE notes (id INTEGER PRIMARY KEY, title TEXT NOT NULL)"], ["DROP TABLE notes"])'
# Each database has only its own table, so a statement that went to the other one fails.
SALES = NOTES.replace("notes", "sales")
MODELS = 'orm Note { id: orm.Id, title: string }\norm Sale(database: "reports") { id: orm.Id, title: string }\n'


def check(cli, provider, work):
    deps = {}
    for slug in ("service", "sql", "orm", "migration", "database"):
        folder = f"kscript-{slug}"
        shutil.copytree(ROOT / "libraries" / folder, work / folder)
        newer.loosen(work / folder)
        deps[f"kscript/{slug}"] = {"path": folder, "service": True}
    del deps["kscript/migration"]["service"]
    deps["kscript/sql"]["databases"] = ["reports"]
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    env = dict(os.environ, KSCRIPT_HOME=str(work / "home"))
    for name in ("KSCRIPT_TEST_POSTGRES", "KSCRIPT_ENV", "CI"):
        env.pop(name, None)
    config.write_text(json.dumps({"database": str(work / "main.db"), "databases": {"reports": str(work / "reports.db")}}), encoding="utf-8")

    def ran(source):
        (work / "app.kscript").write_text(HEAD + source + "\n", encoding="utf-8")
        for words in (["lock", "app.kscript"], ["app.kscript", "--service", service, "--locked"]):
            done = subprocess.run([cli, *words], cwd=work, env=env, capture_output=True, text=True, timeout=120)
            if done.returncode:
                return done
        return done

    def said(source):
        done = ran(source)
        assert done.returncode == 0, (source, done)
        return done.stdout.strip()

    assert said(f'echo sql.migrate([{NOTES}]).ok\necho sql.migrate([{SALES}], database: "reports").ok') == "true\ntrue"

    # Writes and reads go to the database of the model, with the same table name in both.
    assert said(MODELS + 'Note->create(title: "a")\nSale->create(title: "b")\nSale->create(title: "c")\necho Note->count()\necho Sale->count()\necho Sale->orderBy(.title)->all()[0].title') == "1\n2\nb"
    assert said(MODELS + 'Sale->where(title: "c")->updateAll({title: "d"})\nSale->where(title: "b")->deleteAll()\nfor item in Sale->all() { echo item.title }\nfor item in Note->all() { echo item.title }') == "d\na"
    # Also side by side.
    assert said(MODELS + 'let found = parallel { one: Sale->count(), two: Note->count() }\necho "{found.one} {found.two}"') == "1 1"

    # A relation or a reference cannot leave its database.
    for models in (
        'orm Owner { id: orm.Id }\norm Sale(database: "reports") { id: orm.Id, owner_id: Owner.Id }\n',
        'orm Owner(database: "reports") { id: orm.Id }\norm Pet { id: orm.Id, owner_id: Owner.Id }\n',
        'orm Tag(database: "reports") { id: orm.Id }\norm Post { id: orm.Id, tags: orm.ManyToMany<Tag> }\n',
    ):
        done = ran(models + 'echo 1')
        assert done.returncode != 0 and "one database" in done.stdout, (models, done)
    # Nor does a transaction reach a further database.
    done = said(MODELS + 'fn save(): bool->atomic() {\n    Sale->create(title: "x")\n    return true\n}\ntry { let _ = save() } catch InTransaction as why { echo why.call }\necho Sale->count()')
    assert done == "sql.on\n1", done

    # A name that the application does not list, or that is not written as text.
    for header, code in (('database: "secret"', "KS_GRANT"), ('database: "rep" + "orts"', "KS_CONST")):
        done = ran(f'orm Sale({header}) {{ id: orm.Id }}\necho 1')
        assert done.returncode != 0 and code in done.stdout, (header, done)

    # Each database has its own migrations: written from its models, and run there.
    (work / "app.kscript").write_text(HEAD + 'orm Book { id: orm.Id }\norm Sale(database: "reports") { id: orm.Id, total: int }\necho 1\n', encoding="utf-8")
    (work / "main.kscript").write_text((work / "app.kscript").read_text(encoding="utf-8"), encoding="utf-8")
    for name in ("main.db", "reports.db"):
        (work / name).unlink()

    def db(*words):
        done = subprocess.run([cli, "db", *words, "--service", service], cwd=work, env=env, capture_output=True, text=True, timeout=120)
        return done.returncode, done.stdout + done.stderr

    subprocess.run([cli, "lock", "main.kscript"], cwd=work, env=env, check=True, capture_output=True, timeout=120)
    for words in (["make"], ["make", "--database", "reports"]):
        code, out = db(*words)
        assert code == 0, out
    written = {path.name: path.read_text(encoding="utf-8") for path in (work / "database/migrations").glob("*.kscript")}
    main = [text for text in written.values() if "books" in text]
    further = [text for text in written.values() if "sales" in text]
    assert len(written) == 2 and len(main) == len(further) == 1, written
    assert 'database: "reports"' in further[0] and "sales" not in main[0] and "database:" not in main[0], written
    # Only the database that is named gets its tables.
    code, out = db("migrate", "--database", "reports")
    assert code == 0 and "sales" in out and "books" not in out, out
    code, out = db("status")
    assert code == 0 and "waiting" in out and "books" in out and "sales" not in out, out
    code, out = db("migrate")
    assert code == 0 and "books" in out, out
    for words in ([], ["--database", "reports"]):
        code, out = db("check", *words)
        assert code == 0, out
    # One that the application does not list.
    code, out = db("status", "--database", "secret")
    assert code != 0 and "ran" not in out.split(), out


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    binary, services = (Path(argument).resolve(strict=True) for argument in sys.argv[1:3])
    if newer.names(binary):
        with tempfile.TemporaryDirectory() as folder:
            check(binary, services, Path(folder).resolve())
        print("A model on a further database was read and written there, and its limits were refused")
