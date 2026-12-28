"""kscript db: write, run, undo and check migrations, and open a SQLite file of another program.

    python3 -B tests/database_command.py KSCRIPT SERVICES

Set KSCRIPT_TEST_POSTGRES to a disposable empty PostgreSQL database to include it.
"""

import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

import newer

ROOT = Path(__file__).resolve().parents[1]
HEAD = 'import "kscript/orm" as orm\nimport "kscript/database" as database\n'
FIRST = """
orm Author { id: orm.Id, name: string(unique), books: orm.HasMany<Book> }
orm Book { id: orm.Id, author_id: Author.Id(cascade), title: string, pages: int?, note: string? = null, tags: orm.ManyToMany<Tag> }
orm Tag { id: orm.Id, name: string, books: orm.ManyToMany<Book> }
"""
# A renamed field, a new required one, another delete rule, one that is no
# longer empty, one that is unique now, and a new table.
SECOND = """
orm Author { id: orm.Id, name: string(unique), born: int, books: orm.HasMany<Book> }
orm Book { id: orm.Id, author_id: Author.Id, title: string(unique), pages: int = 7, text: string? = null, tags: orm.ManyToMany<Tag> }
orm Tag { id: orm.Id, name: string = "it's \\"new\\" \\{tag\\} \\\\", books: orm.ManyToMany<Book> }
orm Loan { id: orm.Id, book_id: Book.Id?(setNull) = null }
"""
ROWS = """
let ada = Author->create(name: "Ada")
let dune = Book->create(author_id: ada.id, title: "Dune", pages: null, note: "worm")
Book->create(author_id: ada.id, title: "Emma", pages: 3)
let tag = Tag->create(name: "old")
Book->link(dune.id, .tags, tag.id)
"""
# What a C# program left behind: its own history, a pivot, names in another
# style, a table that no step can say, and a view.
FOREIGN = """
CREATE TABLE "kscript_migrations" ("name" TEXT NOT NULL PRIMARY KEY, "applied_at" TEXT NOT NULL);
INSERT INTO kscript_migrations VALUES ('first', '2025-01-01T00:00:00Z');
CREATE TABLE "users" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "email" TEXT NOT NULL COLLATE NOCASE, "name" TEXT, "active" INTEGER DEFAULT 1 NOT NULL, "score" REAL DEFAULT 0.5 NOT NULL, "created_at" TEXT NOT NULL);
CREATE UNIQUE INDEX "ux_users_email" ON "users" ("email");
CREATE TABLE "posts" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "user_id" INTEGER NOT NULL, "title" TEXT DEFAULT 'It''s' NOT NULL, CONSTRAINT "fk_posts_user" FOREIGN KEY ("user_id") REFERENCES "users" ("id") ON DELETE CASCADE);
CREATE INDEX "ix_posts_user_id" ON "posts" ("user_id");
CREATE TABLE "post_tag" ("post_id" INTEGER NOT NULL, "tag" TEXT NOT NULL, PRIMARY KEY ("post_id", "tag"), FOREIGN KEY ("post_id") REFERENCES "posts" ("id") ON DELETE CASCADE);
CREATE TABLE "Odd Name" ("a" BLOB, "b" INTEGER GENERATED ALWAYS AS (length("a")) VIRTUAL);
CREATE VIEW "names" AS SELECT name FROM users;
INSERT INTO users (email, name, active, created_at) VALUES ('A@x.test', 'Ada', 1, '2025-01-01'), ('b@x.test', NULL, 0, '2025-01-02');
INSERT INTO posts (user_id, title) VALUES (1, 'One'), (2, 'Two');
DELETE FROM posts WHERE id = 2;
INSERT INTO post_tag VALUES (1, 'x');
INSERT INTO "Odd Name" (a) VALUES (x'0102');
"""
USERS = """
orm User { id: orm.Id, email: string(unique), name: string?, active: bool = true, score: float = 0.5, created_at: string, posts: orm.HasMany<Post> }
orm Post { id: orm.Id, user_id: User.Id(cascade), title: string = "It's", views: int = 0 }
"""


