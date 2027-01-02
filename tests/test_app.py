"""kscript/test-app: a test asks the app of its project, reads its pages, follows links and keeps cookies, and kscript/test shows both values of a failed check.

Run with python3 -B tests/test_app.py /path/to/kscript [SERVICE]. Loopback only.
With the service program it signs a made-up person in instead.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from local_packages import LIBRARIES, ROOT, application, drop_range
from site_app import App
from web import listening, send

EDGE = '''import "kscript/test" as test
import "kscript/test-app" as app

fn testReply() {
    let reply = app.get("/people", headers: {"Accept": "text/html", "X-Note": 7})
    assert((reply->header("Content-Type") ?? "none")->contains("application/json"))
    assert(reply->header("nothing") == null and reply.location == null)
    assert(reply.bytes->utf8Text() == reply.body and reply->text() == reply.body)
}
fn testAnswers() {
    assert(app.post("/people", "tea").status == 422)
    assert(app.delete("/people").status == 405)
    assert(app.request("HEAD", "/people").body == "")
}
fn testText() {
    let page = app.get("/page")
    assert(page->text() == "Books & more Du\\"ne 1 < 2 © Äh x y")
}
fn testLinks() {
    let page = app.get("/area/page?x=1")
    let expected = [
        ["Next page", "/area/page?page=2"], ["Up", "/books"], ["Beside", "/area/other"], ["Here", "/area/page?x=1"],
        ["Whole", "/books?q=a&b=c"], ["A > B", "/books"], ["Twice", "/books"], ["Letters", "/b%C3%BCcher"], ["Same", "/area/page?x=1"]
    ]
    for each in expected { assert(page->follow(each[0]).path == each[1]) }
    // Along a redirect that the link leads to.
    assert(page->follow("Moved").path == "/books")
}
fn testReasons() {
    fn reason(work: fn(): app.Reply): string {
        try { let _ = work() } catch TestFailure as failure { return failure.reason }
        return "none"
    }
    let page = app.get("/area/page")
    assert(reason(fn(): app.Reply => page->follow("Nothing")) == "noLink")
    assert(reason(fn(): app.Reply => page->follow("Script")) == "noLink")
    assert(reason(fn(): app.Reply => page->follow("Two")) == "links")
    for text in ["Away", "Mail", "Beside us"] { assert(reason(fn(): app.Reply => page->follow(text)) == "outside") }
    assert(reason(fn(): app.Reply => page->follow()) == "noRedirect")
    assert(reason(fn(): app.Reply => app.get("/loop")->follow()) == "redirects")
    assert(reason(fn(): app.Reply => app.post("/again")->follow()) == "again")
}
fn testRedirect() {
    let guest = app.get("/moved")
    assert(guest.status == 303 and guest.location == "/books" and guest.path == "/moved")
    let page = guest->follow()
    assert(page.path == "/books" and page.status == 200)
}
fn testVisitor() {
    let first = app.get("/in")
    assert(first->visit("/shown")->text() == "a=1; __Host-visit=v")
    let after = first->visit("/out")
    assert(after->visit("/shown")->text() == "__Host-visit=v")
    // The answer before it is still the same visitor as then.
    assert(first->visit("/shown")->text() == "a=1; __Host-visit=v")
    assert(first->visit("/shown", headers: {Cookie: "own=1"})->text() == "own=1")
    assert(app.get("/shown")->text() == "none")
}
fn testForm() {
    let sent = app.post("/form", form: {title: "Dune & more", year: 1965})
    assert(sent->text() == "title=Dune+%26+more&year=1965")
    assert(app.post("/form", form: {title: "Dune"}, headers: {"Sec-Fetch-Site": "cross-site"}).status == 403)
}
fn testValues() { test.equal(app.get("/people").status, 500) }
fn testShown() { let page = app.get("/area/page")->follow("Nothing") }
fn testHeaderLine() { let bad = app.get("/people", headers: {"X-Note": "a\\r\\nHost: other"}) }
fn testHeaderName() { let bad = app.get("/people", headers: {"X Note": "a"}) }
fn testPathLine() { let bad = app.get("/people HTTP/1.1\\r\\nX: y") }
fn testPath() { let bad = app.get("people") }
fn testMethod() { let bad = app.request("GET /people", "/") }
fn testTwoBodies() { let bad = app.post("/people", "tea", json: {a: 1}) }
'''
REFUSED = {"testHeaderLine", "testHeaderName", "testPathLine", "testPath", "testMethod", "testTwoBodies"}

PAGE = """<!doctype html><title>Title</title><!-- <b>no</b> --><style>a > b { }</style>
<h1>Books &amp; more</h1><script>if (1 < 2) { "<a href='/x'>Script</a>" }</script>
<p>Du&quot;<b>ne</b></p><p>1 &lt; 2 &#169; &#xC4;h</p><i title="a > b < c">x</i>\n   <i>y</i>"""
LINKS = """<a href="?page=2">Next
  page</a> <a class=x href='../books'>Up</a> <a href=other>Beside</a> <a href="#top">Here</a>
<a href="http://localhost/books?q=a&amp;b=c">Whole</a> <a title="A > B" href="/books"><b>A</b> &gt; B</a>
<a href="/books">Twice</a><a href="/books">Twice</a> <a href="/bücher">Letters</a> <a href="">Same</a>
<a href="/moved">Moved</a> <a href="/a">Two</a> <a href="/b">Two</a> <a href="//other.example/">Away</a>
<a href="mailto:a@example.com">Mail</a> <a href="http://localhost.example/">Beside us</a><script><a href="/s">Script</a></script>"""
APP = """import "kscript/http" as http
import "kscript/web" as web
import "kscript/routes" as routes

struct Person { name: string }
fn page(): web.Response => routes.html(PAGE)
fn linked(): web.Response => routes.html(LINKS)
fn books(): web.Response => routes.html("<p>Dune</p>")
fn people(): web.Response => routes.json("[]")
fn add(person: Person): web.Response => routes.json(person->toJson())
fn moved(): routes.Redirect => routes.redirect(shelf)
fn loop(): routes.Redirect => routes.redirect(round)
fn again(): routes.Redirect => routes.redirect(shelf, http.temporaryRedirect)
fn enter(): web.Response {
    http.addCookie({name: "a", value: "1", maxAge: 60})
    http.addCookie({name: "__Host-visit", value: "v", maxAge: 60})
    return routes.text("in")
}
fn leave(): web.Response {
    http.addCookie({name: "a", value: "", maxAge: 0})
    return routes.text("out")
}
fn shown(request: http.Request): web.Response => routes.text(request.headers->get("cookie", "none"))
fn form(request: http.Request): web.Response => routes.text(request.body)
fn beside(): web.Response => routes.text("beside")
routes {
    get("/page", page)
    get("/area/page", linked)
    get("/area/other", beside)
    get("/books", books)->name(shelf)
    get("/bücher", books)
    get("/people", people)
    post("/people", add)
    get("/moved", moved)
    get("/loop", loop)->name(round)
    post("/again", again)
    get("/in", enter)
    get("/out", leave)
    get("/shown", shown)
    post("/form", form)
}
"""

