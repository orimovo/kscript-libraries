"""Every export with `Self` in its signature, and what it does with a hidden and a `private set` field.

    python3 -B tests/self_exports.py KSCRIPT SERVICE

An export without a row below fails the check, so a new one cannot ship
before somebody decides its answers.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
LIBS = ROOT / "libraries"

MODELS = '''import "kscript/orm" as orm
export orm User { id: orm.Id, name: string(unique), password: hidden string? = null, role: private set string = "user", updated_at: orm.UpdatedAt?, notes: orm.HasMany<Note> }
export orm Note { id: orm.Id, user_id: User.Id }
export fn ownCreate(): User => User->create(name: "own", role: "admin")
export fn ownUpsert(): User => User->upsert({name: "own", role: "admin"}, .name)
export fn ownUpdate(): User => User->update(1, role: "admin")
export fn ownUpdateAll(): User? {
    User->where(id: 1)->updateAll(role: "admin")
    return User->find(1)
}
export fn ownClaim(): list<User> => User->where(id: 1)->claim(1, {role: "admin"})
export fn ownFake(): list<User> => User->fake(1, {role: "admin"})
export fn ownWhere(): int => User->where(role: "user")->count()
export fn ownFind(): User? => User->findBy(role: "user")
'''

HEAD = '''import "kscript/sql" as sql
import "kscript/orm" as orm
import "kscript/migration" as migration
import "kscript/database" as database
import "./models.kscript" as m
database.migrate([database.tables([m.User, m.Note])])
m.User->create(name: "ann", password: "first")
fn raw(v: any): any => v
fn covered(u: m.User): string => u.password == null ? "none" : u.password->isHidden() ? "hidden" : "plain"
fn shown(u: m.User?): string => u == null ? "no row" : "{u.role} {covered(u)}"
fn each(rows: list<m.User>): string => rows->map(fn(u) => shown(u))->join(", ")
'''

# Data that a program did not write: a request or a JSON text.
DATA = '''struct Secret { name: string, password: string }
struct Power { role: string }
let secret: Secret = '{"name":"ann","password":"given"}'->parseJson()
let power: Power = '{"role":"admin"}'->parseJson()
let hid: map = '{"name":"bob","password":"given"}'->parseJson()
let priv: map = '{"name":"bob","role":"admin"}'->parseJson()
'''


def prints(body, *lines):
    return (body, list(lines))


def refused(body, code):
    return (DATA + body, code)


def partial(call):
    """An export that takes `Self.Partial`: data does not get in, whatever it is."""
    return [
        refused("echo " + call.format("raw(hid)"), "KS_TYPE"),
        refused("echo " + call.format("raw(priv)"), "KS_TYPE"),
        refused("echo " + call.format("secret"), "KS_HIDDEN"),
        refused("echo " + call.format("power"), "KS_PRIVATE"),
    ]


def record(call):
    """An export that takes a whole record: data never becomes one."""
    return [
        refused("echo " + call.format("hid->set('id', 1)"), "KS_HIDDEN"),
        refused("echo " + call.format("priv->set('id', 1)"), "KS_HIDDEN"),
    ]


def rows(call, want):
    """An export that only gives rows back: the hidden field comes back hidden."""
    return [prints("echo " + call, want)]


def named(call):
    return refused("echo " + call, "KS_PRIVATE")


# One list of cases for each export of kscript/orm with `Self` or `Self.Partial`.
ORM = {
    "create": [
        refused("echo m.User->create(secret)", "KS_HIDDEN"),
        named("m.User->create(name: 'x', role: 'admin')"),
        prints("echo shown(m.ownCreate())", "admin none"),
        prints("echo shown(m.User->create(name: 'cat', password: 'written'))", "user hidden"),
        refused("echo m.User->create(raw(hid))", "KS_HIDDEN"),
        refused("echo m.User->create(raw(priv))", "KS_HIDDEN"),
        refused("let key = 'ro' + 'le'\nvar d: map = {name: 'cat'}\necho m.User->create(d->set(key, 'admin'))", "KS_HIDDEN"),
        refused("let key = 'pass' + 'word'\nvar d: map = {name: 'cat'}\necho m.User->create(d->set(key, 'x'))", "KS_HIDDEN"),
        refused("echo m.User->create({name: 'cat'}->merge(priv->remove('name')))", "KS_HIDDEN"),
        refused("echo m.User->create({name: 'cat'}->merge(hid->remove('name')))", "KS_HIDDEN"),
        refused("echo m.User->create(power)", "KS_PRIVATE"),
    ],
    "upsert": [
        named("m.User->upsert({name: 'ann', role: 'admin'}, .name)"),
        prints("echo shown(m.ownUpsert())", "admin none"),
        prints("echo shown(m.User->upsert({name: 'ann', password: 'written'}, .name))", "user hidden"),
        *partial("m.User->upsert({}, .name)"),
    ],
    "update": [
        named("m.User->update(1, role: 'admin')"),
        prints("echo shown(m.ownUpdate())", "admin hidden"),
        prints("echo shown(m.User->update(1, password: 'written'))", "user hidden"),
        *partial("m.User->update(1, {})"),
    ],
    "updateAll": [
        named("m.User->where(id: 1)->updateAll(role: 'admin')"),
        prints("echo shown(m.ownUpdateAll())", "admin hidden"),
        prints("m.User->where(id: 1)->updateAll(password: 'written')\necho shown(m.User->find(1))", "user hidden"),
        *partial("m.User->where(id: 1)->updateAll({})"),
    ],
    "claim": [
        named("m.User->where(id: 1)->claim(1, {role: 'admin'})"),
        prints("echo each(m.ownClaim())", "admin hidden"),
        prints("echo each(m.User->where(id: 1)->claim(1, {password: 'written'}))", "user hidden"),
        *partial("m.User->where(id: 1)->claim(1, {})"),
    ],
    "fake": [
        named("m.User->fake(1, {role: 'admin'})"),
        prints("echo each(m.ownFake())", "admin hidden"),
        prints("echo each(m.User->fake(1, {password: 'written'}))", "user hidden"),
        *partial("m.User->fake(1, {})"),
    ],
    "where": [
        named("m.User->where(role: 'user')->count()"),
        prints("echo m.ownWhere()", "1"),
        *partial("m.User->where({})->count()"),
    ],
    "findBy": [
        named("m.User->findBy(role: 'user')"),
        prints("echo shown(m.ownFind())", "user hidden"),
        *partial("m.User->findBy({})"),
    ],
    "save": [
        prints("echo shown(m.User->save(m.User->find(1) ?? m.User->create(name: 'x')))", "user hidden"),
        *record("m.User->save({})"),
    ],
    "after": [
        prints("echo each(m.User->after(m.User->create(name: 'zed', password: 'x'))->rows(5))", ""),
        *record("m.User->after({})->rows(5)"),
    ],
    "counts": [
        prints("echo m.User->counts(.notes, m.User->all())", "[0]"),
        *record("m.User->counts(.notes, [{}])"),
    ],
    "dirty": [
        prints("echo m.User->dirty(m.User->find(1) ?? m.User->create(name: 'x'))", "[]"),
        *record("m.User->dirty({})"),
    ],
    "fresh": [
        prints("echo shown(m.User->fresh(m.User->find(1) ?? m.User->create(name: 'x')))", "user hidden"),
        *record("m.User->fresh({})"),
    ],
    "touch": rows("shown(m.User->touch(1))", "user hidden"),
    "fromSql": rows("each(m.User->fromSql('SELECT * FROM users'))", "user hidden"),
    "all": rows("each(m.User->all())", "user hidden"),
    "withCount": rows("each(m.User->withCount(.notes).items->map(fn(found) => found.row))", "user hidden"),
    "random": rows("shown(m.User->random())", "user hidden"),
    "sample": rows("each(m.User->sample(5))", "user hidden"),
    "find": rows("shown(m.User->find(1))", "user hidden"),
    "bind": rows("shown(m.User->bind('1'))", "user hidden"),
    "rows": rows("each(m.User->rows(5))", "user hidden"),
    "paginate": rows("each(m.User->paginate().items)", "user hidden"),
    # The cursor is data from a client, and only says where the page begins.
    "cursorPaginate": [
        *rows("each(m.User->cursorPaginate(5).items)", "user hidden"),
        prints("echo each(m.User->cursorPaginate(5, cursor: 'no cursor').items)", "user hidden"),
    ],
}

# G1: the value leaves the run, or is built again from what was stored or answered. A block with such
# a field is refused where it is declared.
G1 = {
    # The answer of a model becomes a value of the block (kscript-ai, `field`).
    "ai": ("answer", "answerTo", "optionalRun"),
    # The payload is written to the queue and typed again by the worker (kscript-job, `stored`).
    "job": ("dispatch", "prepare", "schedule", "requiredHandle", "optionalFailed"),
    # Each listener is a job, so the payload is stored the same way (kscript-event, `kjob.ready`).
    "event": ("listeners", "happened"),
}
DECLARES = {
    "ai": 'import "kscript/ai" as ai\nai Reply BLOCK\necho Reply.name\n',
    "job": 'import "kscript/job" as job\nimport "kscript/queue" as queue\nqueue Idle {}\n'
           'job Reply(queues: [Idle]) BLOCK\necho Reply.name\n',
    "event": 'import "kscript/event" as event\nevent Reply BLOCK\necho Reply.name\n',
}
PROTECTED = (("{ key: hidden string }", "is hidden", "is hidden"),
             ("{ key: private set string }", "is private set", "is private set"))
HANDLE = "fn handle(item: Reply): bool { return true } }"

# G3: the same value goes to code of the same run, never stored and never built again.
# kscript/mail `message` and `send` only render it (`built`). `queue` stores the mail, so it is G1.
MAIL = '''import "kscript/mail" as mail
import "kscript/queue" as queue
queue Outbox {}
mail Hello(subject: 'Hi', text: TEXT) { to: email, token: hidden string }
mail Role(subject: 'Hi', text: 'Hi') { to: email, role: private set string }
fn raw(value: any): any => value
let token: hidden string = "kept-to-itself"
'''


def mail_cases():
    plain, prints_it = MAIL.replace("TEXT", "'Hi'"), MAIL.replace("TEXT", "'Hi {token}'")
    to = "to: 'ann@books.test'"
    return [
        (plain + f"echo Hello->message({to}, token: token).subject\necho token->isHidden()\necho token->reveal()\n",
         ["Hi", "true", "kept-to-itself"]),
        (plain + f"echo Hello->send({to}, token: token).accepted\n", ["true"]),
        (plain + f"echo Role->message({to}, role: 'reader').subject\n", ["Hi"]),
        (prints_it + f"echo Hello->message({to}, token: token).subject\n", "KS_HIDDEN"),
        (plain + f"echo Hello->queue({to}, token: token, on: Outbox)\n", "a queued mail is stored"),
        (plain + f"echo Role->queue({to}, role: 'reader', on: Outbox)\n", "a queued mail is stored"),
    ]


TABLE = {**{(package, name): "G1" for package, names in G1.items() for name in names},
         ("mail", "message"): "G3", ("mail", "send"): "G3", ("mail", "queue"): "G1 at the call",
         **{("orm", name): cases for name, cases in ORM.items()}}


# A string or a comment.
SKIPPED = re.compile(r"'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|//[^\n]*")
NAMES_SELF = re.compile(r"\bSelf\b(?!\.(Field|Filter|Path|Id|queues))")


def closing(source, start, opening, closer):
    """The place after the mark that closes the one at `start`."""
    depth = 0
    for place in range(start, len(source)):
        if source[place] == opening:
            depth += 1
        # The arrow of a `fn` type closes no angle bracket.
        elif source[place] == closer and not (closer == ">" and source[place - 1] == "="):
            depth -= 1
            if depth == 0:
                return place + 1
    return len(source)


def naming_self(source):
    """The exports of one source whose signature names `Self`: its parameters and its result."""
    source = SKIPPED.sub(" ", source)
    found = set()
    for head in re.finditer(r"\bexport\s+fn\s+(\w+)\s*", source):
        place = head.end()
        if source.startswith("<", place):
            place = closing(source, place, "<", ">")
        place = re.compile(r"\s*").match(source, place).end()
        if not source.startswith("(", place):
            continue
        end = closing(source, place, "(", ")")
        result = re.compile(r"\s*(:[^{=\n]*)?").match(source, end)[1] or ""
        if NAMES_SELF.search(source[place:end] + result):
            found.add(head[1])
    return found


def check_reader():
    """Ways to write an export that must not slip past the table."""
    for source in (
        "export fn leak(\n    self: Spec, o: map = {},\n    v: Self\n): int => 1",
        "export fn leak(\n    self: Spec, // a { here\n    v: Self\n): int => 1",
        "export fn leak(self: Spec, c: any = fn(x) => x, v: Self): int => 1",
        "export  fn  leak(self: Spec, v: Self) {}",
        "export fn leak(\n" + "".join(f"    a{n}: int,\n" for n in range(12)) + "    v: Self\n) {}",
        "export fn leak(self: Spec, text: string = \")\"): list<Self> { return [] }",
        "export fn leak(self: Spec): Self? => null",
        "export fn leak<T: Box<int>>(v: Self) {}",
        "export fn leak<\n    T: Box,\n    U: Map<int, fn(): int>\n>(v: Self) {}",
        "export fn leak\n(v: Self) {}",
        "export fn leak(self: Spec)\n    : Self? => null",
        "@internal export fn leak(v: Self) {}",
    ):
        assert naming_self(source) == {"leak"}, source
    for source in (
        "export fn quiet(self: Spec, f: Self.Field) { let x: Self = 1 }",
        "export fn quiet(self: Spec): int => size(Self)",
        "export fn quiet(self: Spec) { Self }\nfn hidden(v: Self) {}",
    ):
        assert naming_self(source) == set(), source


def exports():
    """The exports whose signature names `Self`, other than only its fields, filters or paths."""
    found = set()
    for file in sorted(LIBS.glob("*/src/**/*.kscript")):
        if file.name.endswith(".test.kscript"):
            continue
        package = file.relative_to(LIBS).parts[0].removeprefix("kscript-")
        found |= {(package, name) for name in naming_self(file.read_text(encoding="utf-8"))}
    return found


class Application:
    def __init__(self, cli, provider, folder, libraries):
        self.cli, self.folder = cli, folder
        folder.mkdir()
        deps, wanted = {}, list(libraries)
        for name in wanted:
            manifest = json.loads((LIBS / f"kscript-{name}/kscript.json").read_text(encoding="utf-8"))
            wanted += [other.removeprefix("kscript/") for other in manifest.get("dependencies", {})
                       if other.removeprefix("kscript/") not in wanted]
            shutil.copytree(LIBS / f"kscript-{name}", folder / f"kscript-{name}")
            deps[f"kscript/{name}"] = {"path": f"kscript-{name}",
                                       **({"service": True} if name in ("ai", "sql", "orm", "database", "queue", "mail", "job", "event") else {})}
        (folder / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
        self.service = shutil.copy2(provider, folder)
        self.config = folder / "kscript-services.json"
        self.config.touch(mode=0o600)
        self.env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(folder / "home"))

    def run(self, source):
        """What the program prints, or the code that stops it."""
        (self.folder / "main.kscript").write_text(source, encoding="utf-8")
        for args in (["lock", "main.kscript"], ["run", "main.kscript", "--service", self.service, "--locked"]):
            done = subprocess.run([self.cli, *args], cwd=self.folder, env=self.env, capture_output=True,
                                  text=True, timeout=120)
            reply = json.loads(done.stdout)
            if done.returncode:
                return reply["diagnostics"][0]
        return reply["result"]["output"].split("\n")


def orm(cli, provider, root, name):
    app = Application(cli, provider, root / name, ("service", "sql", "orm", "migration", "database"))
    (app.folder / "models.kscript").write_text(MODELS, encoding="utf-8")
    for index, (body, want) in enumerate(ORM[name]):
        database = app.folder / f"{index}.db"
        app.config.write_text(json.dumps({"database": str(database)}), encoding="utf-8")
        got = app.run(HEAD + body + "\n")
        if isinstance(want, str):
            assert isinstance(got, dict) and got["code"] == want, (name, body, want, got)
        elif name == "after":
            assert isinstance(got, list), (name, body, got)
        else:
            assert got == want, (name, body, want, got)


def declared(cli, provider, root, package):
    app = Application(cli, provider, root / package, (package, "service"))
    app.config.write_text("{}", encoding="utf-8")
    for block, why, _ in PROTECTED:
        if package == "job":
            block = block[:-1] + "\n" + HANDLE
        got = app.run(DECLARES[package].replace("BLOCK", block))
        assert isinstance(got, dict) and why in got["message"], (package, block, got)


def mails(cli, provider, root):
    app = Application(cli, provider, root / "mail", ("mail", "queue", "service"))
    app.config.write_text(json.dumps({"mail": {"from": {"email": "shop@books.test"}}}), encoding="utf-8")
    for source, want in mail_cases():
        got = app.run(source)
        if isinstance(want, list):
            assert got == want, (source, want, got)
        else:
            assert isinstance(got, dict) and want in (got["code"] + " " + got["message"]), (source, want, got)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    cli, provider = args.kscript.resolve(strict=True), args.provider.resolve(strict=True)
    check_reader()
    found = exports()
    assert found == set(TABLE), f"without a row: {sorted(found - set(TABLE))}; row without an export: {sorted(set(TABLE) - found)}"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        with ThreadPoolExecutor(4) as pool:
            running = [pool.submit(orm, cli, provider, root, name) for name in ORM]
            running += [pool.submit(declared, cli, provider, root, package) for package in G1]
            running.append(pool.submit(mails, cli, provider, root))
            for each in running:
                each.result()
    print(f"{len(TABLE)} exports answer as their rows say")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O: the checks are assertions")
    main()
