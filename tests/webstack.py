"""Run with python3 -B tests/webstack.py /path/to/kscript /path/to/kscript-services."""

import argparse
from contextlib import contextmanager
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlencode

from web import listening, send, verify


ROOT = Path(__file__).resolve().parents[1]
HTML = b"text/html; charset=utf-8"
FORM = "application/x-www-form-urlencoded"
SUFFIX = ".exe" if os.name == "nt" else ""


def run(command, cwd, error=None):
    result = subprocess.run(command, cwd=cwd, capture_output=True, timeout=120)
    if error:
        assert result.returncode and error.encode() in result.stdout + result.stderr, result
    else:
        assert result.returncode == 0, result


def programs(kscript, root, name, dependencies, port=None):
    app = root / name
    app.mkdir()
    manifest = {"schemaVersion": 1, "dependencies": {}}
    for package in dependencies.split():
        folder = "kscript-" + package
        shutil.copytree(ROOT / "libraries" / folder, app / folder)
        manifest["dependencies"]["kscript/" + package] = {"path": folder}
    text = (ROOT / "tests" / f"webstack-{name}.test.kscript").read_text(encoding="utf-8")
    (app / "main.test.kscript").write_text(text.replace("TEST_PORT", str(port)), encoding="utf-8")

    def save():
        (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")

    save()
    run([kscript, "lock", "main.test.kscript"], app, "KS_GRANT")
    delegated = "kscript/client" if name == "client" else "kscript/sql"
    manifest["dependencies"][delegated]["service"] = True
    save()
    if name == "site":
        (app / "bad.kscript").write_text('import "kscript/web" as web\n'
                                          'echo web.route("TRACE", "/", "root")', encoding="utf-8")
        run([kscript, "lock", "bad.kscript"], app, "KS_ENUM")
    run([kscript, "lock", "main.test.kscript"], app)
    check = [kscript, "check", "main.test.kscript", "--locked"]
    run(check, app)
    part = app / ("kscript-web" if name == "site" else "kscript-client") / "src/types.kscript"
    original = part.read_bytes()
    part.write_bytes(original + b"\n")
    run(check, app, "KS_LOCK_DRIFT")
    part.write_bytes(original)
    exe = root / ("app-" + name + SUFFIX)
    run([kscript, "build", "main.test.kscript", "--out", exe, "--locked"], app)
    for command, cwd, flags in [([kscript, "run", "main.test.kscript"], app, ["--locked"]), ([exe], root, [])]:
        denied = subprocess.run([*command, *flags], cwd=cwd, capture_output=True, timeout=120)
        # A built site started with no right may say how to start it.
        assert denied.returncode and any(words in denied.stdout + denied.stderr
                                         for words in (b"KS_GRANT", b"Start it with --serve")), denied
        yield command, cwd, flags


def page(title, token, error=""):
    safe = escape(title).replace("&#x27;", "&#39;")
    note = f' aria-invalid="true"><span role="alert">{error}</span>' if error else ">"
    return (f'<h1>{safe}</h1><form method="post"><input type="hidden" name="_token" value="{token}">'
            f'<label>Title <input type="text" name="title" value="{safe}"{note}</label><button>Save</button></form>').encode()


def site(kscript, provider, root):
    cases = 0
    service = root / ("kscript-services" + SUFFIX)
    shutil.copy2(provider, service)
    for command, cwd, flags in programs(kscript, root, "site", "io http router query html view web middleware policy sql service"):
        data = root / ("session-vm" if flags else "session-native")
        data.mkdir()
        config = root / "kscript-services.json"
        config.touch(mode=0o600)
        config.write_text(json.dumps({"database": str(root / f"{data.name}.sqlite")}), encoding="utf-8")
        token = secrets.token_hex(32)
        (data / "csrf").write_text(token, encoding="ascii")
        grants = ["--service", service, "--read", data, "--write", data,
                  "--serve", "--workers", "2", "--listen", "127.0.0.1:0"]
        with listening([*command, *grants, *flags], cwd) as (server, address):
            def check(target, status, *expected, body=None, mime=FORM, headers="", **kwargs):
                nonlocal cases
                cases += 1
                if body is not None:
                    headers += f"Content-Type: {mime}\r\nContent-Length: {len(body.encode())}\r\n"
                request = f"{target} HTTP/1.1\r\nHost: localhost\r\n{headers}\r\n{body or ''}"
                verify(send(address, request.encode()), status, *expected, **kwargs)

            check("GET /notes/7", 200, page("New note", token), HTML)
            check("HEAD /notes/7", 200, page("New note", token), HTML, head_only=True)
            check("PUT /notes/7", 405, allow=b"GET, POST, HEAD")
            check("GET /notes//7", 400)
            check("GET /notes/01", 404)
            check("GET /notes/9999999999999999999", 404)
            check("GET /missing", 404)
            check("GET /private", 403)
            check("GET /fail", 500)
            query = "topic=ice-tea&owner=Jo@Example.Org&offset=-9223372036854775808&limit=10"
            check("GET /search?" + query, 200, b"ice-tea example.org -9223372036854775808 10 true")
            check("GET /search?" + query + "&draft=false", 200, b"ice-tea example.org -9223372036854775808 10 false")
            for key, bad in [("ice-tea", "A"), ("ice-tea", "a--b"), ("Jo@", "jo..x@"),
                             ("Example.Org", "local"), ("Example.Org", "xn--demo.org"),
                             ("-9223372036854775808", "9223372036854775808"),
                             ("-9223372036854775808", "-9223372036854775809"),
                             ("limit=10", "limit=0"), ("limit=10", "limit=2.5")]:
                check("GET /search?" + query.replace(key, bad), 422)
            check("GET /search?" + query + "&draft=maybe", 422)
            check("GET /search?" + query + "&limit=2", 400)

            action = "POST /notes/7"
            fields = f"_token={token}&"
            good = fields + "title=example"
            check(action, 415, body=good, mime="text/plain")
            check(action, 415, body=good, mime=FORM + ";charset=latin1")
            check(action, 400, body=fields + "title=%ff")
            check(action, 400, body=fields + "title=%00abc")
            check(action, 400, body=good + "&%74itle=extra")
            check(action, 400, body=good + "&_token=extra")
            check(action, 413, body=fields + "title=" + "a" * 8192)
            check(action, 403, body="title=hello")
            check(action, 403, body=good.replace(token, "0" * 64))
            check(action, 403, body=good, headers="Sec-Fetch-Site: cross-site\r\n")
            check(action + "?_token=" + token, 403, body="title=hello")
            for submitted, reason in [("title=", "required"), ("title=+", "required"),
                                      ("title=x", "length"), ("title=" + "a" * 65, "length"),
                                      ("title=good&admin=1", "unexpected")]:
                check(action, 422, page("", token, reason), HTML, body=fields + submitted)
            assert not (data / "title").exists()
            title = """Joë 雪 "><script>bad()</script> & ' {title}"""
            check(action, 200, page(title, token), HTML, body=fields + urlencode({"title": title}),
                  mime=FORM + "; charset=UTF-8", headers="Sec-Fetch-Site: same-origin\r\n")
            check("GET /saved", 200, title.encode())
            check("GET /health", 200, b'{"ok":true}', b"application/json")
            assert server.poll() is None
    print(f"{cases} website requests passed across locked VM and standalone", flush=True)


class Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 3

    def log_message(self, *_):
        pass

    def handle(self):
        # The HTTPS origin is the same port. A TLS client must reject our
        # untrusted certificate (or plain HTTP when OpenSSL isn't installed).
        if self.request.recv(1, socket.MSG_PEEK) == b"\x16":
            self.server.handshakes += 1
            if self.server.tls is None:
                self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
                return
            try:
                with self.server.tls.wrap_socket(self.request, server_side=True):
                    self.server.trusted = True
            except ssl.SSLError:
                pass
            return
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # The client deliberately closes timed-out and oversized responses.

    def reply(self, code, body, *headers):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_POST(self):
        self.server.seen.append(self.path)
        if self.path != "/echo?a=1" or self.headers.get("X-Request") != "test":
            return self.reply(400, b"bad echo request")
        self.reply(201, self.rfile.read(int(self.headers["Content-Length"])))

    def do_GET(self):
        self.server.seen.append(self.path)
        if self.path == "/hello":
            self.reply(200, "Hello, 雪".encode(), ("X-Trace", "first"), ("X-Trace", "second"))
        elif self.path == "/redirect":
            self.reply(302, b"", ("Location", "/never"))
        elif self.path == "/max":
            self.reply(200, b"x" * 524288)
        elif self.path == "/chunked":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"2\r\nab\r\n2\r\ncd\r\n0\r\n\r\n")
        elif self.path == "/large-field":
            self.reply(200, b"", ("X-Large", "v" * 8192))
        elif self.path == "/bad-text":
            self.reply(200, b"\xff")
        elif self.path == "/compressed":
            self.reply(200, b"", ("Content-Encoding", "gzip"))
        elif self.path == "/truncated":
            self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nabc")
            self.close_connection = True
        elif self.path == "/delay":
            time.sleep(0.3)
            self.reply(200, b"too late")
        elif self.path == "/trickle":
            self.send_response(200)
            self.send_header("Content-Length", "20")
            self.end_headers()
            for _ in range(20):
                self.wfile.write(b"x")
                time.sleep(0.02)
        else:
            self.reply(404, b"missing")

    do_HEAD = do_GET


