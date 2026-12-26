"""Run with python3 -B tests/visits.py /path/to/kscript /path/to/kscript-services.

What a site keeps for a visitor, on the VM with two workers and as a built
program: a basket before any sign-in, for the browser that made it alone.
"""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlencode

from site_app import App, PAGES

MAIN = """import "kscript/component" as component
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/session" as session
import "kscript/view" as view
import "kscript/web" as web

struct Cart { books: list<int>, note?: string }
struct Secret { name: string, password: hidden string }

fn cart(request: http.Request): Cart => session.get(request, "cart") ?? {books: []}
fn show(request: http.Request): string => "{cart(request).books}"
fn add(request: http.Request, id: int): web.Response {
    let now = cart(request)
    session.put(request, "cart", {books: now.books->push(id)})
    return routes.text("{cart(request).books}")
}
fn old(request: http.Request): string {
    session.put(request, "cart", {books: "seven"})
    session.put(request, "cart", {books: ["seven"]})
    return "changed"
}
fn both(request: http.Request): string {
    session.put(request, "cart", {books: [1]})
    session.put(request, "note", "two")
    let cart = cart(request).books
    session.clear(request)
    let gone = session.get(request, "note") ?? "gone"
    session.put(request, "note", "new")
    return "{cart} {gone} {session.get(request, "note") ?? "lost"}"
}
fn plain(): string => "no visitor"
fn note(request: http.Request): string {
    session.put(request, "note", "short", keep: 1h)
    http.addCookie({name: "theme", value: "dark", maxAge: 60})
    http.addCookie({name: "theme", value: "light", maxAge: 60})
    return session.get(request, "note") ?? "none yet"
}
fn forget(request: http.Request): string {
    session.forget(request, "cart")
    return show(request)
}
fn leave(request: http.Request): string {
    session.clear(request)
    return "bye"
}
fn large(request: http.Request): string {
    try { session.put(request, "large", "x"->repeat(5000)) } catch SessionLimit as err { return "limit" }
    return "kept"
}
fn long(request: http.Request): string {
    try { session.put(request, "long", 1, keep: 31d) } catch SessionLimit as err { return "limit" }
    return "kept"
}
fn secret(request: http.Request): string {
    session.put(request, "who", Secret(name: "Ann", password: "correct horse"))
    return "kept"
}
fn fails(request: http.Request): string {
    session.put(request, "cart", {books: [9]})
    let none: list<int> = []
    return "{none[0]}"
}
fn kept(request: http.Request): string => session.get(request, "filter") ?? "none"

// A part of the page that keeps what was chosen for the next visit.
component Filter {
    request: http.Request
    action choose(filter: string) { session.put(request, "filter", filter) }
    ```html
    <form on:submit={choose}><input bind={filter}><button>Keep</button></form><p id="kept">{kept(request)}</p>
    ```
}
fn filtered(request: http.Request) => ```html
    {Filter(request: request)}
```

fn after(request: http.Request, answer: web.Response): web.Response => answer->withHeader("X-After", "1")

routes(after: after) {
    get("/", show)
    get("/plain", plain)
    get("/filter", filtered)
    post("/add/:id", add)
    post("/old", old)
    post("/both", both)
    post("/note", note)
    post("/forget", forget)
    post("/leave", leave)
    post("/large", large)
    post("/long", long)
    post("/secret", secret)
    post("/fails", fails)
}
"""


class Browser:
    """Keeps cookies as a browser does, and sees every one that it was sent."""

    def __init__(self, site):
        self.site, self.jar, self.seen = site, {}, []

    def ask(self, path, method="GET", status=200, body=b""):
        cookies = "; ".join(f"{name}={value}" for name, value in self.jar.items())
        headers = {"Sec-Fetch-Site": "same-origin", **({"Cookie": cookies} if cookies else {})}
        if body:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        answer = self.site.ask(path, method, headers, body)
        assert answer.status == status, (path, answer)
        self.seen = [value for key, value in answer.fields if key == "set-cookie"]
        for line in self.seen:
            name, value = line.split(";")[0].split("=", 1)
            self.jar.pop(name, None)
            if "Max-Age=0" not in line.replace(" ", "").split(";"):
                self.jar[name] = value
        return answer.body.decode()


def component(site):
    """A component reads and keeps values of the visitor, and no id is in its page."""
    ann = Browser(site)
    page = ann.ask("/filter")
    assert ann.seen == [] and '<p id="kept">none</p>' in page
    sealed = re.search('name="_seal" value="([^"]*)"', page)[1]
    body = urlencode({"_seal": sealed, "_call": "choose", "filter": "tea"}).encode()
    page = ann.ask("/filter?_live=filter-1", "POST", body=body)
    assert '<p id="kept">tea</p>' in page and len(ann.seen) == 1
    assert ann.jar["__Host-visit"] not in page
    assert '<p id="kept">tea</p>' in ann.ask("/filter")
    assert '<p id="kept">none</p>' in Browser(site).ask("/filter")


