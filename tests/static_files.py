"""Run with python3 -B tests/static_files.py /path/to/kscript. Uses loopback only.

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


SOURCE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-http"
MAIN = """import "kscript/http" as http

let request = http.receive()
if not http.serveFile(request) {
    if not http.respond(request, request.status == http.ok ? http.accepted : request.status, "app") => throw HttpWrite "Could not send response"
}
"""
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


@contextmanager
def listening(command, cwd):
    with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as server:
        try:
            line = server.stderr.readline().strip()
            match = re.fullmatch(rb"LISTENING 127\.0\.0\.1:(\d+)", line)
            assert match, (line, server.communicate(timeout=8))
            yield ("127.0.0.1", int(match[1]))
        finally:
            server.kill()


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


def check(address, public, extra):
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
        "nul.css", "progra~1.css", "notes.md", "link.css", "linked/big.png", "hard.txt",
    ]
    for name in refused:
        status, fields, body = fetch(address, "/static/" + name)
        assert status == 404 and b"secret" not in body, (name, status)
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
        for name in (".env", ".git/config.txt", "notes.md", "con.css", "nul.css", "progra~1.css", "SITE2.css"):
            (public / name).write_text("secret")
        if os.name == "posix":
            (public / "link.css").symlink_to(root / "secret.txt")
            (public / "linked").symlink_to(public / "brand")
            os.link(root / "secret.txt", public / "hard.txt")

        def run(*command):
            done = subprocess.run(command, cwd=app, capture_output=True, text=True)
            assert done.returncode == 0, (command, done.stdout, done.stderr)

        run(kscript, "lock", "main.kscript")
        serve = [kscript, "serve", "main.kscript", "--port", "0", "--public", str(public), "--locked"]
        with listening(serve, app) as address:
            check(address, public, args.public)
        with listening([*serve[:-1], "--workers", "3", "--locked"], app) as address:
            for _ in range(6):
                assert fetch(address, "/static/site.css")[0] == 200
        with listening([kscript, "serve", "main.kscript", "--port", "0", "--locked"], app) as address:
            try:
                status = fetch(address, "/static/site.css")[0]
            except (ConnectionError, IndexError):
                status = None
            assert status is None, "no --public grant must not serve a file"

        native = root / ("web.exe" if os.name == "nt" else "web")
        run(kscript, "build", "main.kscript", "--out", str(native), "--locked")
        with listening([str(native), "--serve", "--listen", "127.0.0.1:0", "--public", str(public)], app) as address:
            check(address, public, args.public)
    print("static files: VM and standalone passed")


if __name__ == "__main__":
    main()
