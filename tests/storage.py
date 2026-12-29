"""Run with the host-enabled kscript and kscript-services binaries.

Set KSCRIPT_TEST_POSTGRES to a dedicated, disposable local PostgreSQL database
for the same suite there, and KSCRIPT_TEST_MYSQL to an empty one of MySQL or
MariaDB. The tests apply and undo schema migrations.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.parse

import newer


ROOT = Path(__file__).resolve().parents[1]


# A change that stops midway, and the statements of plans that SQLite and
# PostgreSQL ran before. MySQL and MariaDB have neither.
NOT_MYSQL = ("storage-changes.test.kscript", "storage-plans.test.kscript")


def written(source):
    """The large statements of the test, written out as a program has them."""
    columns = ["title AS a"] + [f"title AS c{i}" + "x" * 55 for i in range(99)]
    for name, end in (("WIDE_INSERT", 171), ("FITTING_INSERT", 151)):
        rows = [f"({i}, '{'t' * 100}{i}', true, 'o', 'r', 'l')" for i in range(101, end)]
        source = source.replace(name, "INSERT INTO books (id, title, published, owner, ref, label) VALUES "
                                + ", ".join(rows) + " RETURNING " + ", ".join(columns))
    return source


UNHASHED = """import "kscript/sql" as sql
import "kscript/orm" as orm
import "kscript/migration" as migration
import "kscript/database" as database

orm User { id: orm.Id, password: hidden string(hashed) }
assert(database.migrate([database.tables([User])]) == 1)
fn made(): string {
    let row = User->create(password: "correct horse battery") catch Unavailable => return "password refused"
    return "password written"
}
echo "{made()} {User->count()}"
"""


MISTYPED = """import "kscript/sql" as sql
import "kscript/orm" as orm

type Password with [string] RULES
orm User { id: orm.Id, password: hidden Password(hashed) }
echo User.table
"""


UNSET = """import "kscript/orm" as orm

orm Note { id: orm.Id, text: string }

var said = ""
try { echo Note->count() } catch Unavailable as problem { said = problem.message }
echo said
"""


LINKED = """import "kscript/orm" as orm

orm Shop { id: orm.Id, rows: orm.HasMany<Line> }
orm Line(key: ["shop_id", "item"]) { shop_id: Shop.Id, item: int }

