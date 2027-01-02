"""Check each package README against local sources with a host CLI and kscript-services.

Run with python3 -B tests/readme_examples.py /path/to/kscript /path/to/kscript-services.
JSON is parsed. Shell examples are checked with sh -n and never executed.
Examples requiring an external service, display or executable are checked in
context and must fail without a grant. No external resource is used.
"""

import argparse
from collections import Counter
from html import unescape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlencode

from document_files import font
import newer
from web import HOST, listening, send, verify


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from compiler_range import satisfies

PACKAGES = {p.name: p for tree in ("libraries", "providers") for p in (ROOT / tree).glob("kscript-*")}
# Make a disappeared fence or a new example that needs a fixture visible in CI.
INVENTORY = {
    "ai": 6,
    "api-app": 0,
    "auth": 11,
    "backups": 1,
    "bucket": 3,
    "cache": 1,
    "caddy": 1,
    "calendar": 6,
    "chrome": 1,
    "client": 8,
    "clock": 1,
    "collections": 1,
    "color": 1,
    "component": 9,
    "console": 5,
    "convert": 2,
    "country": 1,
    "crypto": 6,
    "csv": 1,
    "database": 3,
    "debug": 0,
    "desktop": 3,
    "desktop-app": 0,
    "dev": 0,
    "docker": 4,
    "docs": 0,
    "docs-site": 1,
    "document": 9,
    "event": 1,
    "fly": 1,
    "graph": 7,
    "html": 2,
    "http": 4,
    "i18n": 5,
    "ide": 0,
    "invoice": 2,
    "io": 8,
    "job": 4,
    "json": 1,
    "kubernetes": 1,
    "latex": 2,
    "lets-encrypt": 1,
    "log": 2,
    "lsp": 0,
    "mail": 6,
    "mailpit": 1,
    "mariadb": 1,
    "markdown": 6,
    "mask": 2,
    "math": 4,
    "mcp": 0,
    "meilisearch": 1,
    "middleware": 1,
    "migration": 7,
    "money": 2,
    "mysql": 1,
    "net": 1,
    "nginx": 1,
    "oidc": 0,
    "oidc-provider": 0,
    "openapi": 2,
    "orm": 14,
    "pdf": 4,
    "policy": 1,
    "postgres": 1,
    "process": 3,
    "providers": 2,
    "query": 1,
    "queue": 8,
    "random": 1,
    "redis": 2,
    "redis-provider": 1,
    "release": 2,
    "report": 4,
    "retry": 1,
    "router": 1,
    "rooms": 1,
    "routes": 12,
    "run": 1,
    "rustfs": 1,
    "schedule": 2,
    "search": 1,
    "search-server": 2,
    "server": 5,
    "service": 0,
    "service-plan": 1,
    "session": 1,
    "settings": 2,
    "shared": 1,
    "socket": 1,
    "sql": 4,
    "static-site": 1,
    "storage": 1,
    "style": 2,
    "systemd": 1,
    "terminal": 3,
    "test": 1,
    "test-app": 2,
    "timezone": 2,
    "unicode": 1,
    "units": 1,
    "url": 3,
    "valkey": 1,
    "view": 2,
    "web": 3,
    "web-app": 0,
    "website": 1,
    "word": 2,
    "worker": 0,
    "xml": 1,
    "zip": 1,
}
# What the model says to each example of kscript/ai.
SAID = {
    "ai:1": '"The Loire"',
    "ai:2": '{category: "bug", urgency: 4, summary: "Blank", order: null}',
    "ai:3": '"never", ai.says("Sent", when: "order 42")',
    "ai:4": 'ai.says("Tea is", stop: length)',
}
# The files that an example saves, and how they start.
SAVES = {"word:1": {"birds.docx": b"PK"}, "zip:1": {"may.zip": b"PK"}, "invoice:1": {"invoice.pdf": b"%P", "invoice.docx": b"PK"}}
# Not UTF-8 text.
PICTURE = b"\x89PNG\r\n\x1a\n\x00\xff"
# What a person types.
TYPED = {"terminal:1": b"Joan\n2\nyes\n", "terminal:2": b"7\n42\n"}
NEEDS_HOST = {
    "client:1": "external HTTPS origin",
    "client:2": "external HTTPS origin",
    "client:3": "external HTTPS origin",
    "client:4": "external HTTPS origin",
    "client:5": "external HTTPS origin",
    "client:6": "external HTTPS origin",
    "client:7": "external HTTPS origin",
    "client:8": "external HTTPS origin",
    "report:1": "external HTTPS origin",
    "bucket:1": "S3 server",
    "bucket:2": "S3 server",
    "bucket:3": "S3 server",
    "desktop:1": "interactive display",
    "desktop:2": "interactive display",
    "desktop:3": "interactive display",
    "net:1": "TCP echo service",
    "openapi:2": "client origin",
    "process:1": "trusted executable",
    "process:3": "trusted executable",
    "redis:1": "Redis server",
    "redis:2": "Redis server",
    "release:2": "deployed health endpoint",
    "rooms:1": "upgraded WebSocket connection",
    "search-server:1": "Meilisearch server",
    "search-server:2": "Meilisearch server",
    "socket:1": "upgraded WebSocket connection",
}
DELEGATED = {
    "report",
    "ai",
    "auth",
    "bucket",
    "client",
    "crypto",
    "database",
    "event",
    "job",
    "mail",
    "migration",
    "oidc",
    "orm",
    "queue",
    "redis",
    "rooms",
    "schedule",
    "search-server",
    "session",
    "shared",
    "sql",
    "worker",
}


