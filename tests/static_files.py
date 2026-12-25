"""Run with python3 -B tests/static_files.py /path/to/kscript. Uses loopback only.

The same files are served by a script that calls http.serveFile first, and by a
routes.files route in the kind of project that `kscript make app` writes.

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
TYPES = {
    "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "svg": "image/svg+xml; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "woff2": "font/woff2",
    "png": "image/png",
    "webp": "image/webp",
    "webmanifest": "application/manifest+json; charset=utf-8",
}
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
    """Serve, then check that the server logged as many failed requests as expected."""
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
    lines = [f"{method} {target} HTTP/1.1", "Host: localhost"]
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


def check(address, public, extra, routed=False):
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
    assert fetch(address, "/static/site.css", "POST")[0] == 405

    big = (public / "brand" / "big.png").read_bytes()
    status, fields, body = fetch(address, "/static/brand/big.png")
    assert (status, body == big, fields["content-type"]) == (200, True, TYPES["png"])
    assert fetch(address, "/static/empty.txt")[0::2] == (200, b"")

    refused = [
        "", "brand", "missing.css", "SITE.css", "Site.css", ".env", ".git/config.txt",
        "../secret.txt", "%2e%2e/secret.txt", "..%2fsecret.txt", "brand/../site.css",
        "brand//big.png", "site.css/", "x:site.css", "con.css",
        "nul.css", "notes.md", "link.css", "linked/big.png", "hard.txt",
    ]
    for name in refused:
        status, fields, body = fetch(address, "/static/" + name)
        # Routes refuse a path with an empty, dot or needlessly escaped part first.
        expected = (400, 404) if routed else (404,)
        assert status in expected and b"secret" not in body, (name, status)
    # A file may really have the name that Windows gives as a short one. Only its own content is right.
    status, fields, body = fetch(address, "/static/progra~1.css")
    assert status in (400, 404) or (status, body) == (200, SHORT), (status, body)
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


def project(root, name):
    """A project laid out like `kscript make app`, with its routes in other files."""
    app = root / name
    deps = {}
    for slug in "component html http json middleware policy query router routes view web".split():
        shutil.copytree(SOURCE.parent / f"kscript-{slug}", app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}", **({"listen": True} if slug == "routes" else {})}
    for path, source in PROJECT.items():
        (app / path).parent.mkdir(exist_ok=True)
        (app / path).write_text(source, encoding="utf-8")
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "main": "main.kscript", "dependencies": deps}))
    return app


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
        for name in (".env", ".git/config.txt", "notes.md", "con.css", "nul.css", "SITE2.css"):
            (public / name).write_text("secret")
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
    print("static files: VM and standalone passed")


if __name__ == "__main__":
    main()