class Project:
    def __init__(self, cli, provider, work, database):
        self.cli, self.work = cli, work
        dependencies = {}
        for slug in ("service", "sql", "orm", "migration", "database"):
            folder = f"kscript-{slug}"
            shutil.copytree(ROOT / "libraries" / folder, work / folder)
            newer.loosen(work / folder)
            dependencies[f"kscript/{slug}"] = {"path": folder}
            if slug in ("sql", "orm", "database"):
                dependencies[f"kscript/{slug}"]["service"] = True
        (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}))
        self.service = Path(shutil.copy2(provider, work))
        config = work / "kscript-services.json"
        config.touch(mode=0o600)
        config.write_text(json.dumps({"database": database}))
        self.env = dict(os.environ, KSCRIPT_HOME=str(work / "home"))
        for name in ("KSCRIPT_TEST_POSTGRES", "KSCRIPT_ENV", "CI"):
            self.env.pop(name, None)
        self.files = work / "database" / "migrations"

    def models(self, source):
        # The command never runs what the program itself does.
        (self.work / "main.kscript").write_text(f'{HEAD}{source}\nthrow Missing "the program ran"\n', encoding="utf-8")
        self.source = source

    def start(self, *words, service=True):
        grant = ["--service", self.service] if service else []
        return subprocess.Popen([self.cli, "db", *words, *grant], cwd=self.work, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)

    def finish(self, *words, service=True):
        process = self.start(*words, service=service)
        output, problems = process.communicate(timeout=120)
        return process.returncode, output, problems

    def watched(self, *words):
        """As `finish`, for a person at a terminal: the errors of the command are one."""
        ours, theirs = os.openpty()
        read = []

        def drain():
            while True:
                try:
                    chunk = os.read(ours, 4096)
                except OSError:  # Linux says so when the other end is gone.
                    return
                if not chunk:
                    return
                read.append(chunk)

        process = subprocess.Popen([self.cli, "db", *words, "--service", self.service], cwd=self.work, env=self.env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=theirs,
                                   text=True, start_new_session=True)
        os.close(theirs)
        thread = threading.Thread(target=drain)
        thread.start()
        output, _ = process.communicate(timeout=120)
        thread.join(timeout=30)
        os.close(ours)
        return process.returncode, output, b"".join(read).decode("utf-8", "replace")

    def db(self, *words, code=0, service=True):
        found, output, problems = self.finish(*words, service=service)
        assert found == code, (words, output, problems)
        return json.loads(output)["result"]

    def run(self, source, *extra):
        (self.work / "app.kscript").write_text(f"{HEAD}{self.source}\n{source}\n", encoding="utf-8")
        for words in (["lock", "app.kscript"], ["app.kscript", "--service", self.service, "--locked"]):
            done = subprocess.run([self.cli, *words], cwd=self.work, env=self.env, capture_output=True, text=True, timeout=120)
            assert done.returncode == 0, done
        return done.stdout.strip()

    def last(self):
        return max(self.files.iterdir()).read_text(encoding="utf-8")