def check(site, name, provider):
    file = provider / "kscript-services-visits.sqlite"
    ann, bob = Browser(site), Browser(site)
    for path in ("/plain", "/"):
        ann.ask(path)
        assert ann.seen == [] and (name != "the VM" or not file.exists()), "a reader makes no visit"
    assert ann.ask("/add/7", "POST") == "[7]"
    line, = ann.seen
    cookie = re.fullmatch(r"__Host-visit=([0-9a-f]{64}); Path=/; Max-Age=2592000; Secure; SameSite=Lax; HttpOnly", line)
    assert cookie, line
    assert ann.ask("/add/8", "POST") == "[7, 8]" and ann.seen == [], "the cookie is sent once"
    for _ in range(4):
        assert ann.ask("/") == "[7, 8]" and ann.seen == []
    assert bob.ask("/") == "[]"
    # All of the first request belongs to one visit.
    fresh = Browser(site)
    assert fresh.ask("/both", "POST") == "[1] gone new"
    assert len(fresh.seen) == 1 and fresh.ask("/") == "[]" and len(fresh.jar) == 1, fresh.seen
    # An id that this site never gave out is not taken over.
    for wrong in ("0" * 64, "x", "0" * 5000, cookie[1][:-1]):
        bob.jar = {"__Host-visit": wrong}
        assert bob.ask("/") == "[]" and bob.seen == []
    bob.jar = {"__Host-visit": "0" * 64}
    bob.ask("/add/1", "POST")
    assert bob.jar["__Host-visit"] not in ("0" * 64, cookie[1]) and bob.ask("/") == "[1]"
    # Two of the same name are nobody's.
    answer = site.ask("/", headers={"Cookie": f"__Host-visit={cookie[1]}; __Host-visit={cookie[1]}"})
    assert answer.body == b"[]", answer
    held = b"".join(path.read_bytes() for path in provider.glob("kscript-services-visits*"))
    assert cookie[1].encode() not in held and oct(file.stat().st_mode & 0o777) in ("0o600", "0o666"), name

    # A cookie that a function adds goes with whatever answer is sent, the last one wins.
    assert bob.ask("/note", "POST") == "short"
    line, = bob.seen
    assert line.startswith("theme=light;"), bob.seen
    assert ann.ask("/large", "POST") == ann.ask("/long", "POST") == "limit"
    # What no longer fits the type is as if it was never there.
    ann.ask("/old", "POST")
    assert ann.ask("/") == "[]" and ann.ask("/add/3", "POST") == "[3]"
    site.quiet()
    for path in ("/secret", "/fails"):
        fresh = Browser(site)
        assert "kept" not in fresh.ask(path, "POST", 500)
        assert fresh.seen == [], "a failed answer has no cookie"
        assert "correct horse" not in site.line()
    assert bob.ask("/forget", "POST") == "[]"
    ann.ask("/leave", "POST")
    assert ann.jar == {} and ann.ask("/") == "[]"
    ann.jar = {"__Host-visit": cookie[1]}
    assert ann.ask("/") == "[]", "the id is gone with its values"


TEST = """import "kscript/test-app" as app

fn testBasket() {
    let ann = app.post("/add/7")
    assert(ann.body == "[7]" and ann->visit("/").body == "[7]")
    assert(ann->visit("/")->post("/add/8").body == "[7, 8]")
    assert(app.get("/").body == "[]")
}
"""


def asked(app, service):
    """A test is a visitor too. It gets a store of its own, which ends with it."""
    app.allow("test-app")
    # The next release has what it needs. This KScript may be a build before it.
    path = app.root / "kscript-test-app/kscript.json"
    path.write_text(json.dumps({key: value for key, value in json.loads(path.read_text()).items() if key != "kscript"}))
    app.manifest()
    app.write("tests/basket.test.kscript", TEST)
    environment = {key: value for key, value in app.environment.items() if key != "KSCRIPT_ENV"}

    def cli(*args):
        result = subprocess.run([app.kscript, *map(str, args)], cwd=app.root, env=environment, capture_output=True, timeout=240)
        assert result.returncode == 0, result
        return json.loads(result.stdout)

    cli("lock", "--env", "dev")
    cli("lock", "--tests")
    case, = cli("test", "tests/basket.test.kscript", *service, "--temp-data", "--json")["result"]["cases"]
    assert case["passed"], case


def run(kscript, services, root):
    app = App(kscript, root, {"main.kscript": MAIN}, PAGES)
    app.allow("service")
    app.allow("session", service=True, listen=True)
    app.manifest()
    service = app.provider(services)
    provider = service[1].parent
    app.lock()
    app.cli("check")
    app.build()
    for name, command in (("the VM", app.vm("--workers", "2", *service)), ("a built program", app.alone(*service))):
        with app.running(command, KSCRIPT_ENV="prod") as site:
            if command[0] == kscript:
                site.until("Serving")
            check(site, name, provider)
            component(site)
        print(f"Verified visits on {name}", flush=True)
    # Safari keeps no Secure cookie of plain http, not even on this computer.
    with app.running(app.vm("--dev", *service)) as site:
        ann = Browser(site)
        ann.ask("/add/7", "POST")
        line, = ann.seen
        assert line.startswith("visit=") and "Secure" not in line, line
        assert ann.ask("/") == "[7]"
        answer = site.ask("/add/7", "POST", {"Sec-Fetch-Site": "same-origin", "X-Forwarded-For": "203.0.113.9"})
        assert answer.get("set-cookie").startswith("__Host-visit="), answer
    asked(app, service)
    print("Verified a test that asks the site as a visitor", flush=True)
    # The right to answer is asked for by name.
    app.allow("session", service=True)
    app.manifest()
    app.cli("lock", error="KS_GRANT")
    app.allow("session", listen=True)
    app.manifest()
    app.cli("lock", error="KS_GRANT")
    print("Verified the cookie while developing, and the rights", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript", type=Path)
    parser.add_argument("services", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        run(str(args.kscript.resolve()), args.services.resolve(), Path(temporary).resolve())
