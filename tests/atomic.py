"""Programs that change the same rows at once, one that is stopped halfway, and tests that save nothing.

    python3 -B tests/atomic.py KSCRIPT SERVICES

Set KSCRIPT_TEST_POSTGRES to a disposable empty PostgreSQL database to include it.
Under redis_server.py it also holds what Redis keeps out of an open transaction.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import newer

ROOT = Path(__file__).resolve().parents[1]
SHARED = """import "kscript/sql" as sql { atomic }
import "kscript/orm" as orm
import "kscript/migration" as migration
import "kscript/database" as database
export orm Tally { id: orm.Id, count: int = 0 }
export fn plan(): list<migration.Migration> => [database.tables([Tally()])]
export fn setup(): Tally {
    database.migrate(plan())
    return Tally->create(count: 0)
}
export fn show(): int? => Tally->find(1)?.count
export fn undo(): bool => sql.rollback(migration.plan(plan(), sql.dialect())).ok
// Two programs read the same number before either writes it.
export fn add(): Tally->atomic(retries: 10, limit: 20s) {
    let seen = Tally->find(1) ?? throw Missing "No row"
    return Tally->update(1, count: seen.count + 1)
}
// It ran again and again and always came second. The caller decides.
export fn insist(): int {
    var refused = 0
    while true {
        try { return add().count } catch Conflict { refused = refused + 1 }
    }
    return refused
}
export fn halfway(): int->atomic(limit: 30s) {
    add()
    echo "wrote"
    var seen = 0
    while true { seen = seen + Tally->count() }
    return seen
}
"""
PROGRAMS = {
    "setup": "shared.setup()",
    "add": "for i in 0..40 { shared.insist() }",
    "halfway": "echo shared.halfway()",
    "show": "echo shared.show()",
    "undo": "echo shared.undo()",
}
# No rollback takes back what Redis has. The second word hides the refusal.
OUTSIDE = """import "./shared.kscript" as own
import "kscript/sql" as sql { atomic }
import "kscript/orm" as orm
import "kscript/redis" as redis
import "kscript/queue" as queue
import "kscript/shared" as state
fn send(name: string): bool {
    if name == "redis" => return redis.set("atomic", "x")
    if name == "queue" => return queue.enqueue("atomic", "x") > 0
    return state.put("atomic", "x", ttl: 1m) != ""
}
fn both(name: string, hide: bool): bool->atomic() {
    own.Tally->update(1, count: 7)
    if not hide => return send(name)
    try { return send(name) } catch failure { return true }
}
own.setup()
for name in ["redis", "queue", "shared"] {
    for hide in [false, true] {
        var found = "saved"
        try { both(name, hide) } catch failure { found = failure.type }
        echo "{name} {found} {own.show()}"
    }
}
echo own.undo()
for name in ["redis", "queue", "shared"] { echo "{name} {send(name)}" }
"""


# `->undone()` on a test: what it saves is gone for the next one, and the row
# that was there before stays as it was.
UNDONE = """import "kscript/sql" as sql { undone }
import "kscript/orm" as orm
import "kscript/queue" as queue
import "../shared.kscript" as own

fn testSaves()->undone() {
    own.Tally->create(count: 1)
    assert(own.Tally->count() == 2)
}

fn testFailsHalfway()->undone() {
    own.Tally->delete(1)
    throw TestFailure "halfway"
}

fn testStartsAsBefore()->undone() {
    assert(own.Tally->count() == 1)
    own.Tally->update(1, count: 0)
    // An atomic function inside is a part of the same change.
    own.add()
    assert(own.show() == 1)
}

fn sends()->undone() {
    try { queue.enqueue("undone", "x") } catch failure {}
}

fn longest()->undone(limit: 30s) {}
fn endless()->undone(limit: 31s) {}
fn instant()->undone(limit: 0ms) {}
// Work that takes longer than the limit, with no call to the database.
fn overruns()->undone(limit: 1ms) {
    var seen = {}
    for turn in 0..50000 { seen = seen->set("{turn}", turn) }
    assert(seen->keys().length == 50000)
}