def migrations(project, postgres):
    project.models(FIRST)
    assert project.db("make", service=False)["files"] == ["database/migrations/0001_create_tables.kscript"]
    project.db("check", "--models", service=False)
    project.db("check", code=1)
    project.db("migrate", "--plan")
    project.db("check", code=1)
    assert project.db("migrate")["files"] == []
    project.db("check")
    project.run(ROWS)
    show = "echo Author->rows(9)->toJson()\necho Book->rows(9)->toJson()\necho Tag->rows(9)->toJson()\necho Tag->with([.books])->rows(9)[0].books.items->map(fn(item: Book): int => item.id)"
    before = project.run(show)

    project.models(SECOND)
    project.db("check", "--models", code=1, service=False)
    # Nobody but the person knows what these two mean.
    refused = project.db("make", code=1, service=False)
    assert refused["files"] == [] and len(list(project.files.iterdir())) == 1
    project.db("make", "--rename", "books.note=books.text", code=1, service=False)
    # A number for a column that can be empty, so the rows there now fit.
    made = project.db("make", "second", "--rename", "books.note=books.text", "--fill", "authors.born=1900", service=False)
    assert made["files"] == ["database/migrations/0002_second.kscript"]
    project.db("check", "--models", service=False)
    project.db("status")

    # Stopped in the middle: a slow step after the change of every table.
    digits = ", ".join(f"({digit})" for digit in range(10))
    slow = ("SELECT pg_sleep(60)::text AS slept" if postgres else
            f"WITH d(i) AS (VALUES {digits}) SELECT count(*) AS found FROM {', '.join('d AS ' + name for name in 'abcdefghjk')}")
    waiting = project.files / "0003_slow.kscript"
    waiting.write_text('import "kscript/migration" as migration\nexport migration slow {\n    up() {\n'
                       '        create("halfway") { numberedId() }\n'
                       f'        statement("CREATE TABLE copied AS {slow}")\n    }}\n    down() {{ drop("halfway") }}\n}}\n', encoding="utf-8")
    process = project.start("migrate")
    time.sleep(2)
    assert process.poll() is None, process.communicate()
    os.killpg(process.pid, 9)
    process.communicate()
    # The server needs a moment to notice that the program is gone.
    for _ in range(20):
        finished, _, _ = project.finish("status")
        if finished == 0:
            break
        time.sleep(1)
    found = project.run("echo database.status()->toJson()")
    assert json.loads(found) == {"version": 1, "waiting": ["0002_second", "0003_slow"]}, found
    waiting.unlink()
    project.db("migrate")
    project.db("check")
    after = project.run("echo Author->find(1)?.born\necho Book->rows(9)->map(fn(item: Book): list => [item.text, item.pages])->toJson()\necho Tag->create().name")
    assert after.split("\n") == ["1900", '[["worm",7],[null,3]]', 'it\'s "new" {tag} \\'], after

    # Undone with every row, once someone says that the new field may go.
    project.db("rollback", code=1)
    project.db("check")
    project.db("rollback", "--plan", "--lose", "authors.born")
    project.db("rollback", "--lose", "authors.born")
    project.models(FIRST)
    project.run("Tag->delete(2)")
    changed = project.run(show)
    # The empty number got a value, and that is not undone.
    assert changed == before.replace('"pages":null', '"pages":7'), (before, changed)

    # A list from code runs, and a program that was built has the files in it.
    project.models(SECOND)
    (project.work / "app.kscript").write_text(HEAD + 'echo database.status().waiting->join(",")\necho database.migrate()\necho database.rollback(lose: ["authors.born"])\necho database.migrate()\n')
    built = project.work / "app"
    for words in (["lock", "app.kscript"], ["build", "app.kscript", "--out", built]):
        done = subprocess.run([project.cli, *words], cwd=project.work, env=project.env, capture_output=True, text=True)
        assert done.returncode == 0, done
    shutil.move(project.files, project.work / "away")
    done = subprocess.run([built, "--service", project.service], cwd=project.work, env=project.env, capture_output=True, text=True)
    assert (done.returncode, done.stdout) == (0, "0002_second\n2\n1\n2\n"), done
    shutil.move(project.work / "away", project.files)

    # A file in the wrong place, and one that changed after it ran.
    early = project.files / "0001_a.kscript"
    early.write_text('import "kscript/migration" as migration\nexport migration a { create("early") { numberedId() } }\n')
    project.db("status", code=1)
    project.db("migrate", code=1)
    early.unlink()
    second = project.files / "0002_second.kscript"
    kept = second.read_text(encoding="utf-8")
    second.write_text(kept.replace("fill(1900)", "fill(1901)"), encoding="utf-8")
    project.db("migrate", code=1)
    second.write_text(kept, encoding="utf-8")
    project.db("check")

    # A person waits longer for a large table than a program for its query.
    if postgres:
        slept = project.files / "0003_slept.kscript"
        slept.write_text('import "kscript/migration" as migration\nexport migration slept { up() { statement("CREATE TABLE slept AS SELECT pg_sleep(6)::text AS slept") }; down() { drop("slept") } }\n')
        project.db("migrate")
        project.db("rollback", "--lose", "slept")
        slept.unlink()

    # A field, a table and a many-to-many table that go.
    project.models(SECOND.replace(", tags: orm.ManyToMany<Tag>", "").replace(", books: orm.ManyToMany<Book>", "").replace(", text: string? = null", "").split("orm Loan")[0])
    project.db("make", "--drop", "books.text", "--drop", "book_tag", service=False)
    assert "down()" in project.last() and "loans" not in project.last()
    project.db("migrate", code=1)
    project.db("migrate", "--lose", "books.text", code=1)
    project.db("check", code=1)
    project.db("migrate", "--lose", "books.text", "--lose", "book_tag")
    project.db("check")
    project.db("rollback")
    project.db("migrate")

    # A table with a new name keeps its rows.
    held = project.run("echo Tag->rows(9)->toJson()")
    assert held != "[]"
    project.models(project.source.replace("Tag", "Label"))
    project.db("make", "named", "--rename", "tags=labels", service=False)
    project.db("migrate")
    assert project.run("echo Label->rows(9)->toJson()") == held
    project.db("rollback")
    project.db("migrate")
    project.db("check")

    # One that a row stops leaves everything as it was, and says which.
    (project.files / "0005_checked.kscript").write_text('import "kscript/migration" as migration\nexport migration checked { table("books") { bigInteger("pages")->check("pages > 5")->change() } }\n')
    failed = project.db("migrate", code=1)
    assert "0005_checked" in failed["text"]
    project.db("status")
    assert project.run("echo Book->count()") == "2"
    project.run('Book->update(2, pages: 6)')
    project.db("migrate")

    project.db("fresh", code=1)
    assert project.run("echo Book->count()") == "2"
    project.db("fresh", "--plan", "--lose", "all")
    assert project.run("echo Book->count()") == "2"
    project.db("fresh", "--lose", "all")
    assert project.run("echo Book->count()") == "0"
    project.db("rollback", "--steps", "9", code=1)
    project.db("rollback", "--steps", "5")
    project.db("unknown", code=2)
    project.db("migrate", "--unknown", code=2)

    # A statement that is wrong: its file, its place in it and a code, going up
    # and going back, and nothing of the database's own text. CI is as strict.
    wrong = project.files / "0006_wrong.kscript"

    def stopped(up, down, *words, told=True):
        wrong.write_text('import "kscript/migration" as migration\nexport migration wrong {\n'
                         f'    up() {{ create("extra") {{ numberedId() }}; statement("{up}") }}\n'
                         f'    down() {{ drop("extra"); statement("{down}") }}\n}}\n', encoding="utf-8")
        # The database's own text is for a person who watches, beside the
        # result. It can quote a row, so a pipe, a log and CI do not get it.
        ran = [(project.finish, False)]
        if hasattr(os, "openpty"):
            ran.append((project.watched, told))
        for run, shown in ran:
            found, output, problems = run(*words)
            said = json.loads(output)["result"]["text"]
            assert found == 1 and "0006_wrong" in said and "sql_no_table" in said and re.search(r"\b2\b", said), said
            assert "elsewhere" not in said and "no such" not in said and "does not exist" not in said, said
            assert ("elsewhere" in problems) == shown, problems

    fine, bad, nothing = "UPDATE extra SET id = id", "UPDATE elsewhere SET id = id", "UPDATE books SET id = id WHERE id < 0"
    stopped(bad, nothing, "migrate")
    for name, value in (("KSCRIPT_ENV", "ci"), ("CI", "true")):
        project.env[name] = value
        stopped(bad, nothing, "migrate", told=False)
        del project.env[name]

    def write(up, down):
        text = wrong.read_text(encoding="utf-8")
        start = text.index("    up() {")
        wrong.write_text(text[:start] + f'    up() {{ create("extra") {{ numberedId() }}; statement("{up}") }}\n'
                         f'    down() {{ drop("extra"); statement("{down}") }}\n}}\n', encoding="utf-8")

    write(fine, bad)
    project.db("migrate")
    said = project.db("rollback", code=1)["text"]
    assert "0006_wrong" in said and "sql_no_table" in said and re.search(r"\b2\b", said) and "elsewhere" not in said, said
    # Leave the database empty: on PostgreSQL the next project has the same one.
    write(fine, nothing)
    project.db("fresh", "--lose", "all")
    project.db("rollback", "--steps", "6")