# A visitor and a test send each of these, and get the same answer.
CHECKED = '''import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

struct Person { name: string with { max: 5 }, key?: hidden string }
fn known(request: http.Request): bool => request->header("X-User") == "ann"
fn secret(): string => "secret"
fn add(person: Person): web.Response => routes.json(person->toJson())
fn raw(request: http.Request): web.Response => routes.text(request.body)
fn see(request: http.Request): web.Response => routes.json(request.headers->toJson())
fn broken(): string => throw Broken(message: "no")
fn cookie(): web.Response => routes.text("set")->addCookie({name: "s", value: "abc", maxAge: 60})

routes {
    get("/mine", secret)->use(known)
    group("/staff", use: known) { get("/list", secret) }
    post("/people", add)
    post("/raw", raw)->bodyLimit(8)
    get("/see", see)
    get("/broken", broken)
    get("/cookie", cookie)
}
'''
JSON, FORM = {"Content-Type": "application/json"}, {"Content-Type": "application/x-www-form-urlencoded"}
REQUESTS = [
    ("GET", "/mine", {}, "", 403),
    ("GET", "/mine", {"X-User": "bob"}, "", 403),
    ("GET", "/mine", {"X-User": "ann"}, "", 200),
    ("GET", "/staff/list", {}, "", 403),
    ("GET", "/staff/nothing", {}, "", 404),
    ("POST", "/people", JSON, '{"name":"Bob"}', 200),
    ("POST", "/people", JSON, '{"name":"Bobbette"}', 422),
    ("POST", "/people", JSON, "{", 400),
    ("POST", "/people", {}, '{"name":"Bob"}', 422),
    ("POST", "/people", FORM, "name=Bob&key=x", 200),
    ("POST", "/raw", {}, "12345678", 200),
    ("POST", "/raw", {}, "123456789", 413),
    ("POST", "/raw", {"Content-Length": "3"}, "tea", 200),
    ("POST", "/raw", {"Content-Length": "3", "content-length": "3"}, "tea", 400),
    ("POST", "/raw", {"Transfer-Encoding": "chunked"}, "tea", 400),
    ("POST", "/raw", {"Expect": "100-continue"}, "tea", 200),
    ("POST", "/raw", {"Expect": "200-ok"}, "tea", 417),
    ("DELETE", "/people", {}, "", 405),
    ("TRACE", "/see", {}, "", 405),
    ("HEAD", "/see", {}, "", 200),
    ("GET", "/see", {"Host": "a b"}, "", 400),
    ("GET", "/see", {"X-User": "a", "x-user": "b"}, "", 400),
    ("GET", "/see", {"X-Long": "a" * 9000}, "", 431),
    ("GET", "/see", {"Cookie": "a=b"}, "", 200),
    ("GET", "/s%65e", {}, "", 400),
    ("GET", "/../see", {}, "", 400),
    ("GET", "/broken", {}, "", 500),
    ("GET", "/cookie", {}, "", 200),
]

