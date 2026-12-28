"""Run with the host-enabled kscript and kscript-services binaries.

Checks kscript/migration plans against a real database. Set
KSCRIPT_TEST_POSTGRES to a dedicated, disposable local PostgreSQL database for
the same suite there, and KSCRIPT_TEST_MYSQL to an empty one of MySQL or MariaDB. The tests apply and undo schema migrations.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def check(cli, provider, work):
    deps = {}
    for slug in ("service", "sql", "migration"):
        folder = f"kscript-{slug}"
        shutil.copytree(ROOT / "libraries" / folder, work / folder)
        deps[f"kscript/{slug}"] = {"path": folder}
    app = work / "kscript.json"
    entry = work / "migration.test.kscript"
    shutil.copyfile(ROOT / "tests" / entry.name, entry)
    shutil.copytree(ROOT / "tests" / "fixtures" / "migrations", work / "migrations")
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    standalone = work / ("app.exe" if os.name == "nt" else "app")
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(work / "home"))
    postgres = env.pop("KSCRIPT_TEST_POSTGRES", None)
    mysql = env.pop("KSCRIPT_TEST_MYSQL", None)
    grant = ["--service", service]

    def invoke(*args):
        return subprocess.run(args, cwd=work, env=env, capture_output=True,
                              text=True, timeout=120)

    def command(action, *extra, error=None):
        lock = [] if action == "lock" else ["--locked"]
        proc = invoke(cli, action, entry.name, *extra, *lock)
        assert (proc.returncode == 0) == (error is None), proc
        response = json.loads(proc.stdout)
        if error:
            assert response["diagnostics"][0]["code"] == error, proc
        else:
            return response["result"]

    def save_manifest():
        app.write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")

    # The builder needs no host access. Only kscript/sql is granted.
    save_manifest()
    command("lock", error="KS_GRANT")
    deps["kscript/sql"]["service"] = True
    save_manifest()
    command("lock")
    command("check")
    command("run", error="KS_GRANT")
    command("build", "--out", standalone)
    denied = invoke(standalone)
    assert denied.returncode and "KS_GRANT" in denied.stderr, denied

    databases = {"SQLite": str(work / "migration.db")}
    if postgres:
        databases["PostgreSQL"] = postgres
    if mysql:
        databases["MySQL"] = mysql
    for name, database in databases.items():
        config.write_text(json.dumps({"database": database}), encoding="utf-8")
        assert command("run", *grant)["output"] == "migration passed"
        native = invoke(standalone, *grant)
        assert native.returncode == 0 and native.stdout == "migration passed\n", native
        print(f"{name} migration passed on locked VM and standalone")
    if mysql:
        # The cases below were written for the other two.
        config.write_text(json.dumps({"database": postgres or databases["SQLite"]}), encoding="utf-8")

    # Invalid migrations stop before any SQL reaches the service.
    imports = 'import "kscript/sql" as sql\nimport "kscript/migration" as migration\n'
    for case, code in (
        ('migration bad {\n    create("Books; DROP TABLE x") {\n        id()\n    }\n}\necho migration.plan([bad], sql.dialect())', "KS_THROW"),
        ('migration bad {\n    create("_kscript_migrations") {\n        id()\n    }\n}\necho bad.up', "KS_THROW"),
        ('migration bad {\n    drop("books")\n}\necho migration.plan([bad], "sqlite")', "KS_THROW"),
        ('migration bad {\n    create("books") {\n        string("t")->default({})\n    }\n}\necho bad.up', "KS_THROW"),
        ('migration bad {\n    create("books") {\n        id()\n    }\n}\nlet name = "oracle"\necho migration.plan([bad], name)', "KS_REFINEMENT"),
        ('migration bad {\n    create("books") {\n        unknownColumn("x")\n    }\n}', "KS_CALL"),
    ):
        entry.write_text(imports + case + "\n", encoding="utf-8")
        if code == "KS_CALL":
            command("lock", error=code)
            continue
        command("lock")
        command("run", *grant, error=code)
    print("Migration permission and invalid input checks passed")

    # A database remembers the checksum of each migration it ran, so what the
    # library makes of an old one may never change by one letter.
    shutil.copyfile(ROOT / "tests" / "migration-plans.test.kscript", entry)
    command("lock")
    made = json.loads(command("run")["output"])
    assert made == json.loads((ROOT / "tests" / "fixtures" / "migration-plans.json").read_text(encoding="utf-8")), made
    print("Migrations of earlier versions still have the same statements")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check(args.kscript.resolve(strict=True), args.provider.resolve(strict=True), Path(tmp).resolve())
