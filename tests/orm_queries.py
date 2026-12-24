"""Count the queries a relation or a page costs, however many rows are read.

Run `python3 -B tests/orm_queries.py KSCRIPT SERVICES`. A proxy stands in for
the service, passes every byte on and keeps a copy, in which the reads are counted.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PROXY = """#!{python}
import os, subprocess, sys
real = subprocess.Popen([{service!r}, *sys.argv[1:]], stdin=subprocess.PIPE)
# The host may stop the service as soon as the program ends, so keep nothing.
with open({log!r}, "ab", buffering=0) as log:
    while part := os.read(0, 65536):
        log.write(part)
        real.stdin.write(part)
        real.stdin.flush()
real.stdin.close()
sys.exit(real.wait())
"""
MODELS = """import "kscript/sql" as sql
import "kscript/orm" as orm

orm User(table: "users") { id: orm.Id, posts: orm.HasMany<Post>, profile: orm.HasOne<Profile>, teams: orm.ManyToMany<Team> }
orm Post(table: "posts") { id: orm.Id, author: User.Id, notes: orm.HasMany<Note> }
orm Note(table: "notes") { id: orm.Id, post: Post.Id }
orm Profile(table: "profiles") { id: orm.Id, user: User.Id }
orm Team(table: "teams") { id: orm.Id, users: orm.ManyToMany<User> }
"""
SETUP = """
let dialect = sql.dialect()
let tables = [User->schema(dialect), Post->schema(dialect), Note->schema(dialect), Profile->schema(dialect), Team->schema(dialect)]
assert(sql.migrate([sql.migration(1, [tables, User->linkSchema(dialect)]->flatten(), ["DROP TABLE users"])]).ok)
Team->create({id: 1})
for id in 1..61 {
    User->create({id: id})
    Post->create({id: id, author: id})
    Note->create({id: id, post: id})
    Profile->create({id: id, user: id})
    User->link(id, .teams, 1)
}
"""


def check(cli, provider, work):
    deps = {}
    for slug in ("service", "sql", "orm"):
        shutil.copytree(ROOT / "libraries" / f"kscript-{slug}", work / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    deps["kscript/sql"]["service"] = deps["kscript/orm"]["service"] = True
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"database": str(work / "queries.db")}), encoding="utf-8")
    log = work / "requests"
    proxy = work / "proxy"
    proxy.write_text(PROXY.format(python=sys.executable, service=str(service), log=str(log)), encoding="utf-8")
    proxy.chmod(0o700)
    entry = work / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(work / "home"))

    def run(source, through):
        entry.write_text(MODELS + source, encoding="utf-8")
        for args in (["lock", entry.name], ["run", entry.name, "--service", through, "--locked"]):
            proc = subprocess.run([cli, *args], cwd=work, env=env, capture_output=True, text=True, timeout=120)
            assert proc.returncode == 0, (source, proc)
        return json.loads(proc.stdout)["result"]["output"]

    def queries(source):
        log.unlink(missing_ok=True)
        output = run(source, proxy)
        return log.read_bytes().count(b"sql.query"), output

    run(SETUP + 'echo "ready"', service)
    every = "User->with([.posts, .profile, .teams])"
    for size in (1, 60):
        # The rows, then one query for each named relation.
        shown = f"let page: list<User> = {every}->page({size}).rows\nfor user in page {{ assert(user.posts->all().length == 1 and user.profile->one() != null and user.teams->all().length == 1) }}\necho page.length"
        assert queries(shown) == (4, str(size)), size
        # A relation that was not named costs nothing, and reading its field does not load it.
        bare = f"let page: list<User> = User->with([.posts])->page({size}).rows\nfor user in page {{ assert(not user.teams.loaded) }}\necho page.length"
        assert queries(bare) == (2, str(size)), size
        # A second level costs one more, not one for each row of the first.
        deep = f"let page: list<User> = User->with([.posts], from: Post->latest()->with([.notes]))->page({size}).rows\nfor user in page {{ for post in user.posts->all() {{ assert(post.notes->all().length == 1) }} }}\necho page.length"
        assert queries(deep) == (3, str(size)), size
    assert queries(f"echo {every}->find(1).ok") == (4, "true")
    # No rows, so nothing to look up.
    assert queries(f"echo {every}->find(99).ok") == (1, "true")
    # The total and the rows. A page after the last reads no rows.
    assert queries("echo User->paginate(20, page: 3).items.length") == (2, "20")
    assert queries("echo User->paginate(20, page: 9).items.length") == (1, "0")
    # A record that breaks a rule never reaches the database.
    log.unlink()
    assert run("echo User->create({id: 0}).code", proxy) == "check" and not log.exists()
    print("Each relation costs one query for all rows")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check(args.kscript.resolve(strict=True), args.provider.resolve(strict=True), Path(tmp).resolve())