def careful(project):
    """What a person did not ask for, or did not know, is never lost."""
    # Each starts from the first migration and what it made.
    def started(changes):
        project.db("fresh", "--lose", "all")
        project.run(ROWS)
        project.models(changes)
        return {file.name for file in project.files.iterdir()}

    def write(name, text):
        (project.files / f"{name}.kscript").write_text(f'import "kscript/migration" as migration\nexport migration {name.split("_")[1]} {{ {text} }}\n', encoding="utf-8")

    project.models(FIRST)
    project.db("make", service=False)
    project.db("migrate")
    renamed = FIRST.replace(', note: string? = null', "").replace("name: string(unique),", "name: string(unique), bio: string? = null,")
    files = started(renamed)
    for words in (
        # A value cannot move to another table, or onto something that is there.
        ("--rename", "books.note=authors.bio"), ("--rename", "books.note=books.title"), ("--rename", "books=authors"),
        ("--rename", "books=shelf.books"), ("--drop", "book.note"), ("--drop", "books.nota"),
    ):
        project.db("make", *words, code=1, service=False)
    project.models(FIRST.replace("title: string,", "title: string, sold: bool,"))
    project.db("make", "--fill", "books.sold=yes", code=1, service=False)
    # A type that changed is a change, also when no step can do it.
    project.models(FIRST.replace("title: string,", "title: int,"))
    project.db("make", code=1, service=False)
    project.db("check", "--models", code=1, service=False)
    project.db("check", code=1)
    assert {file.name for file in project.files.iterdir()} == files

    # A table that others point to: their rows stay, whatever was said yes to.
    project.models(FIRST)
    write("0002_parent", 'up() { drop("authors") }; down() { create("authors") { numberedId(); text("name")->unique() } }')
    project.db("migrate", "--lose", "authors", code=1)
    assert project.run("echo Book->count()") == "2"
    # A column and an index that only a statement() knows.
    write("0002_parent", 'up() { statement("ALTER TABLE books ADD COLUMN own TEXT DEFAULT 5"); statement("CREATE UNIQUE INDEX one_own ON books (title) WHERE id > 1") }; down() { statement("DROP INDEX one_own"); statement("ALTER TABLE books DROP COLUMN own") }')
    project.db("migrate")
    write("0003_wide", 'table("books") { text("title")->nullable()->change() }')
    if project.sqlite:
        project.db("migrate", code=1)
        with sqlite3.connect(project.sqlite) as found:
            assert found.execute("SELECT DISTINCT own FROM books").fetchall() == [("5",)]
        write("0003_wide", 'up() { statement("ALTER TABLE books DROP COLUMN own"); table("books") { text("title")->nullable()->change() } }; down() { statement("ALTER TABLE books ADD COLUMN own TEXT DEFAULT 5") }')
        project.db("migrate", "--lose", "wide")
        with sqlite3.connect(project.sqlite) as found:
            assert found.execute("SELECT count(*) FROM sqlite_schema WHERE name = 'one_own'").fetchone() == (1,)
    else:
        project.db("migrate")
    project.db("status")