SECRET = "s3cr3tvalue"
HELPERS = f'''import "kscript/test" as test
import "kscript/test-app" as app
import "acme/key" as env

struct Login {{ name: string = "ann", key?: hidden string }}
struct Vault {{ owner: string = "ann", code?: private string }}
type Pin with [string] {{ hidden: true, max: 4 }}
fn key(): hidden string => "{SECRET}"
fn login(): Login => Login(key: key())
fn refused() => throw Refused(message: "no", key: key())
'''
# One failed check each. None may show the secret.
FAILURES = {
    "Plain": "test.equal(key(), null)",
    "Text": 'test.equal("x", key())',
    "List": "test.equal([key()], null)",
    "Struct": "test.equal(login(), null)",
    "StructList": "test.equal({all: [login()]}, null)",
    "TwoStructs": 'test.equal(login(), Login(key: "x"))',
    "Null": 'test.equal(Login(), Login(name: "bo"))',
    "Private": f'test.equal(Vault(code: "{SECRET}"), null)',
    "Type": "let pin: Pin = key()\n    test.equal(pin, null)",
    "Error": "let e = refused() catch Refused => err\n    test.equal(e, null)",
    "Thrown": "refused()",
    "Different": "test.different(key(), 1)",
    "Contains": 'test.contains(key(), "x")',
    "Part": 'test.contains("x", key())',
    "Starts": 'test.startsWith(key(), "x")',
    "Ends": 'test.endsWith("x", key())',
    "Environment": "test.equal(env.key(), null)",
    "Json": 'test.equal(app.post("/login", json: login()).body, "")',
    "Revealed": 'test.equal(app.post("/login", json: {key: key()->reveal()}).body, "")',
    "Header": 'app.get("/", headers: {"X-Key": key()})',
    "Path": "let path: any = key()\n    app.get(path)",
}
KEEPS = '''import "kscript/routes" as routes
struct Login { name: string = "ann", key?: hidden string }
fn keep(login: Login): string {
    echo login
    return "kept"
}
routes { post("/login", keep) }
'''


def guide():
    """The programs and the commands of the README."""
    text = (LIBRARIES / "kscript-test-app/README.md").read_text(encoding="utf-8")
    code = re.findall(r"^```kscript\n(.*?)^```$", text, re.M | re.S)
    assert len(code) == 2, code
    lines = "".join(re.findall(r"^```sh\n(.*?)^```$", text, re.M | re.S)).splitlines()
    return code, [line.split()[1:] for line in lines]


def project(root, main, tests):
    """A project with the packages that its files name."""
    root.mkdir()
    deps, pending = {}, re.findall(r'^import "([^"]+)"', "".join([main, *tests.values()]), re.M)
    while pending:
        name = pending.pop()
        if name in deps:
            continue
        folder = LIBRARIES / name.replace("/", "-")
        shutil.copytree(folder, root / folder.name)
        # The compiler of the tests has what the package waits for.
        drop_range(root / folder.name / "kscript.json")
        deps[name] = {"path": folder.name}
        pending.extend(json.loads((folder / "kscript.json").read_text(encoding="utf-8"))["dependencies"])
    deps["kscript/routes"]["listen"] = True
    (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "main": "main.kscript", "dependencies": deps}), encoding="utf-8")
    (root / "main.kscript").write_text(main, encoding="utf-8")
    (root / "tests").mkdir()
    for name, text in tests.items():
        (root / "tests" / f"{name}.test.kscript").write_text(text, encoding="utf-8")


def cases(kscript, root, path):
    """The cases of a test file by name, after the commands of the guide."""
    env = dict(os.environ, KSCRIPT_HOME=str(root.parent / "home"))
    env.pop("KSCRIPT_ENV", None)

    def cli(*args):
        proc = subprocess.run([kscript, *args], cwd=root, env=env, capture_output=True, timeout=120)
        return json.loads(proc.stdout)

    for args in guide()[1]:
        if args[0] == "lock":
            reply = cli(*args)
            assert not reply.get("diagnostics"), (args, reply)
    report = cli("test", path, "--locked", "--json")
    assert "result" in report, report
    return {case["name"]: case for case in report["result"]["cases"]}