def inventory():
    found, totals = {}, Counter()
    for folder in sorted(PACKAGES.values()):
        package = folder / "kscript.json"
        slug = package.parent.name.removeprefix("kscript-")
        readme = package.parent / "README.md"
        text = readme.read_text(encoding="utf-8") if readme.exists() else ""
        examples = []
        # Graph, mask, LaTeX and HTML literals contain their own triple backticks.
        for _, language, code in re.findall(r"^(`{3,}|~{3,})(\w+)\n(.*?)^\1$", text, re.M | re.S):
            totals[language] += 1
            if language == "json":
                json.loads(code)
            elif language == "kscript":
                examples.append(code)
            elif language == "text":
                # Declaration forms shown for reading, not for running.
                pass
            else:
                assert language == "sh", (readme, language)
                check = subprocess.run(["sh", "-n"], input=code.encode(), capture_output=True, timeout=5)
                assert check.returncode == 0, (readme, check.stderr)
        found[slug] = len(examples)
        for index, code in enumerate(examples, 1):
            yield f"{slug}:{index}", code, examples[0]
    assert found == INVENTORY, (found, INVENTORY)
    print(f"{len(found)} packages, {dict(totals)} fenced examples")


def project(app, sources, ahead):
    # Use only the imported packages and their shared dependencies.
    deps = {}
    pending = re.findall(r'^import "(kscript/[^"]+)"', sources, re.M)
    while pending:
        name = pending.pop()
        if name in deps:
            continue
        slug = name.split("/")[1]
        path = PACKAGES["kscript-" + slug]
        spec = json.loads((path / "kscript.json").read_text(encoding="utf-8"))
        assert spec["name"] == name
        shutil.copytree(path, app / path.name)
        if ahead:
            newer.loosen(app / path.name)
        deps[name] = {"path": path.name}
        if slug in ("rooms", "routes", "session", "socket"):
            deps[name]["listen"] = True
        if slug in DELEGATED:
            deps[name]["service"] = True
        if slug == "client" and "client.download(" in sources or slug == "bucket" and "->download(" in sources:
            deps[name]["write"] = True
        if slug in ("bucket", "client") and "io.readBytes(" in sources:
            deps[name]["handlers"] = True
        pending.extend(spec["dependencies"])
    manifest = {"schemaVersion": 1, "dependencies": deps}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")


def context(case, code, first):
    # Supply the surrounding declarations documented for excerpts. Keep the
    # example text intact.
    if case == "openapi:2":
        return 'import "kscript/client" as client\n' + first + 'let origin = "https://example.test"\n' + code
    if case in ("sql:2", "view:2"):
        return first + code
    if case == "search-server:2":
        return first + 'let q = "dune"\nlet page = "1"\n' + code
    if case == "routes:3":
        return 'import "kscript/routes" as routes\n' + code
    return code + {
        "auth:1": 'assert(not canRead({}, null))',
        "html:1": "assert(render('<Sam> & {name}')->contains('&lt;Sam&gt; &amp; {name}'))",
        "release:1": 'assert(rollout("stage").attempts == 2)',
        "web:2": 'let request: http.Request = {status: http.ok, method: http.Method.POST, path: "/", query: "", '
                 'headers: {"content-type": "application/x-www-form-urlencoded"}, body: "title=&tag=x"}\n'
                 'assert(create({request: request, status: http.ok, name: "create", params: {}, allow: ""}).status '
                 '== http.unprocessableContent)',
    }.get(case, "") + "\n"