# A service that passes every frame on, and says that the database is on
# another machine. A real one needs a second machine and TLS.
ELSEWHERE = """#!{python}
import struct, subprocess, sys
real = subprocess.Popen([{service!r}], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

def frame(stream):
    head = stream.read(4)
    return head + stream.read(struct.unpack("<I", head)[0]) if len(head) == 4 else b""

while asked := frame(sys.stdin.buffer):
    real.stdin.write(asked)
    real.stdin.flush()
    got = frame(real.stdout)
    if b"sql.status" in asked:
        body = got[4:].replace(struct.pack("<I", 5) + b"local", struct.pack("<I", 6) + b"remote")
        got = struct.pack("<I", len(body)) + body
    sys.stdout.buffer.write(got)
    sys.stdout.buffer.flush()
"""


def confirmed(project, count):
    """Nothing fills or empties a database on another machine unless a person says so."""
    if os.name == "nt":
        return
    local = project.service
    folder = project.work / "elsewhere"
    folder.mkdir(mode=0o700)
    remote = folder / "kscript-services"
    remote.write_text(ELSEWHERE.format(python=sys.executable, service=str(local)), encoding="utf-8")
    remote.chmod(0o700)
    for words in (("seed",), ("seed", "1_first"), ("migrate", "--seed"), ("fresh", "--seed", "--lose", "all")):
        project.service = remote
        project.db(*words, code=1)
        project.service = local
        assert project.run(count) == "0", words
    project.service = remote
    project.db("seed", "--plan")
    project.service = local
    assert project.run(count) == "0"
    project.service = remote
    project.db("seed", "1_first", "--production")
    project.service = local
    assert project.run(count) == "1"
    project.db("fresh", "--lose", "all")


def seeders(project):
    """The files of database/seeders fill the database, in the order of their names."""
    (project.work / "models.kscript").write_text('import "kscript/orm" as orm\nexport orm Book { id: orm.Id, title: string(unique) }\n', encoding="utf-8")
    project.models('import "./models.kscript" { Book }')
    project.db("make", service=False)
    folder = project.work / "database" / "seeders"
    folder.mkdir(parents=True)

    def seeder(name, work):
        (folder / f"{name}.kscript").write_text(
            'import "kscript/database" as seeder\nimport "kscript/orm" as orm\nimport "../../models.kscript" { Book }\n\n'
            f'export seeder {name.split("_")[1]} {{\n    fn run() {{ {work} }}\n}}\n', encoding="utf-8")

    seeder("2_later", 'if Book->count() == 0 => throw Missing "the first did not run"; Book->create(title: "Emma")')
    seeder("1_first", 'Book->create(title: "Dune")')
    count = "echo Book->count()"
    # A PostgreSQL database holds what an earlier project left.
    project.db("fresh", "--lose", "all")
    assert project.run(count) == "0"
    confirmed(project, count)

    said = project.db("seed", "--plan")["text"]
    assert said.index("1_first") < said.index("2_later") and project.run(count) == "0", said
    said = project.db("seed")["text"]
    assert said.index("1_first") < said.index("2_later") and project.run(count) == "2", said
    # The first one that fails stops the run, and says which.
    said = project.db("seed", code=1)["text"]
    assert "1_first" in said and "2_later" not in said and project.run(count) == "2", said

    # Empty again and filled again, with one command.
    extra = 'Book->create(title: "Persuasion")\n' + count
    assert project.run(extra) == "3"
    assert "1_first" in project.db("fresh", "--plan", "--seed", "--lose", "all")["text"]
    assert project.run(count) == "3"
    project.db("fresh", "--seed", "--lose", "all")
    assert project.run(count) == "2"

    project.db("fresh", "--lose", "all")
    project.db("seed", "1_first")
    assert project.run(count) == "1"
    for words in (("seed", "1_nothing"), ("seed", "1_first", "2_later"), ("seed", "--seed"), ("status", "--seed")):
        project.db(*words, code=1 if words == ("seed", "1_nothing") else 2)
    assert project.run(count) == "1"
    assert project.run('echo database.seed("2_later")->join(",")\necho Book->count()') == "2_later\n2"

    # Not into tables that are not up to date.
    (project.files / "0002_later.kscript").write_text('import "kscript/migration" as migration\nexport migration later { create("later") { numberedId() } }\n', encoding="utf-8")
    project.db("fresh", "--plan", "--lose", "all")
    project.db("seed", code=1)
    assert project.run('try { database.seed() } catch MigrationError as failure { echo failure.code }') == "waiting"
    assert project.run(count) == "2"
    # One migration and then the seeders, also when nothing waits.
    project.db("migrate", "--seed", code=1)
    project.db("check")
    project.db("fresh", "--lose", "all")
    project.db("migrate", "--seed")
    assert project.run(count) == "2"

    # Never in production, also with an empty database that a seed could fill.
    project.db("fresh", "--lose", "all")
    project.env["KSCRIPT_ENV"] = "prod"
    found, output, _ = project.finish("seed")
    assert found != 0 and "KS_TOOL_ENVIRONMENT" in output, output
    del project.env["KSCRIPT_ENV"]
    assert project.run(count) == "0"
    project.db("rollback", "--steps", "2")