def check_guide(kscript, root):
    """The example of the guide, with its packages."""
    (main, test), commands = guide()
    # Each package of the test is one that the guide adds.
    assert set(re.findall(r'^import "([^"]+)"', test, re.M)) == {c[2] for c in commands if c[:2] == ["lib", "add"]}
    project(root, main, {"people": test})
    found = cases(kscript, root, "tests/people.test.kscript")
    assert len(found) == 4 and all(case["passed"] for case in found.values()), found
    print("The test of the guide passed")


def check_served(kscript, root):
    """What the tests of the guide saw is what a visitor gets, on the VM and from the built program."""
    root.mkdir()
    app = App(str(kscript), root, {"main.kscript": guide()[0][0]})
    app.lock()
    app.build()
    for command in app.vm(), app.alone():
        with app.running(command, KSCRIPT_ENV="prod") as site:
            assert b"All books" in site.ask("/").body and b"Dune" in site.ask("/books").body
            named = site.ask("/name", "POST")
            assert named.status == 303 and named.get("location") == "/hello", named
            cookie = named.get("set-cookie").split(";")[0]
            assert site.ask("/hello", headers={"Cookie": cookie}).body == b"Hello Ann"
            assert site.ask("/hello").body == b"Hello stranger"
    print("A visitor and the built program gave what the test saw")


def quoted(text):
    return json.dumps(text, ensure_ascii=False).replace("{", "\\{")


def check_edges(kscript, root):
    project(root, APP.replace("PAGE", quoted(PAGE)).replace("LINKS", quoted(LINKS)), {"edge": EDGE})
    found = cases(kscript, root, "tests/edge.test.kscript")
    failed = {name: case for name, case in found.items() if not case["passed"]}
    assert set(failed) == REFUSED | {"testShown", "testValues"}, failed
    for name in REFUSED:
        # Refused before the app was asked.
        assert failed[name]["diagnostic"]["code"] == "KS_THROW" and not failed[name].get("requests"), failed[name]
    shown = failed["testShown"]["diagnostic"]
    assert shown["code"] == "KS_THROW" and "Next page" in shown["actual"], shown
    values = failed["testValues"]["diagnostic"]
    assert (values["expected"], values["actual"]) == ("500", "200"), values
    print("A test read pages, followed links and kept cookies, and a failed check said both values")


# Pressing buttons and reading elements, as a person does on a page.
FORMS = '''import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

fn page(): web.Response => routes.html(PAGE)
fn sent(request: http.Request): web.Response => routes.text("{request.method} {request.path}?{request.query} {request.body}")
struct Upload { a: string }
fn upload(input: Upload): web.Response => routes.text("up {input.a}")
fn saved(request: http.Request): web.Response => routes.text("{request.body} from {request.headers->get("origin", "")}")
fn add(request: http.Request): routes.Redirect => routes.redirect(shelf)
fn books(): web.Response => routes.html("<p class='flash good'>Saved</p>")

routes {
    get("/form", page)
    get("/sent", sent)
    post("/sent", sent)
    post("/saved", saved)
    post("/upload", upload)
    post("/add", add)
    get("/books", books)->name(shelf)
}
'''

FORM = """<h1>Books</h1>
<form method="post" action="/saved">
  <input type="hidden" name="proof" value="a&amp;b">
  <label>Title <input name="title" value="Dune"></label>
  <label for="notes">Notes:</label> <textarea id="notes" name="notes">
one &lt; two</textarea>
  <label><input type="checkbox" name="gift"> Gift</label>
  <fieldset><legend>Size</legend>
    <label><input type="radio" name="size" value="s" checked> Small</label>
    <label><input type="radio" name="size" value="l"> Large</label></fieldset>
  <label>Tags <select name="tags" multiple><option value="new">New</option><option selected>Old</option></select></label>
  <label>Shelf <select name="shelf"><option value="1">Front<option value="2">Back</select></label>
  <input name="off" value="x" disabled>
  <button name="go" value="save">Save</button>
  <button name="go" value="draft">Save a draft</button>
  <button disabled>Delete</button>
  <p hidden><button>Secret</button></p>
  <button type="button">Script only</button>
</form>
<ul id="list"><li class="book done" data-key="1">Dune</li><li class="book" data-key="2">Emma <button form="pick" name="id" value="2">Pick</button></li></ul>
<ul><li data-key="3">Ulysses <button form="pick" name="id" value="3">Pick</button></li></ul>
<form id="pick" action="/sent"><input type="hidden" name="from" value="list"></form>
<form method="post" action="/add"><button aria-label="Add a book">+</button></form>
<form method="post" action="/upload" enctype="multipart/form-data"><input name="a" value="1"><input type="submit" value="Upload"></form>
<form method="post" action="sent?x=1"><input name="q"><input type="submit" value="Search"></form>
<button>Loose</button>"""

