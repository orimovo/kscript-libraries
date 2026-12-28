"""Run with python3 -B tests/static_files.py /path/to/kscript. Uses loopback only.

The same files are served by a script that calls http.serveFile first, by a
routes.files route in the kind of project that `kscript make app` writes, and by
the same project without such a route.

Pass --public DIR to also check that every servable file in that folder comes
back byte for byte.
"""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time


SOURCE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-http"
MAIN = """import "kscript/http" as http

let request = http.receive()
if not http.serveFile(request) {
    if not http.respond(request, request.status == http.ok ? http.accepted : request.status, "app") => throw HttpWrite "Could not send response"
}
"""
# What `kscript make app` writes: a bootstrap entry with its routes in other files.
PROJECT = {
    "main.kscript": """import "./guards.kscript" { staff }

bootstrap {
    routes("routes/web.kscript")
    routes("routes/team.kscript", prefix: "/team", use: staff)
}
""",
    "guards.kscript": """import "kscript/http" as http
export fn staff(request: http.Request): bool => request->header("X-Staff") == "1"
""",
    "routes/web.kscript": """import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

fn home(): string => "home"
fn app(): web.Response => routes.text("app", http.accepted)

routes {
    get("/", home)
    get("/static/:rest*", routes.files)
    get("/site.css", app)
}
""",
    "routes/team.kscript": """import "kscript/routes" as routes

routes { get("/files/:rest*", routes.files) }
""",
}
# The same without a route for the files.
PLAIN = """import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

fn home(): string => "home"
fn app(): web.Response => routes.text("app", http.accepted)
fn named(request: http.Request, answer: web.Response): web.Response => answer->withHeader("X-Served-By", "app")

routes(after: named) {
    get("/", home)
    get("/site.css", app)
}
"""
# A program with a files route of its own. `known` guards it, so a file of the
# folder must not be had at its own address too.
HEAD = """import "kscript/http" as http
import "kscript/routes" as routes

fn home(): string => "home"
fn known(request: http.Request): bool => request->header("X-User") == "ann"
"""
BEHIND = 'routes {\n    get("/", home)\n    group("/private", use: known) { get("/:rest*", routes.files) }\n}\n'
OWN = {
    "group": {"main.kscript": HEAD + BEHIND},
    # The only files route is in a file that `bootstrap` mounts.
    "mounted": {
        "main.kscript": """import "kscript/http" as http

fn known(request: http.Request): bool => request->header("X-User") == "ann"

bootstrap {
    routes("routes/web.kscript")
    routes("routes/files.kscript", prefix: "/private", use: known)
}
""",
        "routes/web.kscript": """import "kscript/routes" as routes

fn home(): string => "home"

routes { get("/", home) }
""",
        "routes/files.kscript": """import "kscript/routes" as assets

assets { get("/:rest*", assets.files) }
""",
    },
    # Another file of the project adds the route, under another name for routes.
    "library": {
        "shelf.kscript": """import "kscript/http" as http
import "kscript/routes" as assets

export fn shelf(request: http.Request, rest: string): assets.Files => assets.files(request, rest)
""",
        "main.kscript": HEAD + 'import "./shelf.kscript" { shelf }\n\n' + BEHIND.replace("routes.files", "shelf"),
    },
    "listed": {
        "main.kscript": HEAD.replace("as routes", "as routes { files }") + BEHIND.replace("routes.files", "files"),
    },
    # A handler names the folder itself and never calls routes.files.
    "written": {
        "main.kscript": HEAD + 'fn shelf(): routes.Files => {prefix: "/private/"}\n\n' + BEHIND.replace("routes.files", "shelf"),
    },
    # Two routers: the one that answers /plan.png has no files route.
    "routers": {
        "main.kscript": HEAD + """
let request = http.receive()
if request.path->startsWith("/private") {
    routes(request: request) { group("/private", use: known) { get("/:rest*", routes.files) } }
} else {
    routes(request: request) { get("/", home) }
}
""",
    },
    # The program sends the files itself, behind its own check.
    "by hand": {
        "main.kscript": HEAD + """
let request = http.receive()
if not (known(request) and http.serveFile(request, "/private/")) {
    routes(request: request) { get("/", home) }
}
""",
    },
}
# These name no files route, so the folder is still served by itself. A handler
# or an `after:` that names the folder in its answer sends nothing.
BY_HAND = {
    "answer": BEHIND.replace("routes.files", "shelf") + """
fn shelf(): web.Response => {status: 200, body: "", contentType: "text/plain", allow: "", asset: "/private/"}
""",
    "after": BEHIND.replace("routes.files)", "shelf)->after(add)") + """
fn shelf(): string => ""
fn add(request: http.Request, answer: web.Response): web.Response => answer->set("asset", "/private/")
""",
}
# A file that the program can read itself is only sent by its own route.
READS = BEHIND.replace("routes.files", "shelf") + """
fn shelf(rest: string): web.Response => routes.file(http.file(rest))
"""
# Every address that automatic serving would answer, and some odd ones.
UNGUARDED = [
    "/plan.png", "/static/plan.png", "/static/brand/plan.png", "/brand/plan.png", "/plan.png?v=1", "/static/plan.png?a=b",
    "/%70lan.png", "/plan%2Epng", "/static/%70lan.png", "/static/plan%2Epng", "/static%2Fplan.png", "/%73tatic/plan.png",
    "/static/brand%2Fplan.png", "//plan.png", "/static//plan.png", "/static/./plan.png", "/static/../plan.png",
    "/static/brand/../plan.png", "/plan.png/", "/static/plan.png/", "/Plan.png", "/STATIC/plan.png", "/static/plan.png%20",
    "/static/plan.png%00", "/private/../plan.png",
]
TYPES = {
    "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "svg": "image/svg+xml; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "woff2": "font/woff2",
    "png": "image/png",
    "webp": "image/webp",
    "webmanifest": "application/manifest+json; charset=utf-8",
    "pdf": "application/pdf",
    "json": "application/json",
    "map": "application/json",
    "xml": "application/xml",
    "html": "text/html; charset=utf-8",
    "zip": "application/zip",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "mp3": "audio/mpeg",
    "csv": "text/csv; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "ttf": "font/ttf",
    "otf": "font/otf",
}
SAVED = ("zip", "csv", "md")
# More than the host reads into a hash.
LARGE = 17 * 1024 * 1024 + 3
SHORT = b"a name with a tilde"