def stepped(project):
    """A migration names a seeder, and one `db migrate` runs it at that place, once."""
    (project.work / "models.kscript").write_text('import "kscript/orm" as orm\nexport orm Book { id: orm.Id, title: string }\n', encoding="utf-8")
    project.models('import "./models.kscript" { Book }')
    project.db("make", service=False)
    folder = project.work / "database" / "seeders"
    folder.mkdir(parents=True)

    def seeder(name, work):
        (folder / f"{name}.kscript").write_text(
            'import "kscript/database" as seeder\nimport "kscript/orm" as orm\nimport "../../models.kscript" { Book }\n\n'
            f'export seeder {name} {{\n    fn run() {{ {work} }}\n}}\n', encoding="utf-8")

    def migration(file, name, steps):
        (project.files / f"{file}.kscript").write_text(
            f'import "kscript/migration" as migration\nexport migration {name} {{ {steps} }}\n', encoding="utf-8")

    seeder("titles", 'Book->create(title: "Dune")')
    seeder("sample", 'Book->create(title: "Emma")')
    migration("0002_titles", "titles", 'seed("titles")')
    migration("0003_later", "later", 'create("later") { numberedId() }')
    count = "echo Book->count()"
    project.db("fresh", "--lose", "all")
    assert project.run(count) == "1"
    project.db("migrate")
    assert project.run(count) == "1"
    # Only the other seeder fills the database.
    project.db("seed")
    assert project.run(count) == "2"

    project.db("rollback", "--steps", "2")
    assert project.run(count) == "2"
    said = project.db("migrate", "--plan")["text"]
    assert "titles" in said and project.run(count) == "2", said
    # A failure stops there. What ran stays, and the next run goes on from that step.
    seeder("titles", 'throw Missing "no titles"')
    said = project.db("migrate", code=1)["text"]
    assert "titles" in said and project.run("echo database.status().version") == "1", said
    seeder("titles", 'Book->create(title: "Dune")')
    project.db("migrate")
    assert project.run(count) == "3" and project.run("echo database.status().version") == "3"

    # In a program too.
    project.db("rollback", "--steps", "2")
    assert project.run("database.migrate()\n" + count) == "4"

    # A name that no file has is refused before anything runs.
    project.db("rollback", "--steps", "2")
    migration("0002_titles", "titles", 'seed("nothing")')
    project.db("migrate", code=1)
    assert project.run("echo database.status().version") == "1"
    migration("0002_titles", "titles", 'seed("titles"); create("more") { numberedId() }')
    project.db("migrate", code=1)
    migration("0002_titles", "titles", 'seed("titles")')
    assert project.run("echo database.status().version") == "1"