PRESS = '''import "kscript/test-app" as app

fn testFill() {
    let page = app.get("/form")
    let saved = page->press("Save")
    assert(saved->text() == "proof=a%26b&title=Dune&notes=one+%3C+two&size=s&tags=Old&shelf=1&go=save from http://localhost")
    let filled = page->press("Save a draft", {title: "Emma", notes: "", gift: true, size: "Large", tags: ["new", "Old"], shelf: "Back"})
    assert(filled->text()->startsWith("proof=a%26b&title=Emma&notes=&gift=on&size=l&tags=new&tags=Old&shelf=2&go=draft "))
}
fn testByLabel() {
    let saved = app.get("/form")->press("Save", {Title: "Emma", Notes: "n", Gift: true, Size: "l", Shelf: 2, Tags: []})
    assert(saved->text()->startsWith("proof=a%26b&title=Emma&notes=n&gift=on&size=l&shelf=2&go=save "))
}
fn testOtherForms() {
    let page = app.get("/form")
    assert(page->press("Pick", inside: "#list").status == 200)
    assert(page->press("Pick", inside: "li[data-key=3]")->text() == "GET /sent?from=list&id=3 ")
    assert(page->press("Search", {q: "a b"})->text() == "POST /sent?x=1 q=a+b")
    let added = page->press("Add a book")
    assert(added.path == "/books" and added->element(".flash")->hasClass("good"))
    assert(page->press("Upload")->text() == "up 1")
}
fn testElements() {
    let page = app.get("/form")
    assert(page->element("h1").text == "Books")
    assert(page->element("#list li.done").classes == ["book", "done"])
    assert(page->element("li[data-key=2]").text == "Emma Pick")
    assert(page->element("input[name=title]")->attribute("value") == "Dune")
    assert(page->element("button[disabled]").text == "Delete")
    assert(page->elements("li").length == 3)
    assert(page->elements("ul li.book button").length == 1)
    assert(page->elements(".missing").length == 0)
}
fn testReasons() {
    fn reason(work: fn(): app.Reply): string {
        try { let _ = work() } catch TestFailure as failure { return failure.reason }
        return "none"
    }
    let page = app.get("/form")
    assert(reason(fn(): app.Reply => page->press("Nothing")) == "noButton")
    assert(reason(fn(): app.Reply => page->press("Secret")) == "noButton")
    assert(reason(fn(): app.Reply => page->press("Script only")) == "noButton")
    assert(reason(fn(): app.Reply => page->press("Pick")) == "buttons")
    assert(reason(fn(): app.Reply => page->press("Delete")) == "disabled")
    assert(reason(fn(): app.Reply => page->press("Loose")) == "noForm")
    assert(reason(fn(): app.Reply => page->press("Save", {titel: "x"})) == "noField")
    assert(reason(fn(): app.Reply => page->press("Save", {off: "x"})) == "noField")
    assert(reason(fn(): app.Reply => page->press("Save", {proof: "x"})) == "hidden")
    assert(reason(fn(): app.Reply => page->press("Save", {size: "xl"})) == "choice")
    assert(reason(fn(): app.Reply => page->press("Save", {shelf: ["1", "2"]})) == "choice")
    try { let _ = page->element(".missing") } catch TestFailure as failure { assert(failure.reason == "noElement") }
}
'''

# A live component works without its script, and a test presses its buttons too.
LIVE = '''import "kscript/component" as component
import "kscript/routes" as routes
import "kscript/view" as view

type Title with [string] { min: 3, max: 20 }
struct Item { id: int, name: string }
fn stock(): list<Item> => [{id: 1, name: "Tea"}, {id: 2, name: "Bread"}]

component Basket {
    gone: list<int> = []
    saved: string = ""
    query: string = ""
    computed items(): list<Item> => stock()->filter(fn(item) => not (item.id in gone))
    action remove(id: int) => {gone: gone->push(id)}
    action add(title: Title) => {saved: title}
    ```html
    <ul><k:for item in items()><li data-key="{item.id}">{item.name} <button on:click={remove(item.id)}>Remove {item.name}</button></li></k:for></ul>
    <form on:submit={add}><p><label>Title <input bind={title}></label> <span class="wrong">{error(title)}</span></p><button>Add</button></form>
    <label>Search <input bind={query}></label> <button on:click={draw}>Look</button>
    <p role="status">{saved} {query}</p>
    ```
}

component Tally {
    count: int = 0
    action heard() => {count: count + 1}
    ```html
    <p id="tally" on:done.Basket.remove.page={heard}>{count} removed</p>
    ```
}

fn basket() => ```html
    <h1>Basket</h1>{Basket()}{Tally()}
```

routes { get("/basket", basket) }
'''

