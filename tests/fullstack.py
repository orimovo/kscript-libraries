"""Exercise the private reading list with the locked developer CLI and standalone builds.

Add --browser to sign up, in and out with Chromium, as in browser_auth.py.
"""

import argparse
from contextlib import closing
import http.client
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
from urllib.parse import urlencode

import newer
from browser_auth import configure, sign_in_with_chromium
from web import listening
from webstack import FORM, ROOT, SUFFIX, run


HOST = "books.example.test"
ORIGIN = "https://" + HOST
TITLE = 'Joë & <script> "Read" {title} $1'
SAFE = 'Joë &amp; &lt;script&gt; &quot;Read&quot; {title} $1'


def prepare(cli, app):
    shutil.copytree(ROOT / "examples/fullstack", app)
    manifest = app / "kscript.json"
    original = manifest.read_text(encoding="utf-8")
    spec = json.loads(original)
    for name, dep in spec["dependencies"].items():
        if name.startswith("kscript/"):
            shutil.copytree(ROOT / "libraries" / dep["path"], app / dep["path"])
            newer.loosen(app / dep["path"])
    # Remove each service delegation independently.
    for dep in spec["dependencies"].values():
        if dep.pop("service", False):
            manifest.write_text(json.dumps(spec), encoding="utf-8")
            run([cli, "lock"], app, "KS_GRANT")
            dep["service"] = True
    manifest.write_text(original, encoding="utf-8")
    probe = app / "invalid.kscript"
    for source, error in [
        ('import "./books.kscript" as books\nlet invalid: books.Pages = 0', "KS_REFINEMENT"),
        ('import "kscript/middleware" as gate\nlet invalid: gate.Guard = {allowed: "yes", failure: 403}', "KS_TYPE"),
        ('import "example/book-card" as card\necho card {title: 42, description: "x"}', "KS_TYPE"),
    ]:
        probe.write_text(source + "\n", encoding="utf-8")
        run([cli, "lock", probe.name], app, error)
    probe.unlink()


def build(cli, app, entry):
    # Each executable gets its own entry lock and a clean application directory.
    run([cli, "lock", entry + ".kscript"], app)
    run([cli, "check", entry + ".kscript", "--locked"], app)
    output = app / (entry + SUFFIX)
    run([cli, "build", entry + ".kscript", "--out", output, "--locked"], app)
    return output


def rows(path, query):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(query).fetchall()


def browser(address):
    def request(path, status=200, cookie=None, data=None, **extra):
        headers = {"Host": HOST}
        if cookie:
            headers["Cookie"] = cookie
        if data is not None:
            headers.update({"Origin": ORIGIN, "Content-Type": FORM, "Sec-Fetch-Site": "same-origin"})
        headers.update(extra)
        with closing(http.client.HTTPConnection(*address, timeout=12)) as client:
            client.request("POST" if data is not None else "GET", path,
                           urlencode(data) if data is not None else None, headers)
            response = client.getresponse()
            body = response.read().decode()
        assert response.status == status, (path, status, response.status)
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("X-Frame-Options") == "DENY"
        # Without this a real browser posts `Origin: null` and is refused.
        holds = "<form" in body
        assert response.getheader("Referrer-Policy") == ("same-origin" if holds else "no-referrer")
        assert "<script>" not in body or path.startswith("/api/books/")
        assert not cookie or cookie.split("=", 1)[1] not in body
        if status < 400:
            kind = "application/json" if path.startswith("/api/books/") else "text/html; charset=utf-8"
            assert response.getheader("Content-Type") == kind
        issued = response.getheader("Set-Cookie", "")
        if issued:
            assert issued.endswith("; Secure; HttpOnly; SameSite=Lax")
        return body, issued.split(";")[0]

    return request


def proof(page):
    tokens = set(re.findall(r'name="csrf" value="([a-f0-9]{64})"', page))
    assert len(tokens) == 1
    return tokens.pop()


def account(request, name):
    page, guest = request("/fr/shelf")
    assert "Connexion" in page and guest.startswith("__Host-kscript=")
    fields = dict(csrf=proof(page), address=f"{name}@example.test", password="Disposable passphrase!")
    request("/register", 202, guest, fields)
    request("/login", 403, guest, dict(fields, password="Incorrect passphrase!"))
    _, cookie = request("/login", 200, guest, fields)
    assert cookie and cookie != guest
    page, _ = request("/shelf", cookie=cookie)
    assert "Add book" in page and SAFE not in page
    csrf = proof(page)
    request("/register", 403, cookie, dict(fields, csrf=csrf))
    return cookie, csrf