def prepare(case):
    # Seed a fresh store through its owner. Keep the worker and scheduler
    # examples at their documented limits, exercising the immediate stop path.
    if case in ("queue:2", "queue:3"):
        return 'import "kscript/queue" as queue\nassert(queue.stop("reports"))\n'
    if case in SAID:
        return f'import "kscript/ai" as ai\nai.fake([{SAID[case]}])\n'
    if case == "routes:8":
        return '''import "kscript/sql" as sql
assert(sql.migrate([sql.migration(1, [
    "CREATE TABLE teams (id INTEGER PRIMARY KEY, name TEXT NOT NULL)",
    "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, team INTEGER NOT NULL)",
    "INSERT INTO teams VALUES (7, 'Red')",
    "INSERT INTO users VALUES (1, 'ann@example.test', 7)"
], ["DROP TABLE users", "DROP TABLE teams"])]).ok)
'''


def submit(address, path, form, headers=b""):
    head = b"POST " + path + b" HTTP/1.1\r\n" + HOST + b"Content-Type: application/x-www-form-urlencoded\r\n" + headers
    fields, _, body = send(address, head + b"Content-Length: %d\r\n\r\n" % len(form) + form).partition(b"\r\n\r\n")
    return int(fields.split()[1]), body


def waits(app, version):
    """Whether a package of the application needs a later KScript than this one."""
    specs = [json.loads(path.read_text(encoding="utf-8")) for path in app.glob("*/kscript.json")]
    return any("kscript" in spec and not satisfies(version, spec["kscript"]) for spec in specs)