fn testRefusals() {
    var sent = "queued"
    try { sends() } catch failure { sent = failure.type }
    assert(sent == "InTransaction")
    longest()
    var long = "ran"
    try { endless() } catch failure { long = failure.type }
    assert(long == "SqlError")
    var short = "ran"
    try { instant() } catch failure { short = failure.type }
    assert(short == "SqlError")
    var late = "ran"
    try { overruns() } catch failure { late = failure.code }
    assert(late == "transaction_expired")
}
"""


def undone(cli, service, config, work, database, env, dependencies, run):
    shutil.copytree(ROOT / "libraries/kscript-queue", work / "kscript-queue", dirs_exist_ok=True)
    newer.loosen(work / "kscript-queue")
    dependencies = {**dependencies, "kscript/queue": {"path": "kscript-queue", "service": True}}
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}))
    config.write_text(json.dumps({"database": database or str(work / "app.db"), "jobs": str(work / "jobs.db")}))
    (work / "tests").mkdir()
    (work / "tests/undone.test.kscript").write_text(UNDONE)
    before = run("show")
    for words in (["lock", "--tests"], ["test", "--service", str(service), "--json"]):
        done = subprocess.run([cli, *words], cwd=work, env=env, capture_output=True, text=True, timeout=120)
    cases = {case["name"]: case["passed"] for case in json.loads(done.stdout)["result"]["cases"]}
    assert cases == {"testSaves": True, "testFailsHalfway": False, "testStartsAsBefore": True, "testRefusals": True}, done.stdout
    assert run("show") == before


def check(cli, provider, work, database, redis=None):
    dependencies = {}
    stores = ("redis", "queue", "shared") if redis else ()
    for slug in ("service", "sql", "orm", "migration", "database", *stores):
        folder = f"kscript-{slug}"
        shutil.copytree(ROOT / "libraries" / folder, work / folder)
        newer.loosen(work / folder)
        dependencies[f"kscript/{slug}"] = {"path": folder, "service": slug in ("sql", "orm", "database", *stores)}
        if not dependencies[f"kscript/{slug}"]["service"]:
            del dependencies[f"kscript/{slug}"]["service"]
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}))
    (work / "shared.kscript").write_text(SHARED)
    for name, source in PROGRAMS.items():
        (work / f"{name}.kscript").write_text(f'import "./shared.kscript" as shared\n{source}\n')
    if redis:
        (work / "outside.kscript").write_text(OUTSIDE)
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    given = {"redis": {"url": redis, "name": "atomic"}, "jobs": redis, "shared": {"url": redis}} if redis else {}
    config.write_text(json.dumps({"database": database or str(work / "app.db"), **given}))
    env = dict(os.environ, KSCRIPT_HOME=str(work / "home"))
    env.pop("KSCRIPT_TEST_POSTGRES", None)
    for name in [*PROGRAMS, *(["outside"] if redis else [])]:
        locked = subprocess.run([cli, "lock", f"{name}.kscript"], cwd=work, env=env, capture_output=True, text=True)
        assert locked.returncode == 0, locked.stdout

    def start(name):
        return subprocess.Popen([cli, f"{name}.kscript", "--service", service, "--locked"], cwd=work, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def run(name):
        process = start(name)
        output, problems = process.communicate(timeout=120)
        assert process.returncode == 0, problems
        return output.strip()

    if redis:
        refused = [f"{name} InTransaction 0" for name in stores for _ in range(2)]
        assert run("outside").splitlines() == [*refused, "true", *(f"{name} true" for name in stores)]
    run("setup")
    # Not one change is lost, whoever came first.
    together = [start("add") for _ in range(3)]
    for process in together:
        said = process.communicate(timeout=120)
        assert process.returncode == 0, said
    assert run("show") == str(3 * 40)
    # Stopped between a write and its commit: nothing stays, no lock either.
    halfway = start("halfway")
    assert halfway.stdout.readline().strip() == "wrote", halfway.communicate()
    halfway.kill()
    halfway.communicate()
    assert run("show") == str(3 * 40)
    together = start("add")
    together.communicate(timeout=60)
    assert together.returncode == 0 and run("show") == str(4 * 40)
    assert run("undo") == "true"
    run("setup")
    undone(cli, service, config, work, database, env, dependencies, run)
    # The next suite on this PostgreSQL database expects no migration.
    assert run("undo") == "true"


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    binary, services = (Path(argument).resolve(strict=True) for argument in sys.argv[1:3])
    if not newer.understands(binary):
        raise SystemExit
    for kind, url in (("SQLite", None), ("PostgreSQL", os.environ.get("KSCRIPT_TEST_POSTGRES"))):
        if kind == "SQLite" or url:
            with tempfile.TemporaryDirectory() as folder:
                check(binary, services, Path(folder).resolve(), url, os.environ.get("KSCRIPT_TEST_REDIS_ADMIN"))
            print(f"{kind}: no change was lost, none of a stopped program stayed and none of an undone test")
