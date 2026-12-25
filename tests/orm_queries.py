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

import newer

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
MODELS = """import "kscript/orm" as orm
import "kscript/database" as database

orm User { id: orm.Id, posts: orm.HasMany<Post>, profile: orm.HasOne<Profile>, teams: orm.ManyToMany<Team> }
orm Post { id: orm.Id, author_id: User.Id, author: orm.BelongsTo<User>, notes: orm.HasMany<Note> }
orm Note { id: orm.Id, post_id: Post.Id, post: orm.BelongsTo<Post> }
orm Profile { id: orm.Id, user_id: User.Id }
orm Team { id: orm.Id, users: orm.ManyToMany<User> }
"""
SETUP = """
let version = database.migrate([database.tables([User, Post, Note, Profile, Team])])
let team = Team->create({})
for id in 1..61 {
    let user = User->create({})
    let post = Post->create(author_id: user.id)
    Note->create(post_id: post.id)
    Profile->create(user_id: user.id)
    let linked = User->link(user.id, .teams, team.id)
}
"""


def check(cli, provider, work):
    deps = {}
    for slug in ("service", "sql", "orm", "migration", "database"):
        shutil.copytree(ROOT / "libraries" / f"kscript-{slug}", work / f"kscript-{slug}")
        newer.loosen(work / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    for slug in ("sql", "orm", "database"):
        deps[f"kscript/{slug}"]["service"] = True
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
        shown = f"let users = {every}->rows({size})\nfor user in users {{ assert(user.posts->all().length == 1 and user.profile->one() != null and user.teams->all().length == 1) }}\necho users.length"
        assert queries(shown) == (4, str(size)), size
        # A relation that was not named costs nothing, and reading its field does not load it.
        bare = f"let users = User->with([.posts])->rows({size})\nfor user in users {{ assert(not user.teams.loaded) }}\necho users.length"
        assert queries(bare) == (2, str(size)), size
        # A second level costs one more, not one for each row of the first.
        deep = f"let users = User->with([.posts, .posts.notes])->rows({size})\nfor user in users {{ for post in user.posts->all() {{ assert(post.notes->all().length == 1) }} }}\necho users.length"
        assert queries(deep) == (3, str(size)), size
        # The record a field points to is one query for the whole list, also on the way up.
        up = f"let notes = Note->with([.post.author])->rows({size})\nfor note in notes {{ let post = note.post->one() ?? throw NotFound \"post\"\nassert(post.author->one() != null) }}\necho notes.length"
        assert queries(up) == (3, str(size)), size
    assert queries(f"echo {every}->find(1) != null") == (4, "true")
    # No rows, so nothing to look up.
    assert queries(f"echo {every}->find(99) != null") == (1, "false")
    # The total and the rows. A page after the last reads no rows.
    assert queries("echo User->paginate(20, page: 3).items.length") == (2, "20")
    assert queries("echo User->paginate(20, page: 9).items.length") == (1, "0")
    # A write gives the row back without a second question.
    assert queries("echo Post->create(author_id: 1).author_id") == (0, "1")
    # A record that breaks a rule never reaches the database.
    log.unlink()
    broken = "fn raw(value: any): any => value\nlet post = Post->create(raw({author_id: 0})) catch Type => null\necho post"
    assert run(broken, proxy) == "null" and not log.exists()
    print("Each relation costs one query for all rows")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    if not newer.understands(args.kscript.resolve(strict=True)):
        raise SystemExit
    with tempfile.TemporaryDirectory() as tmp:
        check(args.kscript.resolve(strict=True), args.provider.resolve(strict=True), Path(tmp).resolve())
