"""Run with python3 -B tests/client_web.py /path/to/kscript /path/to/kscript-services

Forms and large bodies to another server, tries, cookies and redirects, against
loopback servers of this test.
"""

from email.parser import BytesParser
from email.policy import default
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
FILM = os.urandom(1 << 20) * 3 + b"end"
MAIN = r"""import "kscript/client" as client
import "kscript/http" as http
import "kscript/io" as io

let one = ONE
let film = fn(from: int) => io.readBytes("film.bin", from: from, length: 1048576)

let form = client.postForm(one + "/form", [
    client.field("title", "Lunch & \"more\""),
    client.file("note", "a \"b\".txt", "Tea"->toBytes(), type: "text/plain"),
    client.fileFrom("film", "film.bin", film),
], headers: [["X-Tag", "t"]])
echo "{form.status}/{form.body}"
echo client.upload(http.Method.PUT, one + "/raw", film).body
echo client.postForm(one + "/form", [client.file("x", "x", "y"->toBytes(), type: "a\r\nb")]).code
echo client.upload(http.Method.PUT, "http://127.0.0.1:1/", film).code
echo client.upload(http.Method.PUT, one + "/raw", fn(from: int) => from == 0 ? "ab"->toBytes() : ""->toBytes()).body

let busy = client.retry(fn() => client.get(one + "/busy"), tries: 4, wait: 50ms)
echo "{busy.status}/{busy.body}"
let still = client.retry(fn() => client.get(one + "/down"), tries: 2, wait: 10ms)
echo "{still.status}/{still->reason()}"
let gone = client.retry(fn() => client.get(one + "/missing"), tries: 3, wait: 10ms)
echo "{gone.status}/{gone->reason()}/{client.get(one + "/teapot").status}"

let signIn = client.post(one + "/login", "user=ada")
for cookie in signIn->cookies() { echo "{cookie.name}={cookie.value};{cookie.path};{cookie.httpOnly}" }
var jar = client.jar()
jar = jar->keep(one + "/login", signIn)
echo client.get(one + "/me", headers: jar->headersFor(one + "/me")).body
echo client.get(one + "/admin/me", headers: jar->headersFor(one + "/admin/me")).body
echo "{jar->headersFor(TWO + "/me").length}"
jar = jar->keep(one + "/logout", client.get(one + "/logout"))
echo "{jar->headersFor(one + "/me").length}"

fn told(end: client.Followed) {
    echo "{end.reply.status}/{end.redirects}/{end.url->replace(ONE, "one")->replace(TWO, "two")}/{end.reply.body}"
}
told(client.follow(one + "/a/start", headers: [["Authorization", "Bearer k"], ["Accept", "text/plain"]]))
told(client.follow(one + "/away", headers: [["Authorization", "Bearer k"], ["X-Key", "k"], ["Accept", "text/plain"]]))
told(client.follow(one + "/signin"))
told(client.follow(one + "/loop", max: 2))
let out = client.follow(one + "/out")
echo "{out.reply.status}/{out.reply.code}/{out.redirects}"
"""


class Origin(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, body=b"", headers=()):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path
        cookie = self.headers.get("Cookie", "-")
        seen = f"{self.headers.get('Authorization', '-')}|{self.headers.get('X-Key', '-')}|{self.headers.get('Accept', '-')}|{cookie}"
        redirects = {
            "/a/start": "next", "/a/next": "../b?x=1#part", "/away": self.server.other + "/landed",
            "/signin": "/landed", "/loop": "/loop", "/out": "http://127.0.0.1:1/",
        }
        if path == "/busy":
            self.server.busy.append(time.monotonic())
            if len(self.server.busy) < 3:
                self.answer(503 if len(self.server.busy) == 1 else 429, headers=[("Retry-After", str(len(self.server.busy) - 1))])
            else:
                self.answer(200, str(len(self.server.busy)).encode())
        elif path == "/down":
            self.server.down += 1
            self.answer(502)
        elif path == "/teapot":
            self.answer(418)
        elif path == "/logout":
            self.answer(200, headers=[("Set-Cookie", "session=; Max-Age=0"), ("Set-Cookie", "admin=; Path=/admin; Expires=Thu, 01 Jan 1970 00:00:00 GMT")])
        elif path in ("/me", "/admin/me"):
            self.answer(200, cookie.encode())
        elif path in redirects:
            headers = [("Location", redirects[path])]
            if path == "/signin":
                headers.append(("Set-Cookie", "step=2"))
            self.answer(302, headers=headers)
        elif path in ("/b?x=1", "/landed"):
            self.answer(200, seen.encode())
        else:
            self.server.missing += 1
            self.answer(404)

    def read(self):
        return self.rfile.read(int(self.headers["Content-Length"]))

    def do_PUT(self):
        body = self.read()
        self.answer(200, f"{len(body)}/{hashlib.sha256(body).hexdigest()}".encode())

    def do_POST(self):
        body = self.read()
        if self.path == "/login":
            return self.answer(200, headers=[
                ("Set-Cookie", "session=abc=1; Path=/; HttpOnly; Domain=example.org"),
                ("Set-Cookie", "admin=yes; Path=/admin"),
                ("Set-Cookie", "safe=s; Secure"),
                ("Set-Cookie", "nonsense"),
            ])
        head = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
        parts = BytesParser(policy=default).parsebytes(head + body).iter_parts()
        found = []
        for part in parts:
            name = part.get_param("name", header="content-disposition")
            data = part.get_payload(decode=True)
            shown = data.decode() if len(data) < 100 else hashlib.sha256(data).hexdigest()
            found.append(f"{name}:{part.get_filename()}:{part['content-type']}:{shown}")
        raw = [line for line in body.split(b"\r\n") if line.startswith(b"Content-Disposition")]
        assert b'filename="a %22b%22.txt"' in raw[1], raw
        self.answer(200, ";".join(found + [self.headers.get("X-Tag", "-")]).encode())


