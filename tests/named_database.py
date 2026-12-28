"""A database of `databases` in kscript-services.json is reached by name, and what
it cannot do yet is refused: never unprotected, never on the database of `database`.

  named_database.py KSCRIPT KSCRIPT_SERVICES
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
HEAD = 'import "kscript/sql" as sql { atomic }\n'
NOTES = 'sql.migration(1, ["CREATE TABLE notes (title TEXT)"], ["DROP TABLE notes"])'
COUNT = 'sql.query("SELECT count(*) AS n FROM notes").rows[0].n'
NAMED = 'sql.on("reports")->query("SELECT count(*) AS n FROM notes").rows[0].n'


def check(cli, provider, work):
    deps = {}
    for slug in ("service", "sql"):
        folder = f"kscript-{slug}"
        shutil.copytree(ROOT / "libraries" / folder, work / folder)
        newer.loosen(work / folder)
        deps[f"kscript/{slug}"] = {"path": folder}
    deps["kscript/sql"]["service"] = True
    listing = newer.lists(cli)
    if listing:
        deps["kscript/sql"]["databases"] = ["reports", "other"]
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    env = dict(os.environ, KSCRIPT_HOME=str(work / "home"))
    for name in ("KSCRIPT_TEST_POSTGRES", "KSCRIPT_ENV", "CI"):
        env.pop(name, None)

    def settings(**found):
        config.write_text(json.dumps(found), encoding="utf-8")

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

    main, reports = str(work / "main.db"), str(work / "reports.db")
    for database in (main, reports):
        settings(database=database)
        assert said(f"echo sql.migrate([{NOTES}]).ok") == "true"
    settings(database=main, databases={"reports": reports})

    write = 'sql.on("reports")->execute("INSERT INTO notes (title) VALUES ($1)", params: ["a"])'
    assert said(f"echo {write}.affected\necho {NAMED}\necho {COUNT}") == "1\n1\n0"
    pair = 'sql.statement("INSERT INTO notes (title) VALUES ($1)", params: ["b"])'
    assert said(f'echo sql.on("reports")->transaction([{pair}, {pair}]).affected\necho {NAMED}\necho {COUNT}') == "2\n3\n0"
    returned = 'sql.on("reports")->executeReturning("UPDATE notes SET title = $1 RETURNING title", params: ["c"])'
    assert said(f"echo {returned}.rows.length") == "3"
    # A name that the settings do not have reaches no database.
    assert said('echo sql.on("other")->execute("DELETE FROM notes").code\necho ' + NAMED) == "no_connection\n3"

    if listing:
        # One that the application does not list.
        done = ran('echo sql.on("secret")->query("SELECT 1").code')
        assert done.returncode != 0 and "KS_GRANT" in done.stdout, done

    # A transaction is in the database of `database`: a named one is refused in it,
    # and nothing of either is saved, also when the program carries on.
    inside = ('fn save(): bool->atomic() {\n'
              '    let main = sql.execute("INSERT INTO notes (title) VALUES (\'main\')")\n'
              '    let named = sql.on("reports")->execute("INSERT INTO notes (title) VALUES (\'named\')")\n'
              '    return main.ok and named.ok\n}\n'
              'try { let _ = save() } catch InTransaction as why { echo why.call }\n'
              f'echo {COUNT}\necho {NAMED}')
    assert said(inside) == "sql.on\n0\n3"
    # Nor does ->atomic() reach it when nothing else is written.
    alone = ('fn save(): bool->atomic() {\n    return sql.on("reports")->execute("DELETE FROM notes").ok\n}\n'
             'try { let _ = save() } catch InTransaction as why { echo why.call }\n'
             f'echo {NAMED}')
    assert said(alone) == "sql.on\n3"

    # A parallel entry never reaches it, and the program does not build.
    done = ran(f'let found = parallel {{ one: {NAMED} }}\necho found')
    assert done.returncode != 0 and "KS_" in done.stdout, done
    assert [item["code"] for item in json.loads(done.stdout)["diagnostics"]] == ["KS_PARALLEL"], done


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    binary, services = (Path(argument).resolve(strict=True) for argument in sys.argv[1:3])
    if newer.understands(binary):
        with tempfile.TemporaryDirectory() as folder:
            check(binary, services, Path(folder).resolve())
        print("A named database was written and read, and its limits were refused")