def failed_requests(log):
    """How many lines are about a failed request, as text or as JSON. A program may answer 503 on purpose."""
    found = 0
    for line in log:
        if line.startswith(b"Request failed"):
            found += b" status=503 " not in line
        elif line.startswith(b"{"):
            try:
                entry = json.loads(line)
            except ValueError:  # Cut off when the server was stopped.
                continue
            found += (entry.get("logger"), entry.get("level")) == ("http", "error") and entry.get("status") != 503
    return found


@contextmanager
def listening(command, cwd, failures=0):
    """Serve, then check that the server logged as many failed requests as expected, not counting 503."""
    with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as server:
        try:
            line = server.stderr.readline().strip()
            match = re.fullmatch(rb"LISTENING 127\.0\.0\.1:(\d+)", line)
            assert match, (line, server.communicate(timeout=8))
            log = []
            reader = threading.Thread(target=lambda: log.extend(server.stderr))
            reader.start()
            yield ("127.0.0.1", int(match[1]))
            # A line follows the reply that it is about.
            until = time.monotonic() + 5
            while failed_requests(log) < failures and time.monotonic() < until:
                time.sleep(0.02)
        finally:
            server.kill()
        reader.join()
        assert failed_requests(log) == failures, log


def fetch(address, target, method="GET", headers=None):
    # This raw client reads through EOF, so request a single response.
    lines = [f"{method} {target} HTTP/1.1", "Host: localhost", "Connection: close"]
    lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
    with socket.create_connection(address, timeout=60) as stream:
        stream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        reply = b""
        while chunk := stream.recv(65536):
            reply += chunk
    head, _, body = reply.partition(b"\r\n\r\n")
    first, *fields = head.decode().split("\r\n")
    fields = {k.lower(): v for k, v in (f.split(": ", 1) for f in fields)}
    return int(first.split()[1]), fields, body