def project(root):
    app = root / "app"
    app.mkdir()
    deps = {}
    for slug in ("client", "http", "io", "service"):
        shutil.copytree(LIBRARIES / f"kscript-{slug}", app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    deps["kscript/client"].update({"service": True, "handlers": True})
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}))
    return app


def main():
    kscript, built = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), Origin) for _ in range(2)]
    one, two = (f"http://127.0.0.1:{server.server_address[1]}" for server in servers)
    for server in servers:
        server.daemon_threads, server.other = True, two
        threading.Thread(target=server.serve_forever, daemon=True).start()
    raw = f"{len(FILM)}/{hashlib.sha256(FILM).hexdigest()}"
    expected = [
        f'200/title:None:None:Lunch & "more";note:a %22b%22.txt:text/plain:Tea;film:film.bin:application/octet-stream:{hashlib.sha256(FILM).hexdigest()};t',
        raw, "input", "denied", f"2/{hashlib.sha256(b'ab').hexdigest()}",
        "200/3", "502/Bad Gateway", "404/Not Found/418",
        "session=abc=1;/;true", "admin=yes;/admin;false", "safe=s;/;false",
        "session=abc=1", "session=abc=1; admin=yes", "0", "0",
        "200/2/one/b?x=1/Bearer k|-|text/plain|-",
        "200/1/two/landed/-|-|text/plain|-",
        "200/1/one/landed/-|-|*/*|step=2",
        "302/2/one/loop/", "null/denied/1",
    ]
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        (root / "private").mkdir()
        (root / "read").mkdir()
        (root / "read/film.bin").write_bytes(FILM)
        service = Path(shutil.copy2(built, root / "private"))
        service.chmod(0o700)
        config = root / "private/kscript-services.json"
        config.write_text(json.dumps({"origins": [one, two]}))
        config.chmod(0o600)
        app = project(root)
        (app / "main.kscript").write_text(MAIN.replace("ONE", f'"{one}"').replace("TWO", f'"{two}"'), encoding="utf-8")
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
        assert done.returncode == 0, done
        program = app / ("program.exe" if os.name == "nt" else "program")
        subprocess.run([kscript, "build", "main.kscript", "--out", str(program), "--locked"], cwd=app, check=True, capture_output=True)
        for number, command in enumerate(([kscript, "run", "main.kscript"], [str(program)])):
            for server in servers:
                server.busy, server.down, server.missing = [], 0, 0
            last = [] if number else ["--locked"]
            done = subprocess.run([*command, "--service", str(service), "--read", str(root / "read"), *last], cwd=app, capture_output=True, text=True, timeout=120)
            assert done.returncode == 0, (done.stdout, done.stderr)
            lines = done.stdout.splitlines()
            if lines[0].startswith("{"):
                lines = json.loads(lines[0])["result"]["output"].splitlines()
            assert lines == expected, [pair for pair in zip(lines, expected) if pair[0] != pair[1]] or lines
            busy = servers[0].busy
            # The first wait is the given one, the second what Retry-After says.
            assert len(busy) == 3 and busy[1] - busy[0] >= 0.05 and busy[2] - busy[1] >= 1.0, busy
            assert servers[0].down == 2 and servers[0].missing == 1
    for server in servers:
        server.shutdown()
    print("client web: VM and standalone passed")


if __name__ == "__main__":
    main()
