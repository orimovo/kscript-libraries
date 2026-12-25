"""kscript/test-app: a test asks the app of its project, reads its pages, follows links and keeps cookies.

Run with python3 -B tests/test_app.py /path/to/kscript.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from site_app import App

ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = ROOT / "libraries"
EDGE = '''import "kscript/test-app" as app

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
        manifest = json.loads((folder / "kscript.json").read_text(encoding="utf-8"))
        # The next release has what it needs. This KScript may be a build before it.
        manifest.pop("kscript", None)
        (root / folder.name / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        deps[name] = {"path": folder.name}
        pending.extend(manifest["dependencies"])
    deps["kscript/routes"]["listen"] = True
    (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "main": "main.kscript", "dependencies": deps}), encoding="utf-8")
    (root / "main.kscript").write_text(main, encoding="utf-8")
    (root / "tests").mkdir()
    for name, text in tests.items():
        (root / "tests" / f"{name}.test.kscript").write_text(text, encoding="utf-8")


def cases(kscript, root, path):
    env = dict(os.environ, KSCRIPT_HOME=str(root.parent / "home"))
    env.pop("KSCRIPT_ENV", None)

    def cli(*args):
        proc = subprocess.run([kscript, *args], cwd=root, env=env, capture_output=True, timeout=120)
        return json.loads(proc.stdout)

    for args in (["lock", "--env", "dev"], ["lock", "--tests"]):
        reply = cli(*args)
        assert not reply.get("diagnostics"), (args, reply)
    report = cli("test", path, "--locked", "--json")
    assert "result" in report, report
    return {case["name"]: case for case in report["result"]["cases"]}


def guide(kscript, root):
    """The example of the guide, with its packages."""
    text = (LIBRARIES / "kscript-test-app/README.md").read_text(encoding="utf-8")
    main, test = re.findall(r"^```kscript\n(.*?)^```$", text, re.M | re.S)
    project(root, main, {"people": test})
    found = cases(kscript, root, "tests/people.test.kscript")
    assert len(found) == 4 and all(case["passed"] for case in found.values()), found


def served(kscript, root):
    """What the tests of the guide saw is what a visitor gets, on the VM and from the built program."""
    text = (LIBRARIES / "kscript-test-app/README.md").read_text(encoding="utf-8")
    main = re.findall(r"^```kscript\n(.*?)^```$", text, re.M | re.S)[0]
    root.mkdir()
    app = App(str(kscript), root, {"main.kscript": main})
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


def quoted(text):
    return json.dumps(text, ensure_ascii=False).replace("{", "\\{")


def edges(kscript, root):
    project(root, APP.replace("PAGE", quoted(PAGE)).replace("LINKS", quoted(LINKS)), {"edge": EDGE})
    found = cases(kscript, root, "tests/edge.test.kscript")
    failed = {name: case for name, case in found.items() if not case["passed"]}
    assert set(failed) == REFUSED | {"testShown"}, failed
    for name in REFUSED:
        # Refused before the app was asked.
        assert failed[name]["diagnostic"]["code"] == "KS_THROW" and not failed[name].get("requests"), failed[name]
    shown = failed["testShown"]["diagnostic"]
    assert shown["code"] == "KS_THROW" and "Next page" in shown["actual"], shown


def other(kscript, root):
    """Only a test may ask the app."""
    project(root, 'import "kscript/test-app" as app\nimport "kscript/routes" as routes\necho app.get("/").status\n', {})
    result = subprocess.run([kscript, "lock", "main.kscript"], cwd=root, capture_output=True, timeout=120)
    assert json.loads(result.stdout)["diagnostics"][0]["code"] == "KS_TEST_ONLY", result


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    cli_path = parser.parse_args().kscript.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="kscript-test-app-") as folder:
        for check in guide, served, edges, other:
            check(cli_path, Path(folder).resolve() / check.__name__)
            print(f"test app: {check.__name__} passed", flush=True)
