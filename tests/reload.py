"""Run with python3 -B tests/reload.py /path/to/kscript.

`kscript serve` takes over a saved change while it answers, on one worker and on
two. A change that is wrong never replaces the version that answers. Production,
--locked, --no-reload and a built program keep the version that started.
"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import tempfile
import threading
import time

from locks import holds_no_rights

import socket_server
from site_app import App

MAIN = """import "kscript/http" as http
import "kscript/routes" as routes
import "acme/tool" as tool
import "./books.kscript" as books
let shelf = ["one"]
let title = tool.first(shelf)
let same = shelf[0]
fn page(): web.Response => routes.html("<h1>old</h1>")
fn open(): web.Response => routes.html("<h1>open</h1>")->withHeader("Content-Security-Policy", "default-src 'self'")
routes() {
    get("/", page)
    get("/open", open)
    get("/books", books.list)
}
"""
MAIN = MAIN.replace('import "./books', 'import "kscript/web" as web\nimport "./books')
BOOKS = 'export fn list(): string => "first"\n'
POLICY = {"http": {"contentSecurityPolicy": ["default-src 'self'"]}}
OWN = {"Sec-Fetch-Site": "same-origin"}
OPENS = {"Sec-Fetch-Dest": "document", "Accept": "text/html"}


def site_of(kscript, root):
    app = App(kscript, root, {"main.kscript": MAIN, "books.kscript": BOOKS, "public/site.css": "a{}"}, settings=POLICY)
    library = {"schemaVersion": 1, "name": "acme/tool", "version": "1.0.0", "kind": "library", "exports": {".": "index.kscript"},
               "capabilities": [], "dependencies": {}}
    app.write("tool/kscript.json", json.dumps(library))
    app.write("tool/index.kscript", "export fn first(items: list<string>): string => items[0]\n")
    app.dependencies["acme/tool"] = {"path": "tool"}
    app.manifest()
    app.lock()
    return app


def version(site, **headers):
    answer = site.ask("/_kscript/reload", headers={**OWN, **headers})
    return json.loads(answer.body) if answer.status == 200 else None


def becomes(site, path, text, seconds=25):
    """Waits for the new version. Every answer until then is a whole one of the old version."""
    end, seen = time.monotonic() + seconds, set()
    while time.monotonic() < end:
        answer = site.ask(path)
        assert answer.status == 200, (path, answer)
        if text in answer.body:
            return
        seen.add(answer.body)
        assert len(seen) == 1, seen
        time.sleep(0.05)
    raise AssertionError((path, text, seen, site.quiet()))


def said(site):
    """The log without a line for each answer."""
    return [line for line in site.quiet() if not line.startswith("GET ")]


def pages(site):
    """A page that the browser opens has the script, and its policy allows that alone."""
    for path in "/", "/open":
        plain = site.ask(path)
        opened = site.ask(path, headers=OPENS)
        assert opened.body.startswith(plain.body) and b"<script" not in plain.body, opened
        added = opened.body[len(plain.body):]
        assert added.startswith(b"<script>") and added.endswith(b"</script>"), (path, opened)
        script = added[len(b"<script>"):-len(b"</script>")]
        digest = base64.b64encode(hashlib.sha256(script).digest()).decode()
        policy = dict(rule.strip().split(" ", 1) for rule in opened.get("content-security-policy").split(";"))
        assert f"'sha256-{digest}'" in policy["script-src"].split(), policy
        assert "'unsafe-inline'" not in str(policy)
        assert "'self'" in policy.get("connect-src", policy["default-src"]), policy
        assert int(opened.get("content-length")) == len(opened.body)
        assert "sha256" not in plain.get("content-security-policy")
    # A form, a part of a page and another name of this computer get none.
    assert b"<script" not in site.ask("/", "HEAD", OPENS).body
    assert b"<script" not in site.ask("/", headers={"Sec-Fetch-Dest": "empty"}).body
    assert b"<script" not in site.ask("/", headers=OPENS, host="books.example").body


def refused(site):
    """Only a page of this site at this computer learns the version."""
    for headers, host in (({}, "localhost"), ({"Sec-Fetch-Site": "cross-site"}, "localhost"), (OWN, "books.example"),
                          ({**OWN, "X-Forwarded-For": "203.0.113.9"}, "localhost")):
        assert site.ask("/_kscript/reload", headers=headers, host=host).status == 404, (headers, host)


def saves(kscript, root, workers):
    app = site_of(kscript, root)
    with app.running(app.vm("--dev", "--workers", workers, "--public", "public")) as site:
        site.until("Reloads on a save")
        assert site.ask("/books").body == b"first"
        first = version(site)
        assert first["problem"] is None, first
        pages(site)
        refused(site)

        # Many ask while the version changes. Nobody is refused.
        stop, wrong = threading.Event(), []

        def visitor():
            while not stop.is_set():
                answer = site.ask("/")
                if answer.status != 200:
                    wrong.append(answer)
                # Without a pause a fast Mac runs out of ports: each stays taken for a while.
                time.sleep(0.005)
        visitors = [threading.Thread(target=visitor) for _ in range(3)]
        [each.start() for each in visitors]
        app.write("books.kscript", BOOKS.replace("first", "second"))
        becomes(site, "/books", b"second")
        stop.set()
        [each.join() for each in visitors]
        assert not wrong, wrong
        site.until(r"Reloaded books\.kscript in \d+ ms")
        second = version(site)
        assert second["version"] != first["version"], second

        # A mistake: the version before it answers, and the page can say where.
        app.write("books.kscript", "export fn list(): int => \"third\"\n")
        site.until(r"books\.kscript:1:\d+")
        site.until("still answers")
        assert site.ask("/books").body == b"second"
        wrong = version(site)
        assert re.fullmatch(r"books\.kscript:1:\d+ KS_\w+", wrong["problem"]), wrong
        said(site)
        time.sleep(2.5)
        assert not said(site), "it says a mistake once"
        app.write("books.kscript", BOOKS.replace("first", "fourth"))
        becomes(site, "/books", b"fourth")
        # The mistake is gone with the line, a moment after the first answer.
        site.until(r"Reloaded books\.kscript in \d+ ms")
        assert version(site)["problem"] is None

        # An emptied file does not take its packages out of the lock.
        lock = (app.root / "kscript.dev.lock").read_bytes()
        app.write("main.kscript", "")
        site.until("still answers")
        app.write("main.kscript", MAIN.replace("old", "whole"))
        becomes(site, "/", b"whole")
        assert (app.root / "kscript.dev.lock").read_bytes() == lock
        app.write("main.kscript", MAIN)
        becomes(site, "/", b"old")

        # It compiles and ends before it takes a request.
        app.write("main.kscript", MAIN.replace("shelf[0]", "shelf[3]"))
        site.until(r"main\.kscript:8 KS_INDEX")
        assert b"old" in site.ask("/").body and site.ask("/books").body == b"fourth"
        assert "KS_INDEX" in version(site)["problem"]
        app.write("main.kscript", MAIN.replace("old", "new"))
        becomes(site, "/", b"new")

        # A file that is new, and one that was missing.
        app.write("main.kscript", MAIN.replace("./books", "./late"))
        site.until("still answers")
        app.write("late.kscript", BOOKS.replace("first", "late"))
        becomes(site, "/books", b"late")

        # A style changes the page and no program.
        before = version(site)["version"]
        site.quiet()
        app.write("public/site.css", "a{color:red}")
        end = time.monotonic() + 10
        while version(site)["version"] == before:
            assert time.monotonic() < end
            time.sleep(0.1)
        assert not said(site)

        # A right needs a review, and then a start.
        site.quiet()
        app.dependencies["acme/tool"]["host"] = ["clock"]
        app.manifest()
        if not holds_no_rights(app.root):
            site.until("KS_LOCK")
            app.cli("lock")
        site.until("KS_RESTART")
        assert site.ask("/books").body == b"late"
        del app.dependencies["acme/tool"]["host"]
        app.manifest()
        app.cli("lock")
        site.until("saved one")
        assert version(site)["problem"] is None


def sockets(kscript, root):
    app = App(kscript, root, {"main.kscript": socket_server.MAIN})
    app.allow("socket")
    app.manifest()
    app.lock()
    with app.running(app.vm("--dev")) as site:
        stream, status = socket_server.handshake(site.address, "/s/open")
        assert status == 101
        app.write("main.kscript", socket_server.MAIN.replace('"echo")', '"again")'))
        stream.settimeout(20)
        assert socket_server.closed(stream) == 1012
        stream.close()
        stream, status = socket_server.handshake(site.address, "/s/open")
        socket_server.write(stream, "echo")
        assert socket_server.text(stream) == "again"
        stream.close()


def still(kscript, root):
    """Where nothing reloads: the page, the address and the program stay."""
    runs = [(lambda app: app.vm(), {}), (lambda app: app.vm("--dev", "--no-reload"), {}),
            (lambda app: app.vm("--dev", "--locked"), {}), (lambda app: app.vm("--dev"), {"KSCRIPT_ENV": "prod"}),
            (lambda app: app.vm("--dev", "--env", "prod"), {}), (lambda app: app.alone(), {})]
    # The file counts where the shell names nothing.
    runs += [(lambda app: app.vm("--dev"), file) for file in ("KSCRIPT_ENV=prod\n", "KSCRIPT_ENV=production\n", 'KSCRIPT_ENV="prod\n')]

    # Each run has a project of its own, which it saves over.
    def one(number, run):
        made, environment = run
        (root / str(number)).mkdir()
        app = site_of(kscript, root / str(number))
        app.build()
        command = made(app)
        if isinstance(environment, str):
            app.write(".env", environment)
            app.environment.pop("KSCRIPT_ENV", None)
            environment = {}
        app.write("books.kscript", BOOKS)
        with app.running(command, **environment) as site:
            app.write("books.kscript", BOOKS.replace("first", "second"))
            assert version(site) is None, command
            assert b"<script" not in site.ask("/", headers=OPENS).body, command
            time.sleep(1.5)
            assert site.ask("/books").body == b"first", command
            assert not any("Reload" in line for line in site.quiet()), command

    with ThreadPoolExecutor(len(runs)) as pool:
        list(pool.map(one, *zip(*enumerate(runs))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    kscript = parser.parse_args().kscript.resolve()
    with tempfile.TemporaryDirectory(prefix="kscript-reload-") as folder:
        root = Path(folder).resolve()
        checks = {"one": lambda at: saves(kscript, at, 1), "two": lambda at: saves(kscript, at, 2),
                  "sockets": lambda at: sockets(kscript, at), "still": lambda at: still(kscript, at)}

        def check(name):
            (root / name).mkdir()
            checks[name](root / name)
            print(f"reload: {name} passed", flush=True)

        # Each has a folder of its own.
        with ThreadPoolExecutor(len(checks)) as pool:
            list(pool.map(check, checks))


if __name__ == "__main__":
    main()