def check(address, public, extra, routed=False, post=405):
    css = (public / "site.css").read_bytes()
    digest = hashlib.sha256(css).hexdigest()
    status, fields, body = fetch(address, "/static/site.css")
    assert (status, body) == (200, css), status
    assert fields["content-type"] == TYPES["css"]
    assert fields["content-length"] == str(len(css))
    assert fields["cache-control"] == "no-cache"
    assert fields["x-content-type-options"] == "nosniff"
    assert fields["content-security-policy"] == "default-src 'none'"
    assert "set-cookie" not in fields
    tag = fields["etag"]
    assert digest[:16] in tag

    for version in (digest[:10], digest):
        fields = fetch(address, f"/static/site.css?a=1&v={version}")[1]
        assert "immutable" in fields["cache-control"], version
    for version in (digest[:9], "0" * 10, digest + "0", digest[:10].upper()):
        fields = fetch(address, f"/static/site.css?v={version}")[1]
        assert fields["cache-control"] == "no-cache", version

    for value in (tag, f'"other", W/{tag}'):
        status, fields, body = fetch(address, "/static/site.css", headers={"If-None-Match": value})
        assert (status, body) == (304, b""), value
    assert fetch(address, "/static/site.css", headers={"If-None-Match": '"other"'})[0] == 200

    status, fields, body = fetch(address, "/static/site.webmanifest")
    assert (status, fields["content-type"]) == (200, TYPES["webmanifest"])
    assert body == (public / "site.webmanifest").read_bytes()
    assert fields["x-content-type-options"] == "nosniff"

    status, fields, body = fetch(address, "/static/site.css", "HEAD")
    assert (status, body, fields["content-length"]) == (200, b"", str(len(css)))
    assert fetch(address, "/static/site.css", "POST")[0] == post

    big = (public / "brand" / "big.png").read_bytes()
    status, fields, body = fetch(address, "/static/brand/big.png")
    assert (status, body == big, fields["content-type"]) == (200, True, TYPES["png"])
    assert fetch(address, "/static/empty.txt")[0::2] == (200, b"")

    refused = [
        "", "brand", "missing.css", "SITE.css", "Site.css", ".env", ".git/config.txt",
        "../secret.txt", "%2e%2e/secret.txt", "..%2fsecret.txt", "brand/../site.css",
        "brand//big.png", "site.css/", "x:site.css", "con.css",
        "nul.css", "link.css", "linked/big.png", "hard.txt", "may%20report.pdf", "%6day.pdf", "may.kscript", "may.ks.css", "may.ks.html",
        "kscript.json", "brand/kscript.json", "kscript-services.json", "/site.css", "%3Fsite.css", "//site.css",
        "may.exe", "no-ending", "big%2eMP4", "brand%2Fbig.png", "a%0Ab.txt", "%C3%A9T%C3%A9.txt", "%FF.txt",
    ]
    for name in refused:
        status, fields, body = fetch(address, "/static/" + name)
        # Routes refuse a path with an empty, dot or needlessly escaped part first.
        expected = (400, 404) if routed else (404,)
        assert status in expected and b"secret" not in body, (name, status)
    for end, kind in TYPES.items():
        name, body = f"types/kind.{end}", f"a {end}".encode()
        status, fields, found = fetch(address, "/static/" + name)
        assert (status, fields["content-type"], found) == (200, kind, body), (name, fields)
        assert ("content-disposition" in fields) == (end in SAVED), (name, fields)
    # Names people give their files, each written as a browser writes it.
    for name in ("May%20report%20(2).pdf", "%C3%A9t%C3%A9.txt", "progra~1.css"):
        assert fetch(address, "/static/" + name)[0] == 200, name

    # A player asks for parts, of a file of any size.
    for name, size in (("types/kind.mp4", 5), ("Long%20film.mp4", LARGE)):
        status, fields, body = fetch(address, "/static/" + name, headers={"Range": f"bytes={size - 3}-"})
        assert (status, fields["content-range"], len(body)) == (206, f"bytes {size - 3}-{size - 1}/{size}", 3), (name, fields)
        tag = fields["etag"]
        assert fetch(address, "/static/" + name, headers={"Range": "bytes=0-1", "If-Range": '"old"'})[0] == 200
        assert fetch(address, "/static/" + name, headers={"Range": f"bytes={size}-"})[0] == 416
        assert fetch(address, "/static/" + name, headers={"If-None-Match": tag})[0::2] == (304, b"")
        status, fields, body = fetch(address, "/static/" + name, "HEAD")
        assert (status, body, fields["content-length"], fields["accept-ranges"]) == (200, b"", str(size), "bytes"), fields
    status, fields, body = fetch(address, "/static/Long%20film.mp4")
    assert (status, len(body), fields["cache-control"]) == (200, LARGE, "no-cache"), fields
    assert hashlib.sha256(body).digest() == hashlib.sha256((public / "Long film.mp4").read_bytes()).digest()

    # A file may really have the name that Windows gives as a short one. Only its own content is right.
    assert fetch(address, "/static/progra~1.css")[2] == SHORT
    # The parser refuses this target before any file rule.
    assert fetch(address, "/static/brand\\big.png")[0] == 400
    # A request outside the prefix reaches the application.
    assert fetch(address, "/site.css")[0::2] == (202, b"app")

    # A replaced file is hashed again and never served under the old version.
    changed = css + b"/* changed */"
    (public / "next.css").write_bytes(changed)
    os.replace(public / "next.css", public / "site.css")
    status, fields, body = fetch(address, f"/static/site.css?v={digest}")
    assert (status, body, fields["cache-control"]) == (200, changed, "no-cache")
    (public / "site.css").write_bytes(css)

    if extra:
        served = 0
        for path in sorted(extra.rglob("*")):
            suffix = path.suffix[1:]
            if not path.is_file() or suffix not in TYPES:
                continue
            name = path.relative_to(extra).as_posix()
            target = public / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            status, fields, body = fetch(address, "/static/" + name)
            assert (status, fields["content-type"]) == (200, TYPES[suffix]), name
            assert hashlib.sha256(body).digest() == hashlib.sha256(path.read_bytes()).digest(), name
            served += 1
        print(f"{served} files from {extra} served byte for byte")


