"""Two programs claim at once, and a row that another transaction holds is skipped.

  claim_race.py KSCRIPT SERVICES

SQLite, and with KSCRIPT_TEST_POSTGRES also PostgreSQL, where `psql` holds the rows.
With KSCRIPT_TEST_MYSQL, an empty database of MySQL or MariaDB, also that one.
Two programs also write one row at once, and each reads back what it wrote.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

import newer


ROOT = Path(__file__).resolve().parents[1]
ROWS = 120
HEAD = ('import "kscript/orm" as orm\nimport "kscript/database" as database\n'
        'orm Task { id: orm.Id, state: string = "new" }\n')
SETUP = HEAD + f"database.migrate([database.tables([Task])])\nfor n in 0..{ROWS} {{ let made = Task->create({{}}) }}\n"
WORKER = HEAD + """var got: list = []
var more = true
while more {
    let taken = Task->where(state: "new")->oldest(.id)->claim(3, state: "taken")
    more = not taken->isEmpty()
    for task in taken { got = got->push(task.id) }
}
echo got->join(" ")
"""
# What an update gives back is what it wrote, however busy the row is.
WRITER = HEAD + """let mine = "MINE"
for n in 0..60 {
    let saved = Task->update(1, state: "{mine} {n}")
    if saved.state != "{mine} {n}" => throw Conflict "Another writer came between"
}
echo "60"
"""
ONE = HEAD + 'echo Task->where(state: "new")->oldest(.id)->claim(2, state: "taken")->map(fn(task) => task.id)->sortBy(fn(id) => id)->join(" ")\n'


def check(cli, provider, work, database, postgres):
    deps = {}
    for slug in ("service", "sql", "orm", "migration", "database"):
        folder = f"kscript-{slug}"
        shutil.copytree(ROOT / "libraries" / folder, work / folder)
        newer.loosen(work / folder)
        deps[f"kscript/{slug}"] = {"path": folder}
        if slug in ("sql", "orm", "database"):
            deps[f"kscript/{slug}"]["service"] = True
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"database": database}), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_HOME=str(work / "home"))
    env.pop("KSCRIPT_TEST_POSTGRES", None)
    run = ["--service", str(service), "--locked"]

    for name, source in (("setup", SETUP), ("worker", WORKER), ("left", WRITER.replace("MINE", "left")), ("right", WRITER.replace("MINE", "right")), ("one", ONE)):
        (work / f"{name}.kscript").write_text(source, encoding="utf-8")
        done = subprocess.run([cli, "lock", f"{name}.kscript"], cwd=work, env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done

    def start(name):
        return subprocess.Popen([cli, "run", f"{name}.kscript", *run], cwd=work, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def ids(process):
        output, problems = process.communicate(timeout=120)
        assert process.returncode == 0, (output, problems)
        return [int(word) for word in json.loads(output)["result"]["output"].split()]

    ids(start("setup"))
    first, second = start("worker"), start("worker")
    taken = ids(first) + ids(second)
    assert sorted(taken) == list(range(1, ROWS + 1)), f"each row once: {len(taken)} taken, {len(set(taken))} different"

    writers = [start("left"), start("right")]
    for writer in writers:
        assert ids(writer) == [60]

    if not postgres:
        return

    def sql(text):
        subprocess.run(["psql", database, "-qAt", "-c", text], check=True, capture_output=True, text=True)

    sql("UPDATE tasks SET state = 'new'")
    held = subprocess.Popen(["psql", database, "-qAt"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        held.stdin.write("BEGIN;\nSELECT id FROM tasks WHERE id <= 2 FOR UPDATE;\nSELECT 'held';\n")
        held.stdin.flush()
        while held.stdout.readline().strip() != "held":
            assert held.poll() is None, "psql ended"
        # The first two rows are held, so the claim takes the next two and does not wait.
        assert ids(start("one")) == [3, 4]
    finally:
        held.communicate("ROLLBACK;\n", timeout=30)
    assert ids(start("one")) == [1, 2]


def main():
    cli, provider = (str(Path(argument).resolve(strict=True)) for argument in sys.argv[1:3])
    if not newer.understands(Path(cli)):
        return
    mysql = os.environ.pop("KSCRIPT_TEST_MYSQL", None)
    if mysql:
        with tempfile.TemporaryDirectory() as folder:
            check(cli, provider, Path(folder).resolve(), mysql, False)
        print("MySQL: two programs claimed every row once")
    for kind, url in (("SQLite", None), ("PostgreSQL", os.environ.get("KSCRIPT_TEST_POSTGRES"))):
        if kind == "SQLite" or url:
            with tempfile.TemporaryDirectory() as folder:
                place = Path(folder).resolve()
                if not url:
                    check(cli, provider, place, str(place / "claims.db"), False)
                else:
                    # A database of its own, so that no other test's tables are in the way.
                    name = f"kscript_claims_{os.getpid()}"
                    maintenance = ["psql", url, "-qAt", "-v", "ON_ERROR_STOP=1", "-c"]
                    subprocess.run([*maintenance, f"CREATE DATABASE {name}"], check=True, capture_output=True, text=True)
                    try:
                        own = urlsplit(url)._replace(path="/" + name).geturl()
                        check(cli, provider, place, own, True)
                    finally:
                        subprocess.run([*maintenance, f"DROP DATABASE {name} WITH (FORCE)"], check=True, capture_output=True, text=True)
            print(f"{kind}: two programs claimed every row once")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    main()