def emails(project):
    """An email column keeps one row for each address, in any letter case."""
    project.models("orm Person { id: orm.Id, address: string(unique), name: string = \"\" }")
    project.db("make", service=False)
    # One PostgreSQL database serves every scenario, so start with none of their tables.
    project.db("fresh", "--lose", "all")
    project.run('let a = Person->create(address: "Ann@books.test")\nlet b = Person->create(address: "ann@books.test")')
    project.models("orm Person { id: orm.Id, address: email(unique), name: string = \"\" }")
    project.db("make", "lowered", service=False)
    assert 'lower: ["address"]' in project.last(), project.last()
    # Two spellings stand there: nothing runs, and the rows are named by key only.
    said = project.db("migrate", code=1)["text"]
    assert "persons" in said and "1 and 2" in said and "books.test" not in said.lower(), said
    project.db("check", code=1)
    project.run('let gone = Person->delete(2)')
    project.db("migrate")
    project.db("check")
    project.db("check", "--models", service=False)
    taken = ('fn again(): bool {\n    let made = Person->create(address: "ANN@books.test") catch Validation => return true\n'
             '    return false\n}\necho again()\necho Person->findBy(address: "ANN@BOOKS.TEST")?.id')
    assert project.run(taken) == "true\n1"
    project.db("rollback")
    project.db("migrate")
    assert project.run(taken) == "true\n1"
    # SQLite copies the table for this change, and the index goes with it.
    project.models("orm Person { id: orm.Id, address: email(unique), name: string? = null }")
    project.db("make", "optional", service=False)
    project.db("migrate")
    project.db("check")
    assert project.run(taken) == "true\n1"
    # The flag goes, so the lower index goes too.
    project.models("orm Person { id: orm.Id, address: email, name: string = \"\" }")
    project.db("make", "open", service=False)
    project.db("migrate")
    project.db("check")
    both = 'let made = Person->create(address: "ANN@books.test")\necho Person->where(address: "ann@BOOKS.test")->count()'
    assert project.run(both) == "2"


def searched(project, path):
    """On SQLite a program makes no view (09-107), and lists none of the tables that a search keeps."""
    project.models('import "kscript/sql" as sql\norm Note { id: orm.Id, text: string }')
    project.db("make", service=False)
    project.db("fresh", "--lose", "all")
    project.db("make", "view", "--empty", service=False)
    own = max(project.files.iterdir())
    name = own.read_text(encoding="utf-8").split("export migration ")[1].split()[0]
    own.write_text(f'import "kscript/migration" as migration\n\nexport migration {name} {{\n'
                   '    up() { statement("CREATE VIEW texts AS SELECT text FROM notes") }\n'
                   '    down() { statement("DROP VIEW texts") }\n}\n', encoding="utf-8")
    refused = ('fn made(): string {\n    let version = database.migrate() catch MigrationError => return err.code\n'
               '    return "ran"\n}\necho made()')
    assert project.run(refused) == "invalid_sql"
    with contextlib.closing(sqlite3.connect(path)) as theirs, theirs:
        assert theirs.execute("SELECT count(*) FROM sqlite_schema WHERE type = 'view'").fetchone() == (0,)
        theirs.execute("CREATE VIRTUAL TABLE found USING fts5(text)")
    assert project.run("echo sql.tables()->join(\",\")") == "found,notes"
    assert project.run('echo sql.hasTable("found_data")') == "false"


def marks(cli):
    """Whether this compiler marks the provider of `kscript db`, as views on SQLite need."""
    return b"KSCRIPT_OPERATOR_MIGRATION" in Path(cli).read_bytes()


def seeded_views(project, postgres):
    """What a migration after a seeder makes goes with a fresh start, and comes back (09-107)."""
    (project.work / "models.kscript").write_text('import "kscript/orm" as orm\nexport orm Book { id: orm.Id, title: string }\n', encoding="utf-8")
    project.models('import "kscript/sql" as sql\nimport "./models.kscript" { Book }')
    project.db("make", service=False)
    seeders = project.work / "database" / "seeders"
    seeders.mkdir(parents=True)
    (seeders / "titles.kscript").write_text(
        'import "kscript/database" as seeder\nimport "kscript/orm" as orm\nimport "../../models.kscript" { Book }\n\n'
        'export seeder titles {\n    fn run() { Book->create(title: "Dune") }\n}\n', encoding="utf-8")

    def migration(name, up, down=""):
        body = f"    up() {{ {up} }}\n    down() {{ {down} }}\n" if down else f"    {up}\n"
        (project.files / f"{name}.kscript").write_text(
            f'import "kscript/migration" as migration\n\nexport migration {name.split("_", 1)[1]} {{\n{body}}}\n', encoding="utf-8")

    # The second view reads no table, so dropping the tables does not take it.
    up = 'statement("CREATE VIEW titles AS SELECT title FROM books"); statement("CREATE VIEW one AS SELECT 1 AS n")'
    down = 'statement("DROP VIEW titles"); statement("DROP VIEW one")'
    # PostgreSQL has its trigger bodies in functions, and no fts5.
    if postgres:
        up += ('; statement("CREATE OR REPLACE FUNCTION shout() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN NEW.title := upper(NEW.title); RETURN NEW; END; $$")'
               '; statement("CREATE TRIGGER added BEFORE INSERT ON books FOR EACH ROW EXECUTE FUNCTION shout()")')
        down += '; statement("DROP TRIGGER added ON books"); statement("DROP FUNCTION shout()")'
    else:
        up += ('; statement("CREATE VIRTUAL TABLE found USING fts5(title)")'
               '; statement("CREATE TRIGGER added AFTER INSERT ON books BEGIN INSERT INTO found (title) VALUES (new.title); END")')
        down += '; statement("DROP TRIGGER added"); statement("DROP TABLE found")'
    migration("0002_titles", 'seed("titles")')
    migration("0003_views", up, down)
    count = 'echo sql.query("SELECT count(*) AS n FROM titles").rows[0].n'
    # The second time the view is there when fresh starts.
    for turn in ("first", "second", "third"):
        # One run of a command is one marked change: what follows a seeder may need the next run.
        project.finish("fresh", "--lose", "all")
        project.db("migrate")
        assert project.run(count) == "1", turn
        project.db("check")


