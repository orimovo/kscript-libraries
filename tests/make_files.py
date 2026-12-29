"""What `kscript make` writes, with the packages it writes for.

Run `python3 -B tests/make_files.py KSCRIPT SERVICES [postgresql://...]`. Every file must compile,
read as the formatter writes it, and pass the test beside it. One set of files
then answers requests on the VM and as a built program. Needs no network and no
account. `--quick` tries fewer combinations.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import itertools
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse

import newer
from web import HOST, listening, send

ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = ROOT / "libraries"
PLAIN = {
    "kscript/component", "kscript/database", "kscript/migration", "kscript/orm", "kscript/policy",
    "kscript/routes", "kscript/test", "kscript/test-app",
}
MAIN = 'import "kscript/routes" as routes\n\nbootstrap {\n    routes("routes/web.kscript")\n}\n'
API = MAIN.replace("}\n", '    routes("routes/api.kscript", prefix: "/api")\n}\n')
WEB = 'import "kscript/routes" as routes\n\nfn home(): string => "home"\n\nroutes {\n    get("/", home)\n}\n'
# Only the import matters: it is how a project shows that it has sign-in.
SIGNED = (
    'import "kscript/auth" as auth\nimport "kscript/routes" as routes\n\n'
    'fn home(user: auth.User?): string => user == null ? "home" : "hello"\n\nroutes {\n    get("/", home)\n}\n'
)
PARTS = ["--migration", "--policy", "--controller", "--seeder", "--component"]
MODELS = {
    "plain": ("Book", ["title:string", "pages:int"]),
    "every type": ("Category", [
        "name:string(unique)", "count:int?", "price:float = 1.5", "live:bool", "mail:email", "code:uuid?",
        "size:Size", "note:hidden string = \"kept back\"", "short:slug",
    ]),
    "relation": ("Box", ["label:string", "author:Author"]),
    "relation that may be empty": ("LineItem", ["label:string?", "author:Author?"]),
    "to itself": ("Folder", ["name:string", "parent:Folder?"]),
    "nothing required": ("Draft", ["text:string?", "words:int = 0"]),
}
tried = {}
COUNTING = threading.Lock()
# The sets of flags run in this many named shares.
SHARES = 4


def count(what):
    with COUNTING:
        tried[what] = tried.get(what, 0) + 1


def together(try_one, cases):
    """Cases with a project of their own run beside each other. Every case runs, then a failure is raised."""
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        for running in [pool.submit(try_one, *case) for case in cases]:
            running.result()


def closure(names):
    found, pending = {}, list(names)
    while pending:
        name = pending.pop()
        if name not in found:
            folder = LIBRARIES / name.replace("/", "-")
            found[name] = folder
            pending += json.loads((folder / "kscript.json").read_text(encoding="utf-8")).get("dependencies", {})
    return found


class Project:
    def __init__(self, cli, provider, root, main=MAIN, web=WEB, packages=PLAIN):
        self.cli, self.provider, self.root = cli, provider, root
        root.mkdir()
        deps = {}
        for name, folder in closure(packages).items():
            shutil.copytree(folder, root / "packages" / folder.name)
            newer.loosen(root / "packages" / folder.name)
            deps[name] = {"path": f"packages/{folder.name}"}
            if name in ("kscript/sql", "kscript/orm", "kscript/database", "kscript/auth"):
                deps[name]["service"] = True
            if name == "kscript/routes":
                deps[name]["listen"] = True
            if name.startswith("kscript/test"):
                deps[name]["labels"] = ["dev", "ci"]
        self.put("kscript.json", json.dumps({"schemaVersion": 1, "main": "main.kscript", "dependencies": deps}))
        self.put("main.kscript", main)
        self.put("routes/web.kscript", web)
        if main == API:
            self.put("routes/api.kscript", WEB.replace("/", "/health", 3).replace("kscript/health", "kscript/"))

    def put(self, file, text):
        path = self.root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def read(self, file):
        return (self.root / file).read_text(encoding="utf-8")

    def run(self, *args, status=0):
        done = subprocess.run([self.cli, *args, "--json"], cwd=self.root, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=300)
        assert (done.returncode == 0) == (status == 0), (args, done.stdout[-3000:], done.stderr[-2000:])
        data = json.loads(done.stdout)
        return data["result"] if status == 0 else data["diagnostics"][0]

    def files(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def make(self, *args):
        """Makes files, and holds the promises that every one of them has."""
        before = self.files()
        result = self.run("make", *args)
        after = self.files()
        assert set(result["files"]) == {f for f in set(after) - set(before)}, (args, result["files"])
        for file, old in before.items():
            if old != after[file]:
                assert file.endswith(".lock") or file in {c["file"] for c in result["changed"]}, file
                if file.endswith(".kscript"):
                    lines = iter(after[file].splitlines())
                    assert all(line in lines for line in old.splitlines()), (args, file)
        for file in result["files"]:
            shown = self.run("fmt", file, "--env", "dev")
            assert shown["formatted"] == self.read(file), (args, file, shown["formatted"], self.read(file))
            count("files that the formatter leaves alone")
        return result

    def test(self, files):
        self.run("lock", "main.kscript", "--env", "dev")
        self.run("lock", "--tests")
        result = self.run("test", "--service", self.provider, "--temp-data")
        assert result["failed"] == 0 and result["passed"] == files, result
        count("runs of the tests that were written")


def models(cli, provider, work, quick=False, world=None, kind=None):
    """Every kind of field in every kind of project, and the commands after that."""
    worlds = [("one route file", MAIN, WEB, PLAIN), ("with an API", API, WEB, PLAIN),
              ("with sign-in", MAIN, SIGNED, PLAIN | {"kscript/auth"})]
    def one(number, main, web, packages, name, fields):
        project = Project(cli, provider, work / f"all-{number}", main, web, packages)
        project.make("model", "Author", "name:string")
        project.make("enum", "Size", "--values", "small,big")
        result = project.make("model", name, *fields, "--all")
        assert len(result["files"]) == 7, result["files"]
        assert [c["routes"] for c in result["changed"] if c["routes"]] == [5], result["changed"]
        target = "routes/api.kscript" if main == API else "routes/web.kscript"
        assert target in {c["file"] for c in result["changed"]}
        project.test(1)
        # A second model, a route with its handler, and a controller for the first model.
        result = project.make("model", "Pen", "ink:string", "--all")
        assert "kscript lock --env dev" not in result["next"], result["next"]
        project.make("route", "/pens/:pen/ink", "--to", "pens.ink")
        project.make("controller", "Writers", "--model", "Author")
        project.make("route", "/plain/:id<int>", "--to", "plain.show", "--name", "plain")
        project.test(3)
        count("models with everything, and three commands after them")

    cases = [(at, main, web, packages, name, fields) for at, (title, main, web, packages) in enumerate(worlds)
             for what, (name, fields) in MODELS.items()
             if not quick or (title, what) in {("one route file", "every type"), ("with sign-in", "relation")}]
    together(one, [(number, *case) for number, (at, *case) in enumerate(cases)
                   if world in (None, at) and (kind is None or case[3] == MODELS[kind][0])])


def flags(cli, provider, work, quick=False, share=0):
    """Every set of flags, first shown and then written, and the rest added later."""
    picks = [()] if quick else list(itertools.chain.from_iterable(
        itertools.combinations(PARTS, n) for n in range(len(PARTS) + 1)))

    def one(number, parts):
        project = Project(cli, provider, work / f"part-{number}")
        dry = project.files()
        shown = project.run("make", "model", "Book", "title:string", "--dry-run", *parts)
        assert project.files() == dry, parts
        made = project.make("model", "Book", "title:string", *parts)
        assert made["files"] == shown["files"] and all(made[k] == shown[k] for k in ("changed", "next", "notes")), parts
        if "--controller" in parts:
            project.test(1)
        # The parts that were left out fit in afterwards.
        rest = {"--policy": ("policy", "Book"), "--controller": ("controller", "Books"),
                "--seeder": ("seeder", "Books"), "--component": ("component", "BookCard")}
        for flag, (kind, title) in rest.items():
            if flag not in parts:
                project.make(kind, title, "--model", "Book")
        project.test(1)
        count("sets of flags")

    together(one, list(enumerate(picks))[share::SHARES])


def pages(cli, provider, work):
    """The view, the component and the route that shows a page."""
    project = Project(cli, provider, work / "pages")
    project.make("view", "AboutPage", 'title:string = "About"', "pages:int = 3")
    project.make("component", "BookCard", "title:string", "price:float?")
    project.make("route", "/about", "--view", "AboutPage", "--name", "about")
    project.make("controller", "Pens", "--functions", "index,show_all")
    project.make("route", "/pens", "--resource", "pens")
    found = project.run("make", "route", "/pens", "--to", "pens.show_all", status=1)
    assert found["code"] == "KS_MAKE" and found["path"] == "/pens", found
    project.make("route", "/pens/create", "--to", "pens.show_all")
    project.run("lock", "main.kscript", "--env", "dev")
    with listening([cli, "serve", "main.kscript", "--port", "0", "--env", "dev"], project.root) as (_, address):
        status, body = call(address, "GET", "/about")
        assert status == 200 and "<h1>About</h1>" in body and "<p>Pages: 3</p>" in body, body
        assert call(address, "GET", "/pens/create") == (200, "show_all")


# The commands with libraries in docs/scaffolding.md of kscript-lang, as printed.
GUIDE = """
kscript make model Author name:string
kscript make model Book title:string "pages:int = 100" "price:float?" author:Author --all
kscript make view About "title:string = \\"About\\""
kscript make controller Pens --functions index,show_all
kscript make route /books/:book/cover --to books.cover
kscript make route "/loans/:id<int>" --to loans.show
kscript make route /about --view About --name about
kscript make route /pens --resource pens
kscript make route /health --to health.show --api
"""


def guide(cli, provider, work):
    project = Project(cli, provider, work / "guide")
    for line in GUIDE.strip().splitlines():
        project.make(*shlex.split(line)[2:])
        count("commands of the guide")
    project.test(1)
    # Every model that a file imports is there, so the database can start empty.
    assert project.run("db", "make")["files"] == [], "the migration lacks something"
    # The lines that the command prints work as they are, in that order.
    project = Project(cli, provider, work / "next")
    folder = work / "service"
    folder.mkdir()
    service = Path(shutil.copy2(provider, folder))
    config = folder / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"database": str(folder / "app.db")}), encoding="utf-8")
    lines = project.make("model", "Book", "title:string", "--all")["next"]
    assert len(lines) == 6, lines
    for line in lines:
        words = [str(service) if word == "local" else word for word in shlex.split(line)[1:]]
        if words[0] == "serve":
            with listening([cli, *words, "--port", "0"], project.root) as (_, address):
                assert call(address, "GET", "/books")[0] == 200
        else:
            project.run(*words)
        count("lines that say what comes next")


def composed(cli, provider, work):
    """A model with fields that another struct declares, one of them hidden."""
    project = Project(cli, provider, work / "composed")
    stamped = "export struct Stamped {\n    edition: int%s\n    pin: hidden string = \"0000\"\n}\n"
    project.put("types/stamped.kscript", stamped % "")
    project.put("models/print.kscript", 'import "kscript/orm" as orm\nimport "../types/stamped.kscript" { Stamped }\n\n'
                "export orm Print(exposed) with [Stamped] {\n    id: orm.Id\n    title: string\n}\n")
    before = project.files()
    # A request could not set the edition, so no print could ever be saved.
    project.run("make", "controller", "Prints", "--model", "Print", status=1)
    assert project.files() == before
    count("refusals")
    project.put("types/stamped.kscript", stamped % " = 1")
    result = project.make("controller", "Prints", "--model", "Print")
    assert len(result["notes"]) == 2, result
    assert "pin" not in "".join(project.read(file) for file in result["files"])
    project.test(1)


def policies(cli, provider, work):
    """A route never opens what the policy of its model closes."""
    project = Project(cli, provider, work / "policies", packages=PLAIN | {"kscript/auth"})
    # A policy with a longer name is not the one of the book.
    project.make("model", "BookStore", "title:string", "--policy")
    project.make("model", "Book", "title:string", "--policy")
    file, routes = "policies/book.kscript", "routes/web.kscript"
    policy = project.read(file)
    assert "(strict: true)" in policy
    # Only a strict policy makes the compiler look for its guards.
    policy = policy.replace("(strict: true)", "")

    def guards(*args):
        project.make(*args)
        return [line.rpartition("->can(")[2].rstrip(")").rpartition(".")[2] if "->can(" in line else None
                for line in project.read(routes).splitlines() if "ooks" in line and "import" not in line]

    for ability in ("view", "create", "update", "delete"):
        project.put(file, "\n".join(line for line in policy.split("\n") if f"fn {ability}(" not in line))
        before = project.files()
        found = project.run("make", "controller", "Books", "--model", "Book", status=1)
        assert found["code"] == "KS_MAKE" and found["word"] == ability, found
        assert project.files() == before
        count("refusals")
    project.put(file, policy)
    assert guards("controller", "Books", "--model", "Book") == [None, "view", "create", "update", "delete"]
    before = project.files()
    found = project.run("make", "route", "/other-books", "--resource", "books", status=1)
    assert found["word"] == "books" and project.files() == before, found
    for method, path, handler, ability in [
        ("post", "/more-books", "store", "create"), ("DELETE", "/old-books/:book", "destroy", "delete"),
        ("PATCH", "/books/:book", "update", "update"), ("Get", "/books/:book/cover", "cover", "view"),
    ]:
        assert guards("route", path, "--method", method, "--to", f"books.{handler}")[-1] == ability, path
        count("routes that ask a policy")
    # Nothing to ask: the command says so where the request may change something.
    assert project.make("route", "/import-books", "--method", "post", "--to", "books.load")["notes"]
    assert not project.make("route", "/all-books", "--to", "books.all")["notes"]
    # All of it compiles.
    project.run("lock", "main.kscript", "--env", "dev")


def answers(cli, provider, work):
    """A policy may answer differently for a new row and for one that is there. The written test knows, and the notes too."""
    def one(number, opened):
        project = Project(cli, provider, work / f"answers-{number}")
        project.make("model", "Book", "title:string", "--policy", "--migration")
        policy = project.read("policies/book.kscript").splitlines()
        assert sum(line.endswith("=> false") for line in policy) == 3
        project.put("policies/book.kscript", "\n".join(
            line.replace("=> false", "=> true") if any(f"fn {name}(" in line for name in opened) else line for line in policy) + "\n")
        # Whoever may change something is worth a word, and nobody is not.
        assert bool(project.make("controller", "Books", "--model", "Book")["notes"]) == bool(opened), opened
        project.test(1)
        count("policies with another answer")

    together(one, enumerate([(), ("create", "update", "delete"), ("update",), ("create",), ("create", "delete")]))


def refusals(cli, provider, work):
    """Refused, and every file as it was."""
    project = Project(cli, provider, work / "refused")
    project.make("model", "Author", "name:string")
    project.put("models/locked.kscript", 'import "kscript/orm" as orm\n\nexport orm Locked(exposed) {\n'
                '    id: orm.Id\n    secret: hidden string\n}\n')
    before = project.files()
    for args, word in [
        (("model", "Book", "author:Nobody"), "Nobody"),
        (("model", "Book", "authors:list<Author>"), "authors: list<Author>"),
        (("model", "Book", "author:Author", "author_id:int"), "author_id"),
        (("model", "Book", "parent:Book"), "parent: Book"),
        (("model", "Book", "tags:list<string>"), "tags:list<string>"),
        (("model", "Book", "data:map"), "data:map"),
        (("model", "Book", "either:string|int"), "either:string|int"),
        (("model", "Book", "title?:string"), "title?:string"),
        (("model", "Book", "title:string", "--everything"), "--everything"),
        (("controller", "Books", "--model", "Book"), "Book"),
        (("controller", "Locked", "--model", "Locked"), "secret"),
        (("controller", "Books", "--model", "Author", "--functions", "a"), "--functions"),
        (("route", "/a", "--to", "a.b", "--resource", "a"), "--resource"),
        (("route", "/a", "--view", "Nothing"), "Nothing"),
    ]:
        found = project.run("make", *args, status=1)
        assert found["code"] == "KS_MAKE" and found.get("word") == word, (args, found)
        assert project.files() == before, args
        count("refusals")
    for args in [("model", "Author", "name:string"), ("model", "Book", "id:int"),
                 ("model", "Book", *[f"f{i}:int" for i in range(65)])]:
        project.run("make", *args, status=1)
        assert project.files() == before, args
        count("refusals")
    # What the rows of a new column that must have a value get is a question for a
    # person, and the command answers nothing by itself.
    project = Project(cli, provider, work / "questions")
    project.make("model", "Pen", "ink:string", "--migration")
    project.put("models/pen.kscript", project.read("models/pen.kscript").replace("ink: string", "ink: string\n    nib: int"))
    before = project.files()
    found = project.run("make", "model", "Book", "title:string", "--migration", status=1)
    assert found["code"] == "KS_MAKE" and found["questions"], found
    assert project.files() == before
    count("refusals")


def libraries(cli, provider, work):
    """A project without the packages: named with their rights, added only when told."""
    catalogue = work / "catalogue.json"
    if not os.environ.get("KSCRIPT_CATALOG"):
        print("::warning title=Skipped test::Skipped: set KSCRIPT_CATALOG to try a project without the packages")
        return
    newer.catalogue(catalogue)
    os.environ["KSCRIPT_CATALOG"] = str(catalogue)
    project = Project(cli, provider, work / "bare", main='echo "ready"\n', packages=())
    shutil.rmtree(project.root / "routes")
    before = project.files()
    found = project.run("make", "model", "Book", "title:string", status=1)
    assert found["code"] == "KS_MAKE" and "kscript/orm" in {i["package"] for i in found["libraries"]}, found
    assert found["rights"]["kscript/orm"] == ["service"], found
    assert project.files() == before
    result = project.run("make", "model", "Book", "title:string", "--add")
    assert result["files"] == ["models/book.kscript"], result
    deps = json.loads(project.read("kscript.json"))["dependencies"]
    rights = {name: sorted(k for k, v in spec.items() if v is True) for name, spec in deps.items()}
    assert {n: r for n, r in rights.items() if r} == found["rights"], rights
    assert not (project.root / "kscript.lock").exists()
    project.run("lock", "models/book.kscript", "--env", "dev")
    count("projects without the packages")


def questions(cli, provider, work):
    """At a terminal the command asks for the name and the fields."""
    if os.name == "nt":
        print("::warning title=Skipped test::Skipped: the questions need a POSIX terminal")
        return
    import pty
    import select
    project = Project(cli, provider, work / "asked")
    env = {k: v for k, v in os.environ.items() if k != "CI"}

    def talk(args, lines):
        ours, theirs = pty.openpty()
        with subprocess.Popen([cli, "make", *args], cwd=project.root, stdin=theirs, stdout=theirs, stderr=theirs,
                              env=env, close_fds=True) as child:
            os.close(theirs)
            seen, sent = b"", 0
            while select.select([ours], [], [], 60)[0]:
                try:
                    part = os.read(ours, 4096)
                except OSError:
                    break
                if not part:
                    break
                seen += part
                # Each question ends with a colon and a space.
                # A newer compiler also asks for flags after the name. None is chosen.
                if seen.endswith(b"Flags (Enter for none): "):
                    os.write(ours, b"\n")
                    seen = b""
                elif seen.endswith(b": ") and sent < len(lines):
                    os.write(ours, lines[sent].encode() + b"\n")
                    sent += 1
                    seen = b""
            os.close(ours)
            assert child.wait(timeout=60) == 0, seen
        assert sent == len(lines), (sent, seen)

    talk(["model"], ["Book", "title:string", "pages", "pages:int = 3", ""])
    text = project.read("models/book.kscript")
    assert "    title: string\n    pages: int = 3\n}" in text, text
    talk(["type", "Card"], ["name:string", ""])
    assert "    name: string\n}" in project.read("types/card.kscript")
    # Fields that were typed already are not asked again.
    talk(["type", "Quick", "a:int"], [])
    count("talks at a terminal")


def call(address, method, path, data=None, **headers):
    payload = b"" if data is None else data.encode() if isinstance(data, str) else json.dumps(data).encode()
    fields = {"Content-Type": "application/json", "Content-Length": len(payload), **headers}
    lines = "".join(f"{k}: {v}\r\n" for k, v in fields.items())
    raw = send(address, f"{method} {path} HTTP/1.1\r\n".encode() + HOST + lines.encode() + b"\r\n" + payload)
    head, _, body = raw.partition(b"\r\n\r\n")
    return int(head.split()[1]), body.decode()


SEED = """import "kscript/auth" as auth