def project(root, name, files=PROJECT):
    """A project laid out like `kscript make app`, with its routes in other files."""
    app = root / name
    deps = {}
    for slug in "component html http json middleware policy query router routes view web".split():
        shutil.copytree(SOURCE.parent / f"kscript-{slug}", app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}", **({"listen": True} if slug in ("http", "routes") else {})}
    for path, source in files.items():
        (app / path).parent.mkdir(exist_ok=True)
        (app / path).write_text(source, encoding="utf-8")
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "main": "main.kscript", "dependencies": deps}))
    return app


def check_folder(address, public):
    """Without a route for them the files are there too, and every route wins."""
    check(address, public, None, routed=True, post=404)
    assert fetch(address, "/")[0::2] == (200, b"home")
    for path in ("/robots.txt", "/brand/big.png", "/static/robots.txt"):
        name = path.removeprefix("/static")[1:]
        assert fetch(address, path)[0::2] == (200, (public / name).read_bytes()), path
        assert fetch(address, path, "HEAD")[0::2] == (200, b""), path
        assert fetch(address, path, "POST")[0] in (404, 405), path
    # A path without a dot in its last part never becomes a file.
    for path in ("/brand", "/no-ending", "/static", "/.env", "/static/.env", "/missing.css"):
        assert fetch(address, path)[0] in (400, 404), path
    assert fetch(address, "/robots.txt", headers={"X-Added": "1"})[1]["x-served-by"] == "app"
    # The policy of the site is for its pages, and one that says nothing keeps the strict one.
    for name, policy in (("page.html", "script-src 'self'"), ("types/kind.svg", "script-src 'self'"), ("robots.txt", None)):
        found = fetch(address, "/" + name)[1]["content-security-policy"]
        assert (policy or "default-src 'none'") in found and (policy is not None or found == "default-src 'none'"), (name, found)


def check_routes(address, public, extra):
    check(address, public, extra, routed=True)
    assert fetch(address, "/")[0::2] == (200, b"home")
    # No file name at all, and an encoded name, are missing files.
    assert fetch(address, "/static")[0] == 404
    assert fetch(address, "/static/a%20b.css")[0] == 404
    # The same route below a prefix, behind the guard of its file.
    assert fetch(address, "/team/files/site.css")[0] == 403
    status, fields, body = fetch(address, "/team/files/brand/big.png", headers={"X-Staff": "1"})
    assert (status, fields["content-type"], body) == (200, TYPES["png"], (public / "brand/big.png").read_bytes())