CLICKS = '''import "kscript/test-app" as app

fn testClicks() {
    let page = app.get("/basket")
    let fewer = page->press("Remove Tea")
    assert(fewer.status == 200 and fewer->elements("li").length == 1)
    let none = fewer->press("Remove Bread")
    assert(none->elements("li").length == 0)
    // The component that listens keeps its count, as it does with its script.
    assert(fewer->element("#tally").text == "1 removed" and none->element("#tally").text == "2 removed")
}
fn testSubmit() {
    let short = app.get("/basket")->press("Add", {Title: "ab"})
    assert(short.status == 422 and short->element(".wrong").text != "")
    let added = short->press("Add", {title: "Coffee"})
    assert(added.status == 200 and added->element("p[role=status]").text == "Coffee")
    assert(added->press("Look", {Search: "tea"})->element("p[role=status]").text == "Coffee tea")
}
'''


def check_forms(kscript, root):
    project(root, FORMS.replace("PAGE", quoted(FORM)), {"press": PRESS})
    found = cases(kscript, root, "tests/press.test.kscript")
    assert len(found) == 5 and all(case["passed"] for case in found.values()), found
    print("A test filled in forms, pressed their buttons and read elements")


def check_live(kscript, root):
    project(root, LIVE, {"clicks": CLICKS})
    found = cases(kscript, root, "tests/clicks.test.kscript")
    assert len(found) == 2 and all(case["passed"] for case in found.values()), found
    print("A test clicked and submitted a live component")


def check_other(kscript, root):
    """Only a test may ask the app."""
    project(root, 'import "kscript/test-app" as app\nimport "kscript/routes" as routes\necho app.get("/").status\n', {})
    result = subprocess.run([kscript, "lock", "main.kscript"], cwd=root, capture_output=True, timeout=120)
    assert json.loads(result.stdout)["diagnostics"][0]["code"] == "KS_TEST_ONLY", result


def run_tests(kscript, root, sources, extra=(), env=None):
    """The cases of these test files, by name."""
    env = dict(env or os.environ, KSCRIPT_HOME=str(root.parent / "home"))
    env.pop("KSCRIPT_ENV", None)
    (root / "tests").mkdir(exist_ok=True)
    for name, text in sources.items():
        (root / "tests" / name).write_text(text, encoding="utf-8")

    def cli(*args):
        return subprocess.run([kscript, *args], cwd=root, env=env, capture_output=True, timeout=120)

    for args in (["lock"], ["lock", "--env", "dev"], ["lock", "--tests"]):
        proc = cli(*args)
        assert proc.returncode == 0, proc.stdout
    proc = cli("test", *extra, "--json")
    shown = proc.stdout + proc.stderr + cli("test", *extra).stdout
    return {case["name"]: case for case in json.loads(proc.stdout)["result"]["cases"]}, shown.decode()


def literal(value):
    return json.dumps(value).replace("{", "\\{")


def check_same_answers(kscript, root):
    """What a test is told is what a visitor gets."""
    application(root, ["routes", "test-app"], {"main.kscript": CHECKED})
    source = 'import "kscript/test-app" as app\n'
    # The in-process test client serves one request. Give both sides the
    # same connection policy, including routes that echo request headers.
    requests = [(method, path, {"Connection": "close", **headers}, body, status)
                for method, path, headers, body, status in REQUESTS]
    for index, (method, path, headers, body, _) in enumerate(requests):
        fields = ", ".join(f"{literal(name)}: {literal(value)}" for name, value in headers.items())
        source += (f"fn test_{index}() {{\n    let reply = app.request({literal(method)}, {literal(path)}, "
                   f"{literal(body)}, headers: {{{fields}}})\n"
                   "    echo {status: reply.status, headers: reply.headers, body: reply.body}->toJson()\n}\n")
    cases, _ = run_tests(kscript, root, {"same.test.kscript": source})
    with listening([kscript, "serve", "main.kscript", "--port", "0", "--locked"], root) as (_, address):
        for index, (method, path, headers, body, status) in enumerate(requests):
            case = cases[f"test_{index}"]
            told = json.loads(case["output"])
            lines = [f"{method} {path} HTTP/1.1", *(f"{name}: {value}" for name, value in headers.items())]
            if "Host" not in headers:
                lines.append("Host: localhost")
            if "Sec-Fetch-Site" not in headers:
                # A test asks as a page of the app does.
                lines.append("Sec-Fetch-Site: same-origin")
            if "Content-Length" not in headers and (body or method != "GET"):
                lines.append(f"Content-Length: {len(body)}")
            answer = send(address, ("\r\n".join(lines) + "\r\n\r\n" + body).encode()).decode()
            head, _, text = answer.partition("\r\n\r\n")
            first, *rows = head.split("\r\n")
            fields = sorted([row.partition(":")[0].lower(), row.partition(":")[2].strip()] for row in rows)
            assert int(first.split()[1]) == status, (method, path, answer[:400])
            assert (told["status"], sorted(told["headers"]), told["body"]) == (status, fields, text), (told, answer[:400])
    print(f"{len(REQUESTS)} requests of a test got the answer of a visitor")