def exercise(cli, version, ahead, service, root, case, code, first):
    """Returns False for an example that this KScript is too old for."""
    if case.startswith("test-app:"):
        # The app and its test belong together. tests/test_app.py runs them.
        return False
    app = root / case.replace(":", "-")
    app.mkdir()
    source = context(case, code, first)
    if case == "release:2":
        (app / "environments.kscript").write_text(first, encoding="utf-8")
    dependencies = first if case == "release:2" else ""
    if case == "routes:2":
        policy = ROOT / "examples/route-groups/policies.kscript"
        dependencies = policy.read_text(encoding="utf-8")
        shutil.copyfile(policy, app / policy.name)
    if case == "policy:1":
        (app / "policies.kscript").write_text(source, encoding="utf-8")
        dependencies = source
        source = 'import "./policies.kscript" as policies\necho policies.HasAnswer().name\n'
    project(app, source + dependencies, ahead)
    entry = "main.kscript"
    if case in {"test:1", "chrome:1"}:
        entry = "math.test.kscript" if case == "test:1" else "chrome.test.kscript"
    elif case in ("ai:5", "ai:6", "mail:5", "sql:4", "log:2", "random:2"):
        entry = "asserts.test.kscript"
    elif case in {"auth:1", "html:1", "release:1", "web:2"}:
        # Compile the original excerpt as application code first. Only the
        # generated probe is allowed to include test assertions.
        (app / entry).write_text(code, encoding="utf-8")
        entry = "probe.test.kscript"
    grants = []
    # A file of kscript db is no program: it asks for nothing.
    if case.startswith(("ai:", "crypto:", "event:", "queue:", "schedule:", "session:", "shared:", "sql:", "orm:", "mail:", "database:2", "database:3")) or case in ("component:9", "job:1", "job:2", "migration:7", "routes:8"):
        db = app / "data.sqlite"
        config = {"database": str(db)}
        if case.startswith(("ai:", "session:")) or case == "component:9":
            config = {}
        if case.startswith("crypto:"):
            config = {"crypto": True}
        # A hashed field is made by the provider.
        if case.startswith("orm:") and "(hashed)" in code:
            config["crypto"] = True
        if case.startswith(("event:", "queue:", "job:", "mail:", "schedule:")):
            config = {"jobs": str(db)}
        if case.startswith("mail:"):
            config["mail"] = {"from": {"email": "shop@shop.test"}, "allowFrom": ["billing@shop.test"],
                              "mailers": {"bulk": {"transport": "smtp", "host": "127.0.0.1", "encryption": "none"}}}
        if case.startswith("shared:"):
            config = {"shared": {"path": str(db)}}
        if case == "routes:8":
            config["shared"] = {"path": str(app / "shared.sqlite")}
        (root / "kscript-services.json").write_text(json.dumps(config), encoding="utf-8")
        grants = ["--service", service]
    if case in ("io:1", "storage:1"):
        data = app / "data"
        folder = data / "notes" if case == "storage:1" else data
        folder.mkdir(parents=True)
        (folder / ("first.txt" if case == "storage:1" else "name.txt")).write_text("tea", encoding="utf-8")
        grants = ["--read", data, "--write", data]
    if case in ("io:6", "io:7", "io:8"):
        manifest = json.loads((app / "kscript.json").read_text(encoding="utf-8"))
        (app / "kscript.json").write_text(json.dumps({**manifest, "name": "acme/notes"}), encoding="utf-8")
        grants = ["--app-data"]
    if case in ("pdf:1", "pdf:4"):
        data = app / "data"
        (data / "fonts").mkdir(parents=True)
        for name in ("Regular", "Bold"):
            (data / f"fonts/{name}.ttf").write_bytes(font(name=name))
        grants = ["--read", data, "--edit", data]
    if case == "process:2":
        site = app / "site"
        subprocess.run(["git", "init", "-q", site], check=True)
        who = ["-c", "user.name=Ann", "-c", "user.email=ann@example.com", "-c", "commit.gpgsign=false"]
        for text in ("water", "tea"):
            subprocess.run(["git", "-C", site, *who, "commit", "-q", "--allow-empty", "-m", text], check=True)
        for name in ("git", "sort"):
            grants += ["--exec", f"{name}={Path(shutil.which(name)).resolve()}"]
        grants += ["--read", app]
    if case == "i18n:5":
        folder = app / "translations"
        folder.mkdir()
        (folder / "messages.json").write_text('{"en": {"hi": "Hello"}}', encoding="utf-8")
        grants = ["--read", app]
    # The mail target, with a provider that only logs mail.
    if case in ("report:2", "report:3"):
        mail = {"from": {"email": "shop@shop.test"}, "errors": {"to": ["ops@shop.test"]}}
        (root / "kscript-services.json").write_text(json.dumps({"mail": mail}), encoding="utf-8")
        grants = ["--service", service]
    if case == "report:3":
        (app / "logs").mkdir()
        (app / "logs/app.log").write_text(
            '{"time":"2026-05-01T09:12:03.000Z","level":"error","message":"not saved"}\n', encoding="utf-8")
        grants += ["--read", app / "logs", "--edit", app / "logs"]
    if case == "report:4":
        (app / "logs").mkdir()
        grants = ["--edit", app / "logs"]
    if case in SAVES:
        data = app / "data"
        data.mkdir()
        grants = ["--edit", data]
    if case in ("io:2", "io:3", "io:4", "io:5"):
        data = app / "data"
        (data / "sub").mkdir(parents=True)
        (data / "sub/name.txt").write_text("tea", encoding="utf-8")
        (data / "cat.png").write_bytes(PICTURE)
        (data / "film.mp4").write_bytes(PICTURE * 200000)
        (data / "server.log").write_text("GET /\nGET /tea failed\n" * 60000, encoding="utf-8")
        grants = ["--read", data, "--edit", data]
    if case.startswith("search-server:"):
        (app / ".env").write_text("SEARCH_KEY=a-key-of-the-example\n", encoding="utf-8")
    (app / entry).write_text(source, encoding="utf-8")

    def run(*args, denied=None):
        proc = subprocess.run([cli, *args], cwd=app, input=TYPED.get(case, b""), capture_output=True, timeout=30,
                              env={**os.environ, "KSCRIPT_APP_DATA": str(app / "kept")})
        if denied:
            assert proc.returncode and json.loads(proc.stdout)["diagnostics"][0]["code"] in denied, (case, proc)
        else:
            assert proc.returncode == 0, (case, proc)
        return proc

    if waits(app, version):
        # An example may be written in syntax that this KScript does not have yet.
        run("lock", entry, denied=("KS_PACKAGE_VERSION", "KS_SYNTAX"))
        print(f"Checked that {case} is refused before the KScript release it needs")
        return False
    if entry == "probe.test.kscript":
        run("check", "main.kscript")
    setup = prepare(case)
    if setup:
        (app / "setup.test.kscript").write_text(setup, encoding="utf-8")
        run("lock", "setup.test.kscript")
        run("run", "setup.test.kscript", *grants, "--locked")
    run("lock", entry)
    run("check", entry, "--locked")
    if case in NEEDS_HOST:
        # The catalogue under test names no window program, and nobody gave one.
        run("run", entry, "--locked", denied=("KS_WINDOW" if case.startswith("desktop:") else "KS_GRANT",))
        print(f"Checked {case} and verified grant denial ({NEEDS_HOST[case]})")
    elif case in {"ai:6", "test:1", "chrome:1", "log:2", "random:2"}:
        # ai:6 puts a function in place of the answers, so it needs the service.
        run("test", entry, *(grants if case == "ai:6" else []))
    elif case == "web:2":
        run("test", entry)
    elif case.startswith(("http:", "web:", "website:", "routes:", "session:")) or case in ("auth:3", "auth:4", "component:1", "component:2", "component:3", "component:4", "component:5", "component:6", "component:7", "component:9", "orm:2", "pdf:2", "word:2", "style:2"):
        public = []
        if case == "http:2":
            (app / "public").mkdir()
            (app / "public" / "site.css").write_bytes(b"body {}")
            public = ["--public", "public"]
        if case == "style:2":
            (app / "data").mkdir()
            (app / "data" / "theme.json").write_text('{"color": {"primary": "#3355ff"}}', encoding="utf-8")
            public = ["--read", app / "data"]
        if case in ("http:4", "routes:9", "routes:12"):
            data = app / "data"
            (data / "reports").mkdir(parents=True)
            (data / "film.mp4").write_bytes(PICTURE * 200000)
            (data / "reports/may.pdf").write_bytes(b"%PDF-1.7")
            public = ["--read", data, "--write", data]
        with listening([cli, "serve", entry, "--port", "0", *public, *grants, "--locked"], app) as (_, address):
            if case == "routes:1":
                verify(send(address, b"GET /status HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"ready")
                request = b"POST /echo HTTP/1.1\r\n" + HOST
                verify(send(address, request + b"Content-Length: 3\r\n\r\ntea"), 200, b"tea")
                verify(send(address, request + b"\r\n"), 422)
            elif case == "orm:2":
                # The body asks for a role, which the shape of the visitor does not have.
                body = b'{"name":"ann","bio":"Hi","role":"admin"}'
                for line in (b"POST /members", b"PUT /members/1"):
                    head = line + b" HTTP/1.1\r\n" + HOST + b"Content-Type: application/json\r\n"
                    verify(send(address, head + b"Content-Length: %d\r\n\r\n" % len(body) + body), 200, b"user")
            elif case == "session:1":
                verify(send(address, b"POST /cart/7 HTTP/1.1\r\n" + HOST + b"Content-Length: 0\r\n\r\n"), 303, b"", location=b"/cart")
                verify(send(address, b"GET /cart HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"0 books")
            elif case == "component:9":
                page = send(address, b"GET / HTTP/1.1\r\n" + HOST + b"\r\n")
                assert page.startswith(b"HTTP/1.1 200 ") and b"Kept: none" in page, page
            elif case == "routes:2":
                verify(send(address, b"GET /ping HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"pong")
                verify(send(address, b"POST /ping HTTP/1.1\r\n" + HOST + b"\r\n"), 405, allow=b"GET, HEAD")
            elif case == "routes:3":
                for target, status, body in [(b"/books/7", 200, b"book 7"), (b"/books/x", 404, None),
                                             (b"/tags/rust?page=3", 200, b"rust page 3"),
                                             (b"/tags/rust?page=x", 422, None)]:
                    reply = send(address, b"GET " + target + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                    if status == 422:
                        assert reply.startswith(b"HTTP/1.1 422 ") and json.loads(reply.partition(b"\r\n\r\n")[2])["path"] == "page", reply
                    else:
                        verify(reply, status, body)
            elif case == "auth:3":
                # Nobody is signed in, so the handler never runs.
                verify(send(address, b"GET /me HTTP/1.1\r\n" + HOST + b"\r\n"), 401)
                verify(send(address, b"POST /me HTTP/1.1\r\n" + HOST + b"Content-Length: 0\r\n\r\n"), 401)
            elif case == "auth:4":
                # Nobody is signed in, so no session service is needed.
                verify(send(address, b"GET /sign-in HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"Sign in")
                verify(send(address, b"GET /account HTTP/1.1\r\n" + HOST + b"\r\n"), 401)
                page = b" HTTP/1.1\r\n" + HOST + b"Accept: text/html\r\n\r\n"
                verify(send(address, b"GET /account" + page), 303, b"", location=b"/sign-in?next=%2Faccount")
            elif case == "routes:11":
                page = b" HTTP/1.1\r\n" + HOST + b"Accept: text/html\r\n"
                verify(send(address, b"GET /orders?page=2" + page + b"\r\n"), 303, b"", location=b"/sign-in?next=%2Forders%3Fpage%3D2")
                verify(send(address, b"GET /orders HTTP/1.1\r\n" + HOST + b"\r\n"), 401)
                verify(send(address, b"GET /sign-in?next=%2Forders" + page + b"X-User: ann\r\n\r\n"), 303, b"", location=b"/orders")
                verify(send(address, b"POST /sign-in?next=%2F%2Fevil.example HTTP/1.1\r\n" + HOST + b"Content-Length: 0\r\n\r\n"), 303, b"", location=b"/")
                assert b"\r\nX-Served-By: books\r\n" in send(address, b"GET /missing" + page + b"\r\n")
            elif case == "routes:6":
                empty = {"title": "Tea", "tags": [], "related": [], "pinned": False}
                for form, sent in ((b"&tags=hot&tags=green&remind=5", {"tags": ["hot", "green"], "remind": 5}),
                                   (b"&tags=hot&related=7&pinned=on", {"tags": ["hot"], "related": [7], "pinned": True}), (b"&remind=", {})):
                    status, reply = submit(address, b"/notes", b"title=Tea" + form)
                    assert status == 200 and json.loads(reply) == {**empty, **sent}, reply
                assert submit(address, b"/notes", b"title=" + b"a" * 4096)[0] == 413
            elif case == "routes:7":
                page = send(address, b"GET /books/new HTTP/1.1\r\n" + HOST + b"\r\n")
                assert page.startswith(b"HTTP/1.1 200 ") and b'name="pages" value="100"' in page, page
                status, page = submit(address, b"/books", b"title=%3CTea%3E&pages=x&tags=old&code=4711", b"Accept: text/html\r\n")
                assert status == 422 and b'value="&lt;Tea&gt;"' in page and b'value="old" checked' in page and b"4711" not in page, page
                status, reply = submit(address, b"/books", b"title=&pages=x&code=4711")
                assert status == 422 and [problem["path"] for problem in json.loads(reply)["problems"]] == ["pages", "title"], reply
                status, page = submit(address, b"/books", b"title=Dune&pages=412&code=4711", b"Accept: text/html\r\n")
                assert status == 422 and b"That title is taken" in page and b"4711" not in page, page
                assert submit(address, b"/books", b"title=Tea&pages=3&code=4711") == (200, b"Saved Tea")
            elif case == "routes:8":
                status, reply = submit(address, b"/users", b"email=ann%40example.test&team=99")
                assert status == 422 and [problem["path"] for problem in json.loads(reply)["problems"]] == ["email", "team"], reply
                for _ in range(18):
                    assert submit(address, b"/users", b"email=bob%40example.test&team=99")[0] == 422
                assert submit(address, b"/users", b"email=bob%40example.test&team=7") == (200, b"Saved bob@example.test")
                assert submit(address, b"/users", b"email=eve%40example.test&team=7")[0] == 429
            elif case == "web:3":
                page = send(address, b"GET /books/new HTTP/1.1\r\n" + HOST + b"\r\n")
                assert page.startswith(b"HTTP/1.1 200 ") and b'name="pages" value="100"' in page, page
                status, page = submit(address, b"/books", b"title=%3CTea%3E&pages=x&tags=rare", b"Accept: text/html\r\n")
                assert status == 422 and b'value="&lt;Tea&gt;"' in page and b'value="rare" checked' in page and b'value="old" checked' not in page, page
                status, reply = submit(address, b"/books", b"title=&pages=x")
                assert status == 422 and [problem["path"] for problem in json.loads(reply)["problems"]] == ["pages", "title"], reply
                status, reply = submit(address, b"/books", b"title=Dune&pages=412", b"Accept: text/html\r\n")
                assert status == 422 and b"That title is taken" in reply, reply
                assert submit(address, b"/books", b"title=Tea&pages=3&tags=old&lent=on") == (201, b"Saved Tea with 1 tags")
            elif case == "routes:4":
                for line, user, status, body in [(b"PUT /notes/ann", b"ann", 200, b"edited ann"),
                                                 (b"PUT /notes/ann", b"bob", 403, None),
                                                 (b"DELETE /notes/ann", b"ann", 403, None),
                                                 (b"DELETE /notes/ann", b"admin", 200, b"removed ann")]:
                    reply = send(address, line + b" HTTP/1.1\r\n" + HOST + b"X-User: " + user + b"\r\n\r\n")
                    verify(reply, status, body)
                    assert b"Not authorized" not in reply, reply
            elif case.startswith("component:"):
                path, call, typed, before, after = {
                    "component:1": (b"/", "add", b"", b"Count is 0", b"Count is 1"),
                    "component:2": (b"/basket", 'remove {"id":1}', b"", b"Remove Tea", b"Remove Bread"),
                    "component:3": (b"/search", "", b"&_set.query=du&_set=query", b"Emma", b"Dune"),
                    "component:4": (b"/order", "add", b"&title=Tea+time&seats=2&notes=&size=small&tags=new", b"small", b"Tea time, 2 seats, small"),
                    "component:5": (b"/notes", "save", b"&text=Tea", b"Saved 0 times", b"Saved 1 times"),
                    "component:6": (b"/rows", 'add {"times":1}', b"", b"0 in all", b"1 in all"),
                    "component:7": (b"/cards", "place", b"&_kind=card&_event.item=3&_event.at=0", b"Card 1", b"Card 3"),
                }[case]
                page = send(address, b"GET " + path + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                assert page.startswith(b"HTTP/1.1 200 ") and before in page, page
                # The first row stands in the list, which has the form before.
                inside = 1 if case == "component:6" else 0
                target, seal = (re.findall(pattern, page)[inside] for pattern in (rb'action="([^"]+)"', rb'name="_seal" value="([^"]+)"'))
                form = b"_seal=" + seal + b"&" + urlencode({"_call": call}).encode() + typed
                status, page = submit(address, unescape(target.decode()).encode(), form)
                assert status == 200 and after in page and (case in ("component:1", "component:4", "component:7") or before not in page), page
            elif case == "routes:5":
                verify(send(address, b"GET /latest HTTP/1.1\r\n" + HOST + b"\r\n"), 303, b"",
                       location=b"/books/7?tab=notes")
                verify(send(address, b"GET /books/7 HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"book 7")
            elif case == "http:2":
                # A static file has its own cache rules, so only check what was asked.
                reply = send(address, b"GET /static/site.css HTTP/1.1\r\n" + HOST + b"\r\n")
                assert reply.startswith(b"HTTP/1.1 200 ") and reply.endswith(b"\r\n\r\nbody {}"), reply
            elif case == "http:4":
                film = send(address, b"GET /film HTTP/1.1\r\n" + HOST + b"Range: bytes=-8\r\n\r\n")
                assert film.startswith(b"HTTP/1.1 206 ") and film.endswith(b"\r\n\r\n" + PICTURE[-8:]), film
                assert b'filename="sums.csv"' in send(address, b"GET / HTTP/1.1\r\n" + HOST + b"\r\n")
            elif case == "routes:9":
                def album(name, photo):
                    parts = [(b"title", b"", b"Trip"), (b"photo", b'; filename="%s"' % name, photo)]
                    body = b"".join(b'--x\r\nContent-Disposition: form-data; name="%s"%s\r\n\r\n%s\r\n' % part for part in parts) + b"--x--"
                    head = b"POST /albums HTTP/1.1\r\n" + HOST + b"Content-Type: multipart/form-data; boundary=x\r\nContent-Length: %d\r\n\r\n" % len(body)
                    return send(address, head + body)
                assert album(b"cat.png", PICTURE).startswith(b"HTTP/1.1 201 ")
                assert album(b"cat.png", PICTURE).startswith(b"HTTP/1.1 409 ")
                assert album(b"dog.png", b"%PDF-1.7").startswith(b"HTTP/1.1 422 ")
                photo = send(address, b"GET /photos/cat.png HTTP/1.1\r\n" + HOST + b"\r\n")
                assert photo.endswith(b"\r\n\r\n" + PICTURE) and b"Content-Type: image/png" in photo, photo
            elif case == "routes:10":
                assert submit(address, b"/seats/3", b"") == (200, b"Booked")
                status, reply = submit(address, b"/seats/7", b"")
                assert status == 409 and json.loads(reply)["data"] == {"seat": 7}, reply
                assert b"41" not in submit(address, b"/seats/41", b"")[1]
            elif case == "routes:12":
                for target, name in ((b"/sums.csv", b"sums.csv"), (b"/film", b"film.mp4"), (b"/reports/may", b"Report-may.pdf")):
                    reply = send(address, b"GET " + target + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                    assert reply.startswith(b"HTTP/1.1 200 ") and b'filename="%s"' % name in reply, reply[:900]
                verify(send(address, b"GET /reports/june HTTP/1.1\r\n" + HOST + b"\r\n"), 404)
            elif case == "pdf:2":
                reply = send(address, b"GET /invoices/7 HTTP/1.1\r\n" + HOST + b"\r\n")
                assert b'filename="invoice-7.pdf"' in reply and b"\r\n\r\n%PDF-" in reply, reply[:900]
            elif case == "word:2":
                reply = send(address, b"GET /letters/Ann HTTP/1.1\r\n" + HOST + b"\r\n")
                assert b'filename="letter.docx"' in reply and b"\r\n\r\nPK" in reply, reply[:900]
            elif case == "style:2":
                reply = send(address, b"GET /theme.css HTTP/1.1\r\n" + HOST + b"\r\n")
                fields, _, sheet = reply.partition(b"\r\n\r\n")
                assert fields.startswith(b"HTTP/1.1 200 ") and b"\r\nContent-Type: text/css; charset=utf-8" in fields, fields
                assert b"--color-primary: #3355ff;" in sheet and b".gap-3 " in sheet and b"@media (min-width: 800px)" in sheet, sheet
            elif case == "http:3":
                request = b"POST /message HTTP/1.1\r\n" + HOST + b"Content-Length: 3\r\n\r\ntea"
                verify(send(address, request), 201, b"tea")
                verify(send(address, b"POST /message HTTP/1.1\r\n" + HOST + b"\r\n"), 422, b"A message is required")
            elif case == "website:1":
                page = send(address, b"GET / HTTP/1.1\r\n" + HOST + b"\r\n")
                assert page.startswith(b"HTTP/1.1 200 ") and b"<h1>Hello, world!</h1>" in page, page
                verify(send(address, b"GET /health HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b'{"ok":true}',
                       mime=b"application/json")
            elif case == "web:1":
                for query, status, body in [(b"", 200, b"Note 7, page 1"), (b"?page=2", 200, b"Note 7, page 2"),
                                            (b"?page=0", 422, None)]:
                    request = b"GET /notes/7" + query + b" HTTP/1.1\r\n" + HOST + b"\r\n"
                    verify(send(address, request), status, body)
            else:
                verify(send(address, b"GET /status HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"ready")
    else:
        # The loop of this one would go on for 15 minutes.
        words = ["list"] if case == "schedule:2" else []
        done = run("run", entry, *words, *grants, "--locked")
        if case == "process:2":
            lines = json.loads(done.stdout)["result"]["output"].splitlines()
            assert lines[:2] == ["tea", "water"] and len(lines) > 2, lines
        if case in ("io:1", "storage:1"):
            name, expected = ("reply.txt", "Copied tea") if case == "storage:1" else ("copy.txt", "tea")
            assert (folder / name).read_text(encoding="utf-8") == expected
        if case in ("pdf:1", "pdf:4"):
            assert [path.read_bytes()[:5] for path in data.glob("*.pdf")] == [b"%PDF-"]
        if case == "report:3":
            assert (app / "logs/sent.txt").read_text(encoding="utf-8") == "1"
        if case in SAVES:
            assert {path.name: path.read_bytes()[:2] for path in data.iterdir()} == SAVES[case]
        if case == "io:2":
            assert (data / "count.txt").read_text(encoding="utf-8") == "1"
        if case == "io:4":
            assert (data / "copy.png").read_bytes() == PICTURE and (data / "backup.mp4").read_bytes() == PICTURE * 200000
        if case == "io:6":
            kept = app / "kept/acme/notes"
            assert (kept / "config/theme.txt").read_text(encoding="utf-8") == "light"
            assert (kept / "logs/notes.log").read_text(encoding="utf-8") == "started with light\n"
        if case == "io:5":
            assert not any(data.rglob("*.txt"))
    return True


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        os.environ.update(KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci")
        service = shutil.copy2(args.provider, root)
        (root / "kscript-services.json").touch(mode=0o600)
        cases = list(inventory())
        # The app and its test belong together.
        left = [case for case, _, _ in cases if case.startswith("test-app:")]
        print(f"Left {', '.join(left)} to tests/test_app.py")
        cases = [found for found in cases if found[0] not in left]
        cli = args.kscript.resolve(strict=True)
        version = json.loads(subprocess.check_output([cli, "context", "--json"]))["result"]["version"]
        ahead = newer.understands(cli)
        checked = sum(exercise(cli, version, ahead, service, root, case, code, first) for case, code, first in cases)
        print(f"Checked {checked} of {len(cases)} KScript examples, ran {checked - len(NEEDS_HOST)} to completion, "
              f"verified {len(NEEDS_HOST)} grant denials")