def check_guarded(address, name):
    """Only the guarded address has the file."""
    for path in UNGUARDED:
        for method, headers in (("GET", {}), ("HEAD", {}), ("GET", {"Range": "bytes=0-3"}), ("GET", {"X-User": "ann"})):
            status, fields, body = fetch(address, path, method, headers)
            assert status in (400, 404) and b"secret" not in body and "content-range" not in fields, (name, path, method, headers, status)
    for method, headers in (("GET", {}), ("HEAD", {}), ("GET", {"Range": "bytes=0-3"})):
        status, _, body = fetch(address, "/private/plan.png", method, headers)
        # The program that sends by hand has no route for a refused visitor.
        assert status == (404 if name == "by hand" else 403) and b"secret" not in body, (name, method, headers, status)
    assert fetch(address, "/private/plan.png", headers={"X-User": "ann"})[0::2] == (200, b"secret plan"), name
    assert fetch(address, "/private/plan.png", headers={"X-User": "ann", "Range": "bytes=0-3"})[0::2] == (206, b"secr"), name
    assert fetch(address, "/")[0::2] == (200, b"home"), name


def check_own(kscript, root, run):
    """A files route of the program's own turns the automatic serving off."""
    public = root / "shelf"
    (public / "brand").mkdir(parents=True)
    for path in ("plan.png", "brand/plan.png"):
        (public / path).write_bytes(b"secret plan")
    for name, files in OWN.items():
        slug = name.replace(" ", "-")
        app = project(root, f"own-{slug}", files)
        run(kscript, "lock", "main.kscript", cwd=app)
        with listening([kscript, "serve", "main.kscript", "--port", "0", "--public", str(public), "--locked"], app) as address:
            check_guarded(address, name)
        # A build takes a while, and the others compile the same way.
        if name not in ("group", "mounted"):
            continue
        native = root / (f"own-{slug}.exe" if os.name == "nt" else f"own-{slug}-site")
        run(kscript, "build", "main.kscript", "--out", str(native), "--locked", cwd=app)
        with listening([str(native), "--serve", "--listen", "127.0.0.1:0", "--public", str(public)], app) as address:
            check_guarded(address, name)