def check_secrets(kscript, root):
    """No failed check shows a hidden value, and a long one is cut."""
    application(root, ["routes", "test", "test-app"], {"main.kscript": KEEPS})
    package = root / "acme-key"
    (package / "src").mkdir(parents=True)
    (package / "src/index.kscript").write_text('export fn key(): hidden string? => hostEnv("SHOP_KEY")', encoding="utf-8")
    (package / "kscript.json").write_text(json.dumps({
        "schemaVersion": 1, "name": "acme/key", "kind": "library", "version": "1.0.0",
        "exports": {".": "src/index.kscript"}, "dependencies": {}, "capabilities": []}), encoding="utf-8")
    path = root / "kscript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["dependencies"]["acme/key"] = {"path": package.name, "host": ["env:SHOP_KEY"]}
    path.write_text(json.dumps(data), encoding="utf-8")
    # A file each: the compiler refuses some of them.
    sources = {f"{name.lower()}.test.kscript": f"{HELPERS}fn test{name}() {{\n    {body}\n}}\n"
               for name, body in FAILURES.items()}
    long = "a" * 5000
    sources["long.test.kscript"] = f'import "kscript/test" as test\nfn testLong() {{ test.contains("{long}", "b") }}\n'
    cases, shown = run_tests(kscript, root, sources, ["--read-env", "SHOP_KEY"], dict(os.environ, SHOP_KEY=SECRET))
    assert len(cases) == len(sources) and not any(case["passed"] for case in cases.values()), cases
    for name in ("Plain", "Struct", "StructList", "Private", "Error", "Environment", "Json", "Revealed"):
        assert cases[f"test{name}"]["diagnostic"]["actual"], cases[f"test{name}"]
    # The source line of the check stands in the report, so look at everything else.
    values = [line for line in shown.splitlines() if "test.equal(Vault(" not in line and "fn key()" not in line]
    assert SECRET not in "\n".join(values), [line for line in values if SECRET in line]
    assert 2000 <= len(cases["testLong"]["diagnostic"]["actual"]) <= 2001 and long[:2001] not in shown
    print(f"{len(FAILURES)} failed checks showed no secret")


def check_silent(kscript, root):
    """An app that ends without an answer fails the test in the words of the package."""
    application(root, ["http", "test-app"], {"main.kscript": 'import "kscript/http" as http\nlet request = http.receive()\n'})
    data = json.loads((root / "kscript.json").read_text(encoding="utf-8"))
    data["dependencies"]["kscript/http"]["listen"] = True
    (root / "kscript.json").write_text(json.dumps(data), encoding="utf-8")
    source = 'import "kscript/test-app" as app\nfn testSilent() { app.get("/") }\n'
    cases, _ = run_tests(kscript, root, {"silent.test.kscript": source})
    assert cases["testSilent"]["diagnostic"]["code"] == "KS_THROW", cases