@contextmanager
def upstream(root):
    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as server:
        server.seen = []
        server.tls = None
        server.trusted = False
        server.handshakes = 0
        if shutil.which("openssl"):
            key, cert = root / "key.pem", root / "cert.pem"
            run(["openssl", "req", "-newkey", "rsa:2048", "-x509", "-nodes", "-days", "1",
                 "-keyout", key, "-out", cert, "-subj", "/CN=localhost", "-addext",
                 "subjectAltName=IP:127.0.0.1"], root)
            server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.tls.load_cert_chain(cert, key)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def client(kscript, provider, root):
    with upstream(root) as server:
        port = server.server_port
        service = root / ("kscript-services" + SUFFIX)
        shutil.copy2(provider, service)
        config = root / "kscript-services.json"
        origins = [f"{scheme}://127.0.0.1:{port}" for scheme in ("http", "https")]
        config.write_text(json.dumps({"origins": origins}), encoding="utf-8")
        config.chmod(0o600)
        for command, cwd, flags in programs(kscript, root, "client", "client http service", port):
            run([*command, "--service", service, *flags], cwd)
        assert "/never" not in server.seen and not server.trusted and server.handshakes == 2
        challenge = "untrusted certificate" if server.tls else "plaintext on HTTPS port"
        print(f"{len(server.seen)} HTTP requests and 2 TLS refusals ({challenge}) passed across both backends")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")
        cli = args.kscript.resolve(strict=True)
        provider = args.provider.resolve(strict=True)
        site(cli, provider, root)
        client(cli, provider, root)