def adopted(project, path):
    connection = sqlite3.connect(path)
    connection.executescript(FOREIGN)
    connection.close()
    os.chmod(path, 0o600)
    original = path.read_bytes()

    def rows():
        with sqlite3.connect(path) as found:
            names = [row[0] for row in found.execute("SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '_kscript_%'")]
            return {name: found.execute(f'SELECT * FROM "{name}" ORDER BY 1').fetchall() for name in names}

    held = rows()
    project.models(USERS)
    # Nothing touches a file that nobody handed over.
    for words in (["status"], ["migrate"], ["check"], ["fresh", "--lose", "all"]):
        project.db(*words, code=1)
    assert path.read_bytes() == original
    # Stopped before the file was written: the next run goes on.
    project.db("adopt")
    shutil.rmtree(project.files)
    assert project.db("adopt")["files"] == ["database/migrations/0001_existing.kscript"]
    copies = [found for found in path.parent.iterdir() if found.name.startswith(path.name + ".")]
    assert len(copies) == 1 and rows() == held
    with sqlite3.connect(copies[0]) as copy:
        assert copy.execute("SELECT count(*) FROM users").fetchone() == (2,)
    project.db("status")
    project.db("adopt", code=1)
    project.db("make", service=False)
    project.db("migrate")
    project.db("check")
    assert project.run('echo User->where(.email == "A@x.test")->rows(1)[0].name\necho Post->create(user_id: 1).id') == "Ada\n3"
    # Undone, the tables are as they were found.
    project.db("rollback", "--lose", "posts.views")
    found = rows()
    assert found.pop("posts") == [(1, 1, "One"), (3, 1, "It's")] and held.pop("posts") and found == held
    # The first migration makes the same database elsewhere.
    path.unlink()
    project.db("migrate")
    assert set(rows()) == set(held) | {"posts"}
    # Two copies of one file never replace each other, and a broken one is left alone.
    path.unlink()
    path.write_bytes(original)
    os.chmod(path, 0o600)
    shutil.rmtree(project.files)
    project.db("adopt")
    assert len([found for found in path.parent.iterdir() if found.name.startswith(path.name + ".")]) == 2
    path.write_bytes(original[: len(original) // 2])
    project.db("adopt", code=1)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    binary, services = (Path(argument).resolve(strict=True) for argument in sys.argv[1:3])
    if not newer.understands(binary):
        raise SystemExit
    for kind, url in (("SQLite", None), ("PostgreSQL", os.environ.get("KSCRIPT_TEST_POSTGRES"))):
        if kind == "SQLite" or url:
            with tempfile.TemporaryDirectory() as folder:
                place = Path(folder).resolve()
                migrations(Project(binary, services, place, url or str(place / "app.db")), bool(url))
            with tempfile.TemporaryDirectory() as folder:
                place = Path(folder).resolve()
                project = Project(binary, services, place, url or str(place / "app.db"))
                project.sqlite = None if url else place / "app.db"
                careful(project)
            with tempfile.TemporaryDirectory() as folder:
                place = Path(folder).resolve()
                seeders(Project(binary, services, place, url or str(place / "app.db")))
            with tempfile.TemporaryDirectory() as folder:
                place = Path(folder).resolve()
                stepped(Project(binary, services, place, url or str(place / "app.db")))
            with tempfile.TemporaryDirectory() as folder:
                place = Path(folder).resolve()
                emails(Project(binary, services, place, url or str(place / "app.db")))
            if not url:
                with tempfile.TemporaryDirectory() as folder:
                    place = Path(folder).resolve()
                    searched(Project(binary, services, place, str(place / "app.db")), place / "app.db")
            if marks(binary):
                with tempfile.TemporaryDirectory() as folder:
                    place = Path(folder).resolve()
                    seeded_views(Project(binary, services, place, url or str(place / "app.db")), bool(url))
            print(f"{kind}: migrations were written, run, stopped and undone with every row")
    with tempfile.TemporaryDirectory() as folder:
        place = Path(folder).resolve()
        adopted(Project(binary, services, place, str(place / "app.db")), place / "app.db")
    print("SQLite: a file of another program was taken over with every row")