# examples/accounts in a test: the proof of a form, its origin, its session and who is signed in.
PERSON = '''import "kscript/test" as test
import "kscript/test-app" as app

const site = "https://accounts.example.test"
fn open(cookie: string = ""): app.Reply {
    return app.get("/", headers: {"Host": "accounts.example.test", "Sec-Fetch-Site": "none", "Cookie": cookie == "" ? "none=1" : cookie})
}
fn send(path: string, csrf: string, cookie: string, origin: string): app.Reply {
    let body = "csrf={csrf}&address=jo%40example.test&password=fixture+passphrase+only"
    return app.post(path, body, headers: {"Host": "accounts.example.test", "Sec-Fetch-Site": "same-origin", "Origin": origin,
        "Content-Type": "application/x-www-form-urlencoded", "Cookie": cookie})
}
fn cookie(reply: app.Reply): string => (reply->header("Set-Cookie") ?? "")->split(";")[0]
fn proof(reply: app.Reply): string => reply.body->split('name="csrf" value="')[1]->slice(0, 64)

fn testSignIn() {
    let guest = open()
    let other = open()
    test.equal(send("/register", proof(guest), "none=1", site).status, 403)
    test.equal(send("/register", proof(other), cookie(guest), site).status, 403)
    test.equal(send("/register", proof(guest), cookie(guest), "https://elsewhere.test").status, 403)
    test.equal(send("/register", proof(guest), cookie(guest), site).status, 202)
    let signed = send("/login", proof(guest), cookie(guest), site)
    test.equal(signed.status, 200)
    test.contains(open(cookie(signed)).body, "jo@example.test")
    // The next request is nobody's again, and so is the session of the guest.
    test.expect(not open().body->contains("jo@example.test"))
    test.expect(not open(cookie(guest)).body->contains("jo@example.test"))
}
fn testNobody() { test.expect(not open().body->contains("jo@example.test")) }

// Signing in as a chosen person is three presses: the pages send their own proof.
fn testActAsAPerson() {
    let guest = open()
    let person = {address: "ann@example.test", password: "fixture passphrase only"}
    test.equal(guest->press("Register", person->set("name", "Ann")).status, 202)
    let ann = guest->press("Sign in", {Email: person.address, Password: person.password})
    test.equal(ann->element("p").text, "Done.")
    let account = ann->visit("/")
    test.equal(account->element("h1").text, "Hello Ann")
    let saved = account->press("Save", {City: "Leeds"})
    test.equal(saved.status, 200)
    test.equal(ann->visit("/")->element("input[name=city]")->attribute("value"), "Leeds")
    test.expect(not open().body->contains("ann@example.test"))
}
'''


# A test reads what a real `->dispatch` queued in its own store. Queues and jobs
# stand in the file of the app, and a block of another file is called: `jobs.Mail()`.
JOBS = '''import "kscript/job" as job
import "kscript/queue" as queue

export queue Mail {}
export job Greet(queues: [Mail]) {
    name: string
    fn handle(item: Greet): bool => true
}

export fn signUp(name: string) {
    let _ = Greet->dispatch(name: name)
}
'''
QUEUED = '''import "kscript/job" as job
import "../jobs.kscript" as jobs

fn testSignUpQueuesAGreeting() {
    jobs.signUp("Ann")
    let seen = job.fake()->collect(jobs.Mail())
    assert(seen->count(jobs.Greet()) == 1)
    assert(seen->pushed(jobs.Greet())[0].name == "Ann")
}
'''


def check_dispatch(kscript, root, service):
    application(root, ["job", "queue"], {"jobs.kscript": JOBS})
    path = root / "kscript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for name in ("kscript/job", "kscript/queue", "kscript/service"):
        data["dependencies"][name]["service"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_HOME=str(root.parent / "home"))
    env.pop("KSCRIPT_ENV", None)
    (root / "tests").mkdir()
    (root / "tests/queue.test.kscript").write_text(QUEUED, encoding="utf-8")
    for args in (["lock", "--tests"], ["test", "--service", str(service), "--temp-data", "--json"]):
        proc = subprocess.run([kscript, *args], cwd=root, env=env, capture_output=True, timeout=240)
        assert proc.returncode == 0, proc.stdout
    case, = json.loads(proc.stdout)["result"]["cases"]
    assert case["passed"], case
    print("A test read what a real dispatch had queued")


def check_sign_in(kscript, root, service):
    """A session only lives in the cookie that a test sends. The configured data is not touched."""
    example = {path.name: path.read_text(encoding="utf-8") for path in (ROOT / "examples/accounts").glob("*.kscript")}
    application(root, ["auth", "http", "html", "routes", "web", "test", "test-app"], example)
    path = root / "kscript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["http"] = {"origin": "https://accounts.example.test", "referrerPolicy": ["same-origin"]}
    data["dependencies"]["kscript/auth"]["service"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    provider = root.parent / "provider"
    provider.mkdir(mode=0o700)
    program = Path(shutil.copy2(service, provider))
    real = provider / "real.sqlite"
    config = provider / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"identity": str(real)}), encoding="utf-8")
    cases, _ = run_tests(kscript, root, {"person.test.kscript": PERSON}, ["--service", str(program), "--temp-data"])
    assert len(cases) == 3 and all(case["passed"] for case in cases.values()), cases
    assert not real.exists()
    print("A test signed a person in, also by pressing the buttons, and no other request was theirs")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("service", type=Path, nargs="?")
    args = parser.parse_args()
    cli_path = args.kscript.resolve(strict=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve() / "app"
        if args.service:
            check_sign_in(cli_path, root, args.service.resolve(strict=True))
            check_dispatch(cli_path, root.parent / "queued", args.service.resolve(strict=True))
            raise SystemExit
        for step in (check_guide, check_served, check_edges, check_forms, check_live, check_other, check_same_answers, check_secrets, check_silent):
            step(cli_path, root.parent / step.__name__)
