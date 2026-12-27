"""Run with python3 -B tests/client_web.py /path/to/kscript /path/to/kscript-services

Forms and large bodies to another server, tries, cookies and redirects, against
loopback servers of this test.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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
# What one answer sets, for the rules of RFC 6265 about how long and where.
PAST = "Thu, 01 Jan 1980 00:00:00 GMT"
SET = [
    "far=1; Path=/; Expires=Fri, 31 Dec 9999 23:59:59 GMT",
    f"old=2; Path=/; Expires={PAST}",
    "rfc850=3; Path=/; Expires=Sunday, 06-Nov-94 08:49:37 GMT",
    "asctime=4; Path=/; Expires=Sun Nov  6 08:49:37 1994",
    "word=5; Path=/; Max-Age=soon",
    "plus=6; Path=/; Max-Age=+0",
    "unread=7; Path=/; Expires=someday",
    f"age=8; Path=/; Max-Age=60; Expires={PAST}",
    "short=9; Path=/; Max-Age=2",
    "huge=10; Path=/; Max-Age=99999999999999999999",
    "big=11; Path=/; Max-Age=9223372036854775807",
    "minus=12; Path=/; Max-Age=-99999999999999999999",
    "zero=13; Path=/; Max-Age=0000000000",
    "here=14",
    "relative=15; Path=nope",
]
# A huge Retry-After is a wait of a minute, not the end of the program.
WAIT = r"""import "kscript/client" as client
echo client.retry(fn() => client.get("URL"), tries: 2, wait: 10ms).status
"""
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

fn sent(held: client.Jar, url: string): string {
    let headers = held->headersFor(url)
    return headers.length == 0 ? "-" : headers[0][1]
}
var again = client.jar()->keep(one + "/login", signIn)
for path in ["/admin/../public", "/admin/%2e%2e/public", "/admin/.%2E/public", "/public#/../admin",
        "/public/../admin", "/public/%2E./admin/x", "/admin/x/%2e"] {
    echo sent(again, one + path)
}

let page = client.get(one + "/account/cookies")
for cookie in page->cookies()->filter(fn(cookie: client.Cookie) => cookie.path != "/") {
    echo "{cookie.name};{cookie.path}"
}
let held = client.jar()->keep(one + "/account/cookies", page)
echo sent(held, one + "/")
echo sent(held, one + "/account/x")
echo sent(client.follow(one + "/account/cookies").jar, one + "/")
client.get(one + "/wait")
echo sent(held, one + "/")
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
        if path in ("/later", "/overflow"):
            self.server.asked.append(path)
            value = "9223372036854775807" if path == "/later" else "99999999999999999999999"
            self.answer(503, headers=[("Retry-After", value)])
        elif path == "/account/cookies":
            self.answer(200, headers=[("Set-Cookie", value) for value in SET])
        elif path == "/wait":
            time.sleep(2.5)
            self.answer(200)
        elif path == "/busy":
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


def waits(kscript, app, service, server, one):
    server.asked = []
    running = []
    for name in ("later", "overflow"):
        (app / f"{name}.kscript").write_text(WAIT.replace("URL", f"{one}/{name}"), encoding="utf-8")
        running.append(subprocess.Popen([kscript, "run", f"{name}.kscript", "--service", str(service)], cwd=app, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
    time.sleep(6)
    ended = [process.poll() for process in running]
    for process in running:
        process.kill()
    shown = [process.communicate()[0] for process in running]
    # The provider ends once its present step of at most 4 s is over.
    time.sleep(5)
    assert ended == [None, None], (ended, shown)
    assert sorted(server.asked) == ["/later", "/overflow"], server.asked


def switches(kscript, app, service, config):
    """`anyPublicOrigin` and `proxy` as an operator writes them. No request
    leaves this machine: the refused names are local, and the proxy is a port
    of this test that opens no tunnel."""
    asked = []

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_CONNECT(self):
            asked.append(self.path)
            self.send_response(502)
            self.end_headers()

    proxy = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    addresses = ["https://localhost:1/", "https://169.254.169.254/", "http://example.invalid/", "https://api.example.invalid/x"]
    script = 'import "kscript/client" as client\n' + "".join(f'echo client.get("{address}").code\n' for address in addresses)
    (app / "switches.kscript").write_text(script, encoding="utf-8")
    for settings, expected, through in (
        # Nothing names an origin, so there is no HTTP client at all.
        ({}, ["denied"] * 4, []),
        ({"anyPublicOrigin": True}, ["denied", "denied", "denied", "network"], []),
        ({"origins": ["https://api.example.invalid"], "proxy": f"http://127.0.0.1:{proxy.server_address[1]}"}, ["denied", "denied", "denied", "network"], ["api.example.invalid:443"]),
    ):
        asked.clear()
        config.write_text(json.dumps(settings))
        done = subprocess.run([kscript, "run", "switches.kscript", "--service", str(service)], cwd=app, capture_output=True, text=True, timeout=60)
        lines = done.stdout.splitlines()
        if lines and lines[0].startswith("{"):
            lines = json.loads(lines[0])["result"]["output"].splitlines()
        assert lines == expected, (settings, done.stdout, done.stderr)
        assert asked == through, (settings, asked)
    proxy.shutdown()


@contextmanager
def setting(kscript, built, root, name):
    """Two servers, and a provider, a configuration and a project of their own."""
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), Origin) for _ in range(2)]
    one, two = (f"http://127.0.0.1:{server.server_address[1]}" for server in servers)
    for server in servers:
        server.daemon_threads, server.other = True, two
        threading.Thread(target=server.serve_forever, daemon=True).start()
    folder = root / name
    (folder / "private").mkdir(parents=True)
    service = Path(shutil.copy2(built, folder / "private"))
    service.chmod(0o700)
    config = folder / "private/kscript-services.json"
    config.write_text(json.dumps({"origins": [one, two]}))
    config.chmod(0o600)
    app = project(folder)
    (app / "main.kscript").write_text(MAIN.replace("ONE", f'"{one}"').replace("TWO", f'"{two}"'), encoding="utf-8")
    try:
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
        assert done.returncode == 0, done
        yield servers, one, two, app, service, config
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


def main():
    kscript, built = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        (root / "read").mkdir()
        (root / "read/film.bin").write_bytes(FILM)

        def program(native):
            with setting(kscript, built, root, f"program-{native}") as (servers, one, two, app, service, _):
                run(kscript, root, native, servers, one, two, app, service)

        def waiting():
            with setting(kscript, built, root, "waits") as (servers, one, _, app, service, _config):
                waits(kscript, app, service, servers[0], one)

        def switching():
            with setting(kscript, built, root, "switches") as (*_, app, service, config):
                switches(kscript, app, service, config)

        # Each has servers and a configuration of its own, so their waits overlap.
        with ThreadPoolExecutor(4) as pool:
            running = [pool.submit(program, False), pool.submit(program, True),
                       pool.submit(waiting), pool.submit(switching)]
            for each in running:
                each.result()
    print("client web: VM and standalone passed")


def run(kscript, root, native, servers, one, two, app, service):
    raw = f"{len(FILM)}/{hashlib.sha256(FILM).hexdigest()}"
    expected = [
        f'200/title:None:None:Lunch & "more";note:a %22b%22.txt:text/plain:Tea;film:film.bin:application/octet-stream:{hashlib.sha256(FILM).hexdigest()};t',
        raw, "input", "denied", f"2/{hashlib.sha256(b'ab').hexdigest()}",
        "200/3", "502/Bad Gateway", "404/Not Found/418",
        "session=abc=1;/;true", "admin=yes;/admin;false", "safe=s;;false",
        "session=abc=1", "session=abc=1; admin=yes", "0", "0",
        "200/2/one/b?x=1/Bearer k|-|text/plain|-",
        "200/1/two/landed/-|-|text/plain|-",
        "200/1/one/landed/-|-|*/*|step=2",
        "302/2/one/loop/", "null/denied/1",
        "session=abc=1", "session=abc=1", "session=abc=1", "session=abc=1",
        "session=abc=1; admin=yes", "session=abc=1; admin=yes", "session=abc=1; admin=yes",
        "here;", "relative;",
        "far=1; word=5; plus=6; unread=7; age=8; short=9; huge=10; big=11",
        "far=1; word=5; plus=6; unread=7; age=8; short=9; huge=10; big=11; here=14; relative=15",
        "far=1; word=5; plus=6; unread=7; age=8; short=9; huge=10; big=11",
        "far=1; word=5; plus=6; unread=7; age=8; huge=10; big=11",
    ]
    if native:
        program = app / ("program.exe" if os.name == "nt" else "program")
        subprocess.run([kscript, "build", "main.kscript", "--out", str(program), "--locked"], cwd=app, check=True, capture_output=True)
        command, last = [str(program)], []
    else:
        command, last = [kscript, "run", "main.kscript"], ["--locked"]
    for server in servers:
        server.busy, server.down, server.missing = [], 0, 0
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


if __name__ == "__main__":
    main()