auth.register("ada@example.test", "a long enough secret")
let session = auth.login("ada@example.test", "a long enough secret")
if session != null { echo session.token }
"""


def requests(address, base):
    """What the written controller answers, and what it never does."""
    good = {"name": "Tea", "live": True, "mail": "tea@example.test", "size": "small", "short": "tea"}
    status, body = call(address, "POST", base, good)
    assert status == 201, body
    row = json.loads(body)
    assert (row["count"], row["price"], row["code"]) == (None, 1.5, None), row
    key = f"{base}/{row['id']}"
    everything = [body]
    # A hidden field is not in an answer, and a body does not set it.
    status, body = call(address, "POST", base, {**good, "name": "Two", "note": "typed in", "id": 99})
    everything.append(body)
    if status == 201:
        assert json.loads(body)["id"] != 99, body
    everything.append(call(address, "GET", base)[1])
    status, body = call(address, "PUT", key, {**good, "name": "Tea \u00e9 \U0001f375", "count": -5,
                                             "price": 0.5, "code": "0f8fad5b-d9cb-469f-a165-70867728950e"})
    everything.append(body)
    assert status == 200 and json.loads(body)["count"] == -5, body
    assert json.loads(body)["name"] == "Tea \u00e9 \U0001f375", body
    status, body = call(address, "PUT", key, {**good, "count": None})
    everything.append(body)
    assert status == 200 and json.loads(body)["count"] is None, body
    # The model has a default, so null is the same as leaving the field out.
    status, body = call(address, "PUT", key, {**good, "price": None})
    assert status == 200 and json.loads(body)["price"] == 0.5, body
    status, body = call(address, "POST", base, {**good, "name": "Four", "price": None})
    assert status == 201 and json.loads(body)["price"] == 1.5, body
    for change in [{"name": None}, {"name": 3}, {"size": "huge"}, {"mail": "no"}, {"live": "yes"}, {"price": "x"},
                   {"count": 1.5}, {"count": "x"}, {"code": "no"}, {"short": "A b"}]:
        status, body = call(address, "POST", base, {**good, "name": "Three", **change})
        assert status == 422, (change, status, body)
        everything.append(body)
    for raw in ["", "{", "[]", "null", "{}"]:
        assert call(address, "POST", base, raw)[0] in (400, 422), raw
    # The name is unique.
    assert call(address, "POST", base, good)[0] == 422
    for missing in ["0", "-1", "999", "x", "1.5", "9223372036854775808", "%00"]:
        for method in ("GET", "PUT", "DELETE"):
            status = call(address, method, f"{base}/{missing}", good if method == "PUT" else None)[0]
            assert status in (400, 404, 422), (method, missing, status)
    for i in range(25):
        assert call(address, "POST", base, {**good, "name": f"n{i}"})[0] == 201
    first, second = (json.loads(call(address, "GET", f"{base}?page={page}")[1]) for page in (1, 2))
    rows = [next(v for v in data.values() if isinstance(v, list)) for data in (first, second)]
    assert len(rows[0]) == 20 and 0 < len(rows[1]) < 20, (first, second)
    for page in ("", "0", "-1", "x", "99999999999999999999"):
        assert call(address, "GET", f"{base}?page={page}")[0] in (200, 400, 422), page
    assert call(address, "DELETE", key) == (204, "")
    assert call(address, "GET", key)[0] == 404
    assert "note" not in "".join(everything) and "kept back" not in "".join(everything), everything


def empty_postgres(url, name):
    """A new database on the server of this address."""
    subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-c", f"CREATE DATABASE {name}", url], check=True, timeout=30)
    return urllib.parse.urlsplit(url)._replace(path=f"/{name}").geturl()


def guests(cli, provider, project):
    """Without sign-in a guest reads and changes nothing, on both executors. Then the owner opens the policies."""
    exe = project.root.with_suffix(".closed")
    project.run("lock", "main.kscript")
    project.run("lock", "main.kscript", "--env", "dev")
    project.run("build", "main.kscript", "--out", exe, "--locked")
    folder = project.root.with_name(f"{project.root.name}-closed")
    folder.mkdir()
    service = Path(shutil.copy2(provider, folder))
    config = folder / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"database": str(folder / "app.db")}), encoding="utf-8")
    project.run("db", "migrate", "--service", str(service))
    for command in ([exe, "--serve", "--listen", "127.0.0.1:0", "--service", str(service)],
                    [cli, "serve", "main.kscript", "--port", "0", "--service", str(service), "--locked"]):
        with listening(command, project.root) as (_, address):
            assert call(address, "GET", "/api/books")[0] == 200
            for method, path in (("POST", "/api/books"), ("POST", "/api/categories")):
                for data in ({"title": "A", "author_id": 1}, {}):
                    assert call(address, method, path, data)[0] == 403, (method, path, data)
        count("programs in which a guest changed nothing")
    for policy in (project.root / "policies").glob("*.kscript"):
        text = policy.read_text(encoding="utf-8")
        assert text.count("=> false") == 3, text
        policy.write_text(text.replace("=> false", "=> true"), encoding="utf-8")


def served(cli, provider, work, postgres=None, only=None):
    """The files on both executors, with a database that stays."""
    apps = []
    if only in (None, "guests"):
        name, fields = MODELS["every type"]
        project = Project(cli, provider, work / "served", API)
        project.make("enum", "Size", "--values", "small,big")
        project.make("model", name, *fields, "--all")
        project.make("model", "Author", "name:string", "--migration", "--controller")
        project.make("model", "Book", "title:string", "author:Author", "--all")
        guests(cli, provider, project)
        apps.append((project, False))
    if only in (None, "signed"):
        signed = Project(cli, provider, work / "signed", MAIN, SIGNED, PLAIN | {"kscript/auth"})
        signed.make("model", "Book", "title:string", "--all")
        signed.put("seed.kscript", SEED)
        apps.append((signed, True))
    for app, signs_in in apps:
        app.run("lock", "main.kscript")
        app.run("lock", "main.kscript", "--env", "dev")
        exe = app.root.with_suffix(".exe")
        app.run("build", "main.kscript", "--out", exe, "--locked")
        for native, server in itertools.product((False, True), (None, postgres) if postgres else (None,)):
            folder = app.root.with_name(f"{app.root.name}-{native}-{server is not None}")
            folder.mkdir()
            service = Path(shutil.copy2(provider, folder))
            config = folder / "kscript-services.json"
            config.touch(mode=0o600)
            database = empty_postgres(server, f"make_{app.root.name}_{native}".lower()) if server else str(folder / "app.db")
            config.write_text(json.dumps({"database": database, "identity": str(folder / "people.db")}), encoding="utf-8")
            app.run("db", "migrate", "--service", str(service))
            for _ in range(2):
                app.run("db", "seed", "--service", str(service))
            token = None
            if signs_in:
                app.run("lock", "seed.kscript")
                token = app.run("run", "seed.kscript", "--service", str(service))["output"].strip()
                assert token
            app.run("lock", "main.kscript")
            grants = ["--service", str(service)]
            command = [exe, "--serve", "--listen", "127.0.0.1:0", *grants] if native else [
                cli, "serve", "main.kscript", "--port", "0", *grants, "--locked"]
            with listening(command, app.root) as (_, address):
                if token:
                    who = {"Authorization": f"Bearer {token}"}
                    assert call(address, "GET", "/books/1")[0] == 200
                    for method, path, data in [("POST", "/books", {"title": "A"}), ("PUT", "/books/1", {"title": "A"}),
                                               ("DELETE", "/books/1", None)]:
                        assert call(address, method, path, data)[0] == 401, (method, path)
                        status = call(address, method, path, data, Authorization="Bearer nobody")[0]
                        assert status == 401, (method, path, status)
                        status, body = call(address, method, path, data, **who)
                        assert status in (200, 201, 204), (method, path, status, body)
                else:
                    requests(address, "/api/categories")
                    # The seeder ran twice and made one book.
                    books = json.loads(call(address, "GET", "/api/books")[1])
                    assert len(next(v for v in books.values() if isinstance(v, list))) == 1, books
                    # Its author stays while the book points to it.
                    assert call(address, "DELETE", "/api/authors/1")[0] == 409
                    status, body = call(address, "POST", "/api/books", {"title": "A", "author_id": 77})
                    assert status == 422, (status, body)
                    assert call(address, "DELETE", "/api/books/1")[0] == 204
                    assert call(address, "DELETE", "/api/authors/1")[0] == 204
            count(f"programs that answered, {'built' if native else 'on the VM'}, with {'PostgreSQL' if server else 'SQLite'}")


def named(postgres, quick):
    """The same checks in smaller pieces, each with a name for `--only`."""
    found = parts(postgres, quick)
    for long in ("served", "models"):
        del found[long]
    for app in ("guests", "signed"):
        found[f"served-{app}"] = partial(served, postgres=postgres, only=app)
    for at, world in enumerate(("plain", "api", "signed")):
        for kind in MODELS:
            found[f"models-{world}-{kind.replace(' ', '-')}"] = partial(models, quick=quick, world=at, kind=kind)
    return found


def parts(postgres, quick):
    return {"refusals": refusals, "questions": questions, "pages": pages, "guide": guide,
            "composed": composed, "policies": policies, "answers": answers,
            "served": partial(served, postgres=postgres), "libraries": libraries,
            "models": partial(models, quick=quick),
            # Each share of the sets of flags has a name of its own.
            **{f"flags-{share + 1}": partial(flags, quick=quick, share=share) for share in range(SHARES)}}


def main():
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    if sys.argv[1:] == ["--list"]:
        print(*named(None, False))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("postgres", nargs="?", help="also serve with new databases on this server, made with psql")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--only", choices=named(None, False), help="one of the names that --list prints")
    args = parser.parse_args()
    cli, provider = str(args.kscript.resolve(strict=True)), str(args.provider.resolve(strict=True))
    os.environ.pop("KSCRIPT_ENV", None)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        os.environ["KSCRIPT_HOME"] = str(work / "home")
        (work / "probe").mkdir()
        (work / "probe/kscript.json").write_text('{"schemaVersion": 1, "dependencies": {}}', encoding="utf-8")
        probe = subprocess.run([cli, "make", "type", "Card", "a:int", "--json"], cwd=work / "probe", capture_output=True)
        if probe.returncode != 0:
            print("::warning title=Skipped test::Skipped: kscript make with fields needs the next KScript release")
            return
        chosen = [named(args.postgres, args.quick)[args.only]] if args.only else parts(args.postgres, args.quick).values()
        for part in chosen:
            part(cli, provider, work)
    print("Verified " + "; ".join(f"{n} {what}" for what, n in tried.items()))


if __name__ == "__main__":
    main()