echo Shop->count()
"""


def check(cli, provider, work, name="storage.test.kscript", nested=False):
    deps = {}
    for slug in ("service", "sql", "orm", "migration", "database"):
        folder = f"kscript-{slug}"
        shutil.copytree(ROOT / "libraries" / folder, work / folder)
        newer.loosen(work / folder)
        deps[f"kscript/{slug}"] = {"path": folder}
    app = work / "kscript.json"
    entry = work / name
    source = written((ROOT / "tests" / name).read_text(encoding="utf-8"))
    entry.write_text(source, encoding="utf-8")
    for slug in ("calendar", "clock"):
        if f'import "kscript/{slug}"' in source:
            shutil.copytree(ROOT / "libraries" / f"kscript-{slug}", work / f"kscript-{slug}")
            newer.loosen(work / f"kscript-{slug}")
            deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    # A hashed field is made by the provider, which has a grant of its own for it.
    hashes = 'import "kscript/crypto"' in source
    if hashes:
        shutil.copytree(ROOT / "libraries" / "kscript-crypto", work / "kscript-crypto")
        newer.loosen(work / "kscript-crypto")
        deps["kscript/crypto"] = {"path": "kscript-crypto", "service": True}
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

    save_manifest()
    command("lock", error="KS_GRANT")
    deps["kscript/sql"]["service"] = True
    save_manifest()
    command("lock", error="KS_GRANT")
    deps["kscript/orm"]["service"] = deps["kscript/database"]["service"] = True
    save_manifest()
    command("lock")
    command("check")
    chain = command("tree", "--why", "kscript/service")
    # The shortest chain to the service: kscript/orm asks it for the hash of a
    # hashed field, and a program without the ORM reaches it through kscript/sql.
    near = "kscript/crypto" if hashes else "kscript/orm" if 'import "kscript/orm"' in source else "kscript/sql"
    assert [step["package"] for step in chain["chain"]][-2:] == [near, "kscript/service"], chain
    command("run", error="KS_GRANT")
    command("build", "--out", standalone)
    denied = invoke(standalone)
    assert denied.returncode and "KS_GRANT" in denied.stderr, denied

    databases = {"SQLite": str(work / "storage.db")}
    if postgres:
        if nested:
            # A planner that reads a subquery again for every row it looks at.
            off = " ".join(f"-c enable_{plan}=off" for plan in ("hashjoin", "hashagg", "mergejoin", "sort", "material"))
            # A sort that cannot be left out then costs so much that PostgreSQL compiles the
            # query. That takes seconds on a CI runner, and a service call has five.
            off += " -c jit=off"
            postgres += ("&" if "?" in postgres else "?") + "options=" + urllib.parse.quote(off, safe="")
            sort = "EXPLAIN ANALYZE SELECT n FROM generate_series(1, 2) AS n ORDER BY n"
            plan = subprocess.run(["psql", postgres, "-XAtc", sort], capture_output=True, text=True, check=True).stdout
            assert "Sort" in plan and "JIT:" not in plan, plan
        databases["PostgreSQL"] = postgres
    if mysql and entry.name not in NOT_MYSQL:
        databases["MySQL"] = mysql
    for name, database in databases.items():
        config.write_text(json.dumps({"database": database, "crypto": hashes}), encoding="utf-8")
        assert command("run", *grant)["output"] == "storage passed"
        native = invoke(standalone, *grant)
        assert native.returncode == 0 and native.stdout == "storage passed\n", native
        print(f"{name} storage passed on locked VM and standalone")

    if entry.name == "storage.test.kscript":
        # A provider with no settings file is named, with what to do about it.
        config.unlink()
        entry.write_text(UNSET, encoding="utf-8")
        command("lock")
        assert "no settings file" in command("run", *grant)["output"]
        config.touch(mode=0o600)
        entry.write_text(source, encoding="utf-8")
        command("lock")
        print("A missing settings file was named")

    if entry.name == "storage-keys.test.kscript":
        # A relation to such a model is refused where it is declared.
        entry.write_text(LINKED, encoding="utf-8")
        command("lock")
        command("run", *grant, error="KS_THROW")
        entry.write_text(source, encoding="utf-8")
        command("lock")
        print("A relation to a key of several columns was refused")

    if hashes:
        # Without the grant nothing is written, neither as text nor as anything else.
        config.write_text(json.dumps({"database": str(work / "plain.db")}), encoding="utf-8")
        entry.write_text(UNHASHED, encoding="utf-8")
        command("lock")
        assert command("run", *grant)["output"] == "password refused 0"
        print("A hashed field without the crypto grant wrote nothing")
        # A type that would refuse the hash is refused before there is a row.
        for rules in ("{ max: 64 }", "{ lower }", "{ pattern: \"[a-z0-9 ]+\" }", "{ min: 120 }"):
            entry.write_text(MISTYPED.replace("RULES", rules), encoding="utf-8")
            command("lock")
            command("run", error="KS_THROW")

    config.write_text("{}", encoding="utf-8")
    imports = 'import "kscript/sql" as sql\nimport "kscript/orm" as orm\n'
    entry.write_text(imports + 'echo sql.query("SELECT 1").code\n', encoding="utf-8")
    command("lock")
    assert command("run", *grant)["output"] == "denied"
    for case in (
        'echo orm.model("books; DROP TABLE books", {id: orm.Field.integer})',
        'echo orm.model("books", {id: orm.Field.integer, "x,admin": orm.Field.text})',
        'echo orm.schema({table: "books --", key: "id", fields: {id: orm.Field.integer}, nullable: []}, "sqlite")',
    ):
        entry.write_text(imports + case + "\n", encoding="utf-8")
        command("run", error="KS_THROW")

    # `deleted_at` belongs to soft delete. A model that has it otherwise is refused where it is declared.
    for case in (
        'orm User { id: orm.Id, deleted_at: string = "" }',
        'orm User { id: orm.Id, deleted_at: int = 0 }',
        'orm User { id: orm.Id, deleted_at: string? }',
        'orm User { id: orm.Id, deleted_at: orm.CreatedAt? }',
        'orm User with [orm.SoftDeletes] { id: orm.Id }\norm Old { id: orm.Id, gone: orm.DeletedAt?, deleted_at: string? }',
        'let users = orm.model("users", {id: orm.Field.integer, deleted_at: orm.Field.text})',
    ):
        entry.write_text(imports + case + '\necho "declared"\n', encoding="utf-8")
        command("run", error="KS_THROW")
    entry.write_text(imports + 'orm User { id: orm.Id, deleted_at: orm.DeletedAt? }\norm Post with [orm.SoftDeletes] { id: orm.Id }\necho "declared"\n', encoding="utf-8")
    assert command("run")["output"] == "declared"

    entry.write_text(imports + 'echo hostService(["sql.query"])\n', encoding="utf-8")
    command("check", error="KS_CALL")
    entry.write_text(imports + 'echo sql.query("SELECT 1").code\n', encoding="utf-8")
    with (work / "kscript-sql" / "src" / "types.kscript").open("a", encoding="utf-8") as types:
        types.write("\n// edited after locking\n")
    command("run", *grant, error="KS_LOCK_DRIFT")
    print("Storage permission, malformed model and contract lock checks passed")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("--entry", default="storage.test.kscript")
    parser.add_argument("--nested-loops", action="store_true", help="PostgreSQL plans without hash, merge, sort and material")
    args = parser.parse_args()
    if not newer.understands(args.kscript.resolve(strict=True)):
        raise SystemExit
    if args.entry == "storage-compared.test.kscript" and not newer.compares(args.kscript.resolve(strict=True)):
        raise SystemExit
    if args.entry == "storage-worked.test.kscript" and not newer.works(args.kscript.resolve(strict=True)):
        raise SystemExit
    if args.entry == "storage-divided.test.kscript" and not newer.divides(args.kscript.resolve(strict=True)):
        raise SystemExit
    if args.entry == "storage-code.test.kscript" and not newer.codes(args.kscript.resolve(strict=True)):
        raise SystemExit
    if args.entry == "storage-uuid.test.kscript" and not newer.keys(args.kscript.resolve(strict=True)):
        raise SystemExit
    if args.entry == "storage-steps.test.kscript" and not newer.steps(args.kscript.resolve(strict=True)):
        raise SystemExit
    if args.entry == "storage-checked.test.kscript" and not newer.checks(args.kscript.resolve(strict=True)):
        raise SystemExit
    with tempfile.TemporaryDirectory() as tmp:
        check(args.kscript.resolve(strict=True), args.provider.resolve(strict=True), Path(tmp).resolve(), args.entry, args.nested_loops)