def exercise(request, jobs):
    assert "<article>" in request("/")[0]
    assert 'lang="fr"' in request("/fr")[0]
    request("/missing", 404)
    request("/books", 405)
    request("/shelf", 403, Host="localhost")
    request("/api/books/1", 403)
    a, csrf = account(request, "ada")
    b, other = account(request, "bea")
    create = dict(csrf=csrf, title=TITLE, pages=41)
    request("/books", 403, None, create)
    request("/books", 422, a, dict(title=TITLE, pages=41))
    request("/books", 403, a, dict(create, csrf=other))
    request("/books", 403, a, create, Origin="https://elsewhere.example.test")
    request("/books", 403, a, create, **{"Sec-Fetch-Site": "cross-site"})
    request("/books", 415, a, create, **{"Content-Type": "text/plain"})
    request("/books", 400, a, [*create.items(), ("pages", "1")])
    for invalid in [dict(owner="bea"), dict(pages=0), dict(pages=10001), dict(title=" ")]:
        request("/books", 422, a, dict(create, **invalid))
    request("/books", 201, a, create)
    page, _ = request("/fr/shelf", cookie=a)
    assert SAFE in page and 'href="/api/books/1"' in page and "41 pages" in page
    assert SAFE not in request("/shelf", cookie=b)[0]
    item = "/api/books/1"
    request(item, 403, a, Authorization="Bearer bad")
    request(item, 404, b)
    request("/api/books/01", 404, a)
    request("/plan", 404, b, dict(csrf=other, id=1))
    assert not rows(jobs, "SELECT id FROM jobs")
    assert json.loads(request(item, 200, a)[0]) == dict(id=1, title=TITLE, pages=41, days=0)
    for _ in range(2):
        request("/plan", 202, a, dict(csrf=csrf, id=1))
    assert rows(jobs, "SELECT name, payload FROM jobs") == [("reading-plan", "1")]
    return a, csrf


def verify(cli, provider, root, visual=False):
    web = root / "web"
    prepare(cli, web)
    workers = root / "workers"
    shutil.copytree(web, workers)
    tasks = root / "tasks"
    shutil.copytree(web, tasks)
    migrate = build(cli, tasks, "migrate")
    worker = build(cli, workers, "worker")
    server = build(cli, web, "main")
    for native in (False, True):
        private = root / ("native" if native else "vm")
        private.mkdir(mode=0o700)
        stores = {name: str(private / (name + ".sqlite")) for name in ["database", "identity", "jobs"]}
        service = configure(provider, private / "app", stores)
        background = configure(provider, private / "worker", {k: stores[k] for k in ["database", "jobs"]})
        setup = configure(provider, private / "setup", {"database": stores["database"]})

        def execute(directory, executable, grant):
            command = [executable] if native else [cli, "run", executable.stem + ".kscript"]
            lock = [] if native else ["--locked"]
            run([*command, *lock], directory, "KS_GRANT")
            run([*command, "--service", grant, *lock], directory)

        for _ in range(2):
            execute(tasks, migrate, setup)
        flags = ["--service", service, "--workers", "2"]
        command = ([server, "--serve", "--listen", "127.0.0.1:0", *flags] if native else
                   [cli, "serve", "--port", "0", *flags, "--locked"])
        with listening(command, web) as (_, address):
            cookie, csrf = exercise(browser(address), stores["jobs"])
            if visual:
                sign_in_with_chromium(HOST, address, private, "/shelf")
        # Process the queued request with no access to the session store.
        execute(workers, worker, background)
        assert rows(stores["database"], "SELECT title, pages, days FROM books") == [(TITLE, 41, 3)]
        assert not rows(stores["jobs"], "SELECT id FROM jobs")
        with listening(command, web) as (_, address):
            request = browser(address)
            assert json.loads(request("/api/books/1", 200, cookie)[0])["days"] == 3
            shelf, _ = request("/shelf", 200, cookie)
            assert SAFE in shelf and "3 days of reading" in shelf
            request("/logout", 200, cookie, dict(csrf=csrf))
            request("/api/books/1", 403, cookie)
            request("/plan", 403, cookie, dict(csrf=csrf, id=1))

    manifest = web / "kscript.json"
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    spec["dependencies"]["example/book-card"]["path"] = "compact"
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    run([cli, "check", "--locked"], web, "KS_LOCK_DRIFT")
    run([cli, "lock"], web)
    why = subprocess.check_output([cli, "tree", "main.kscript", "--why", "example/book-card", "--locked"],
                                  cwd=web, timeout=30)
    card = json.loads(why)["result"]
    assert card["version"] == "2.0.0" and not card["effectiveGrants"] and not card.get("serviceDelegated")
    with listening([cli, "serve", "--port", "0", "--locked"], web) as (_, address):
        page, _ = browser(address)("/")
        assert "<strong>Terre des hommes</strong>" in page and "<article>" not in page


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    if not newer.understands(args.cli.resolve()):
        raise SystemExit
    with tempfile.TemporaryDirectory() as directory:
        verify(args.cli.resolve(), args.provider.resolve(), Path(directory).resolve(), args.browser)
    print("Reading list passed locked VM, standalone, guards, persistence, worker and package replacement")