def check_less(kscript, root, run):
    """No way around the rule: an answer by hand, or a folder that is also below --read."""
    public = root / "both"
    (public / "own").mkdir(parents=True)
    for path in ("site.css", "own/plan.png"):
        (public / path).write_bytes(b"secret plan")
    head = HEAD + 'import "kscript/web" as web\n\n'
    for name, source in BY_HAND.items():
        app = project(root, f"hand-{name}", {"main.kscript": head + source})
        run(kscript, "lock", "main.kscript", cwd=app)
        with listening([kscript, "serve", "main.kscript", "--port", "0", "--public", str(public), "--locked"], app, failures=1) as address:
            assert fetch(address, "/site.css")[0] == 200, name
            assert fetch(address, "/private/site.css")[0] == 403, name
            assert fetch(address, "/private/site.css", headers={"X-User": "ann"})[0::2] == (500, b""), name

    app = project(root, "reads", {"main.kscript": head + READS})
    run(kscript, "lock", "main.kscript", cwd=app)
    native = root / ("reads.exe" if os.name == "nt" else "reads-site")
    run(kscript, "build", "main.kscript", "--out", str(native), "--locked", cwd=app)
    for command, last in (([kscript, "serve", "main.kscript", "--port", "0"], ["--locked"]), ([str(native), "--serve", "--listen", "127.0.0.1:0"], [])):
        # The --read folder, whether /site.css has an address of its own, and what only the guard sends.
        for read, open_, name in ((public / "own", 200, "plan.png"), (public, 404, "own/plan.png"), (root, 404, "both/own/plan.png")):
            with listening([*command, "--public", str(public), "--read", str(read), *last], app) as address:
                for path in ("/own/plan.png", "/static/own/plan.png"):
                    assert fetch(address, path)[0] == 404, (command, read, path)
                for path in ("/site.css", "/static/site.css"):
                    assert fetch(address, path)[0] == open_, (command, read, path)
                assert fetch(address, f"/private/{name}")[0] == 403, (command, read)
                assert fetch(address, f"/private/{name}", headers={"X-User": "ann"})[0::2] == (200, b"secret plan"), (command, read)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript")
    parser.add_argument("--public", type=Path)
    args = parser.parse_args()
    kscript = str(Path(args.kscript).resolve())
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        app, public = root / "app", root / "public"
        (app).mkdir()
        (public / "brand").mkdir(parents=True)
        (public / ".git").mkdir()
        shutil.copytree(SOURCE, app / "kscript-http")
        (app / "main.kscript").write_text(MAIN)
        (app / "kscript.json").write_text(json.dumps({
            "schemaVersion": 1,
            "dependencies": {"kscript/http": {"path": "kscript-http", "listen": True}},
        }))
        (root / "secret.txt").write_text("secret")
        (public / "site.css").write_bytes(b"body { color: red }\n" * 10)
        (public / "site.webmanifest").write_bytes(b'{"name": "x"}')
        (public / "brand" / "big.png").write_bytes(os.urandom(3 * 1024 * 1024 + 7))
        for name in ("empty.txt",):
            (public / name).write_bytes(b"")
        for name in (".env", ".git/config.txt", "con.css", "nul.css", "may.kscript", "may.ks.css", "may.ks.html", "may.exe", "no-ending",
                     "kscript.json", "brand/kscript.json", "kscript-services.json", "SITE2.css"):
            (public / name).write_text("secret")
        (public / "types").mkdir()
        for end in TYPES:
            (public / "types" / f"kind.{end}").write_text(f"a {end}")
        for name in ("May report (2).pdf", "\u00e9t\u00e9.txt", "robots.txt", "page.html"):
            (public / name).write_text("a name")
        (public / "Long film.mp4").write_bytes(os.urandom(LARGE))
        (public / "progra~1.css").write_bytes(SHORT)
        if os.name == "posix":
            (public / "link.css").symlink_to(root / "secret.txt")
            (public / "linked").symlink_to(public / "brand")
            os.link(root / "secret.txt", public / "hard.txt")

        def run(*command, cwd=app):
            done = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
            assert done.returncode == 0, (command, done.stdout, done.stderr)

        run(kscript, "lock", "main.kscript")
        serve = [kscript, "serve", "main.kscript", "--port", "0", "--public", str(public), "--locked"]
        with listening(serve, app) as address:
            check(address, public, args.public)
        with listening([*serve[:-1], "--workers", "3", "--locked"], app) as address:
            for _ in range(6):
                assert fetch(address, "/static/site.css")[0] == 200
        with listening([kscript, "serve", "main.kscript", "--port", "0", "--locked"], app, failures=1) as address:
            # The handler fails, so the host answers with an empty 500.
            status, _, body = fetch(address, "/static/site.css")
            assert (status, body) == (500, b""), "no --public grant must not serve a file"

        native = root / ("web.exe" if os.name == "nt" else "web")
        run(kscript, "build", "main.kscript", "--out", str(native), "--locked")
        with listening([str(native), "--serve", "--listen", "127.0.0.1:0", "--public", str(public)], app) as address:
            check(address, public, args.public)

        made = project(root, "made")
        run(kscript, "lock", "main.kscript", cwd=made)
        with listening([kscript, "serve", "--port", "0", "--public", str(public), "--locked"], made) as address:
            check_routes(address, public, args.public)
        native = root / ("made.exe" if os.name == "nt" else "made-site")
        run(kscript, "build", "main.kscript", "--out", str(native), "--locked", cwd=made)
        with listening([str(native), "--serve", "--listen", "127.0.0.1:0", "--public", str(public)], made) as address:
            check_routes(address, public, args.public)

        check_own(kscript, root, run)
        check_less(kscript, root, run)

        plain = project(root, "plain")
        (plain / "main.kscript").write_text(PLAIN, encoding="utf-8")
        manifest = json.loads((plain / "kscript.json").read_text())
        policy = "default-src 'none'; script-src 'self'; style-src 'self'"
        manifest["http"] = {"contentSecurityPolicy": [policy], "headers": {"Content-Security-Policy": policy}}
        (plain / "kscript.json").write_text(json.dumps(manifest))
        run(kscript, "lock", "main.kscript", cwd=plain)
        with listening([kscript, "serve", "--port", "0", "--public", str(public), "--locked"], plain) as address:
            check_folder(address, public)
        native = root / ("plain.exe" if os.name == "nt" else "plain-site")
        run(kscript, "build", "main.kscript", "--out", str(native), "--locked", cwd=plain)
        for flags in (["--public", str(public)], []):
            with listening([str(native), "--serve", "--listen", "127.0.0.1:0", *flags], plain) as address:
                if flags:
                    check_folder(address, public)
                else:
                    # Nothing is served without the grant, and nothing fails.
                    assert fetch(address, "/robots.txt")[0] == 404 and fetch(address, "/")[0] == 200
    print("static files: VM and standalone passed")


if __name__ == "__main__":
    main()
