"""Run with python3 -B tests/failure_log.py /path/to/kscript. Loopback only.

A request that fails has one line in the log, with names from the program and
never what the visitor sent or what the error says. While a person develops, the
terminal and the browser also show the message and the lines of the project.
Each part runs on the VM, as a built program and as a native build.
"""

import argparse
from pathlib import Path
import re
import tempfile

from site_app import App

MAIN = """import "kscript/routes" as routes
import "./routes/books.kscript" as books

fn note(): string => "note"
routes {
    get("/", note)
    get("/books/:id", books.show)
    get("/thrown/:id", books.thrown)
    get("/checked/:id", books.checked)
    get("/down", books.down)
    get("/told", books.told)
    get("/caught", books.caught)
    get("/typed", books.typed)
    get("/masked", books.masked)
    get("/missing", books.missing)
}
"""
BOOKS = """import "kscript/routes" as routes
import "kscript/web" as web

error Down(status: 503)
error Told(status: 503, exposed)

fn parts(id: int): list<string> => "a:{id}"->split(":")

export fn show(id: int): string {
    let found = parts(id)
    return found[4]
}
fn deep(id: int): string {
    throw Broken "secret-message {id}"
}
export fn thrown(id: int): string => deep(id)
fn number(value: any): int {
    let number: int = value
    return number
}
export fn checked(id: int): string => "{number("text {id}")}"
export fn typed(): string => "{number("text")}"
export fn down(): string { throw Down "secret-message" }
export fn told(): string { throw Told "for the visitor" }
export fn caught(): string {
    let text = deep(1) catch => "fine"
    return text
}
export fn masked(): web.Response => routes.text("secret-message", status: 500)
export fn missing(): string { throw NotFound "secret-message" }
"""
WANTED = {
    # path: (status, error, line it stands on, a caller among the callers)
    "/books/77": (500, "KS_INDEX", "return found[4]", None),
    "/thrown/77": (500, "Broken", 'throw Broken', "export fn thrown"),
    "/checked/77": (500, "KS_TYPE", "let number: int", "export fn checked"),
    "/typed": (500, "KS_TYPE", "let number: int", "export fn typed"),
    "/down": (503, "Down", "export fn down", None),
    "/told": (503, "Told", "export fn told", None),
    "/masked": (500, None, None, None),
}


def place(text):
    """`file:line` of the first line that holds this text."""
    lines = BOOKS.split("\n")
    return "routes/books.kscript:%d" % (1 + next(i for i, line in enumerate(lines) if text in line))


def fields(line):
    message, *rest = re.split(r" (?=[a-z]+=)", line)
    return message, dict(part.split("=", 1) for part in rest)


def log(site, name):
    routes = {"/books/77": "/books/:id", "/thrown/77": "/thrown/:id", "/checked/77": "/checked/:id"}
    for path, (status, error, at, caller) in WANTED.items():
        answer = site.ask(path + "?key=secret-query", headers={"X-Key": "secret-header", "Cookie": "a=secret-cookie"})
        assert answer.status == status, (name, answer)
        assert (b"for the visitor" in answer.body) == (path == "/told") and b"secret" not in answer.body, (name, answer)
        assert b"kscript" not in answer.body, (name, answer)
        message, found = fields(site.line())
        assert message == "Request failed" and found["method"] == "GET", (name, message, found)
        assert (found["route"], found["status"], found.get("error")) == (routes.get(path, path), str(status), error), (name, found)
        assert found.get("at") == (at and place(at)), (name, path, found)
        if caller:
            assert place(caller) in found["calls"].split(","), (name, path, found)
        assert found["ms"].isdigit() and not {"path", "message"} & set(found), (name, found)
        assert "secret" not in str(found) and "77" not in str(found), (name, found)
    # What a handler deals with itself, or a visitor got wrong, is no failure.
    for path, status in (("/", 200), ("/caught", 200), ("/missing", 404), ("/nowhere", 404), ("/books/x", 404)):
        assert site.ask(path).status == status, (name, path)
    assert site.quiet() == [], name


def requests(site, name):
    for path, route, status in (("/?a=secret", "/", 200), ("/missing", "/missing", 404), ("/secret", None, 404)):
        site.ask(path)
        message, found = fields(site.line())
        assert message == "Request answered" and (found.get("route"), found["status"]) == (route, str(status)), (name, found)
        assert "secret" not in str(found), (name, found)


def developing(site):
    site.until("Reloads")
    answer = site.ask("/")
    assert answer.status == 200 and re.fullmatch(r"GET / 200 \d+ ms", site.line())
    for path in ("/books/77", "/thrown/77", "/checked/77"):
        status, error, at, caller = WANTED[path]
        answer = site.ask(path + "?key=secret-query", headers={"Origin": "http://localhost:5173"})
        page = answer.body.decode()
        assert answer.status == status and answer.get("content-type") == "text/plain; charset=utf-8", answer
        assert (answer.get("x-content-type-options"), answer.get("access-control-allow-origin")) == ("nosniff", None), answer
        assert error in page and f"GET {path}" in page and place(at) in page and at in page, page
        assert ("secret-message 77" in page) == (path == "/thrown/77") and "secret-query" not in page, page
        assert caller is None or place(caller) in page, page
        _, found = fields(site.line())
        assert found["path"] == path and ("message" in found) == (error == "Broken"), found
        assert site.ask(path, "HEAD").body == b""
        site.line()
    # What a visitor may read stays as it is.
    assert b"for the visitor" in site.ask("/told").body
    site.line()
    # Another name for this computer is no proof that its owner asks.
    for headers, host in (({}, "books.example"), ({"X-Forwarded-For": "203.0.113.9"}, "localhost")):
        answer = site.ask("/thrown/77", headers=headers, host=host)
        assert (answer.status, b"secret" in answer.body) == (500, False), answer
        assert "secret" not in site.line()


def run(kscript, root):
    app = App(kscript, root, {"main.kscript": MAIN, "routes/books.kscript": BOOKS})
    app.lock()
    app.cli("check")
    app.build()
    native = app.build("--native", name="native-")
    production = {"KSCRIPT_ENV": "prod"}
    for name, command in (("the VM", app.vm("--dev")), ("two workers", app.vm("--workers", "2")), ("a built program", app.alone()),
                          ("a native build", app.alone(exe=native))):
        with app.running(command, **production) as site:
            if command[0] == kscript:
                site.until("Serving")
            log(site, name)
        print(f"Verified the log of {name}", flush=True)
    with app.running(app.vm("--dev")) as site:
        developing(site)
    print("Verified the page of a failure", flush=True)

    app.settings = {"http": {"log": "requests"}}
    app.manifest()
    app.lock()
    app.build()
    for name, command in (("the VM", app.vm()), ("a built program", app.alone())):
        with app.running(command, **production) as site:
            if command[0] == kscript:
                site.until("Serving")
            requests(site, name)
    app.settings = {"http": {"log": "messages"}}
    app.manifest()
    app.cli("lock", error="KS_MANIFEST")
    print("Verified a line for every request", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as temporary:
        run(str(parser.parse_args().kscript.resolve()), Path(temporary).resolve())
