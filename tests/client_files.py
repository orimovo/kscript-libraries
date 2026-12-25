"""Run with python3 -B tests/client_files.py /path/to/kscript /path/to/kscript-services

Bytes from and to another server, and large answers that go into a file. The
other server is a loopback one of this test.
"""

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
PNG = b"\x89PNG\r\n\x1a\n\x00\xff"
BIG = os.urandom(1 << 20) * 20 + b"end"
MAIN = r"""import "kscript/client" as client
import "kscript/http" as http

let origin = ORIGIN
let picture = client.getBytes(origin + "/picture")
echo "{picture.ok}/{picture.status}/{picture.body->toBase64()}/{picture->header("content-type")}"
let text = client.get(origin + "/picture")
echo "{text.ok}/{text.code}/{text.status}"
let missing = client.getBytes(origin + "/missing")
echo "{missing.ok}/{missing.code}/{missing->hasStatus(http.notFound)}/{missing->isClientError()}/{missing.body->utf8Text()}"
let small = client.getBytes(origin + "/picture", maxBytes: 9)
echo "{small.ok}/{small.code}/{small->hasResponse()}/{small.body.length}"
let sent = client.requestBytes(http.Method.POST, origin + "/echo", picture.body, headers: [["Content-Type", "image/png"]])
echo "{sent.body == picture.body}/{sent->header("x-type")}/{sent->header("x-size")}"

// What one value has room for, as text and as bytes.
let full = "é"->repeat(458752)
let back = client.request(http.Method.POST, origin + "/echo", body: full, maxBytes: 917504)
echo "{back.ok}/{back.body == full}"
let whole = client.getBytes(origin + "/size/917504", maxBytes: 917504)
echo "{whole.ok}/{whole.body.length}"
echo client.getBytes(origin + "/size/917505", maxBytes: 917504).code
echo client.getBytes(origin + "/size/524289").code
echo client.getBytes(origin + "/picture", maxBytes: 917505).code
let most = client.requestBytes(http.Method.POST, origin + "/echo", "é"->repeat(524288)->toBytes(), maxBytes: 10)
echo most.code
let nothing = client.getBytes(origin + "/empty")
echo "{nothing.ok}/{nothing.body.length}/{client.head(origin + "/size/600000", maxBytes: 700000).status}"
let both = parallel { one: client.getBytes(origin + "/picture"), two: client.getBytes(origin + "/size/600000", maxBytes: 700000) }
echo "{both.one.body.length}/{both.two.body.length}"

fn told(file: client.Download): string => "{file.ok}/{file.code}/{file.status}/{file.size}"
let film = client.download(origin + "/big", "film.mp4", timeout: 60s)
echo told(film)
echo film.sha256
echo film->header("x-path")
echo told(client.download(origin + "/big", "film.mp4", timeout: 60s))
echo told(client.download(origin + "/missing", "none"))
echo told(client.download(origin + "/moved", "none"))->endsWith("/302/0")
echo told(client.download(origin + "/size/101", "none", maxBytes: 100))
echo told(client.download(origin + "/chunks/101", "none", maxBytes: 100))
echo told(client.download(origin + "/short", "none"))
echo told(client.download(origin + "/stalls", "none", timeout: 700ms))
echo told(client.download("http://127.0.0.1:1/", "none"))
echo told(client.download(origin + "/empty", "empty.bin"))
echo told(client.download(origin + "/chunks/600000", "chunks.bin"))
echo told(client.download(origin + "/picture", "none", timeout: 16m))
// The service still works after all of that.
echo client.getBytes(origin + "/picture").ok
"""
EXPECTED = [
    "true/200/iVBORw0KGgoA/w==/image/png", "false/encoding/null",
    "false/http/true/true/none", "false/limit/false/0", "true/image/png/10",
    "true/true", "true/917504", "limit", "limit", "input", "limit", "true/0/200", "10/600000",
    f"true//200/{len(BIG)}", hashlib.sha256(BIG).hexdigest(), "/big",
    "false/exists/null/0", "false/http/404/0", "true", "false/limit/null/0", "false/limit/null/0",
    "false/network/null/0", "false/timeout/null/0", "false/denied/null/0", "true//200/0", "true//200/600000",
    "false/input/null/0", "true",
]
OVER = r"""import "kscript/client" as client

let origin = ORIGIN
let gone = client.downloadOver(origin + "/short", "page.txt")
echo "{gone.ok}/{gone.code}"
let page = client.downloadOver(origin + "/picture", "page.txt")
echo "{page.ok}/{page.size}"
"""
SITE = r"""import "kscript/client" as client
import "kscript/routes" as routes

fn fetched(): string {
    let file = client.download(ORIGIN + "/stalls", "late", timeout: 60s)
    return file.code
}
fn alive(): string => "yes"

routes {
    get("/fetched", fetched)
    get("/alive", alive)
}
"""


class Origin(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, body, size=None, **headers):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body) if size is None else size))
        self.send_header("X-Path", self.path)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        try:
            self.wfile.write(body)
            self.wfile.flush()
        except OSError:
            self.close_connection = True

    def do_GET(self):
        self.server.seen.append(self.path)
        kind, _, size = self.path[1:].partition("/")
        if kind == "picture":
            self.answer(200, PNG, Content_Type="image/png")
        elif kind == "big":
            self.answer(200, BIG)
        elif kind == "size":
            self.answer(200, b"\xff" * int(size))
        elif kind == "empty":
            self.answer(200, b"")
        elif kind == "moved":
            self.answer(302, b"", Location="/picture")
        elif kind == "short":
            self.answer(200, b"half", size=100)
            self.close_connection = True
        elif kind == "stalls":
            self.answer(200, b"half", size=100)
            self.server.gone.wait(30)
            self.close_connection = True
        elif kind == "chunks":
            self.protocol_version = "HTTP/1.1"
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            left = int(size)
            while left:
                part = min(left, 50_000)
                self.wfile.write(b"%x\r\n" % part + b"\xfe" * part + b"\r\n")
                left -= part
            self.wfile.write(b"0\r\n\r\n")
        else:
            self.answer(404, b"none")

    do_HEAD = do_GET

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.answer(200, body, X_Type=self.headers.get("Content-Type", ""), X_Size=str(len(body)))


def project(root, main, rights, name="app"):
    app = root / name
    app.mkdir()
    packages = ["client", "http", "service"] + ("component html io middleware policy query router routes view web".split() if "routes" in main else [])
    deps = {}
    for slug in packages:
        shutil.copytree(LIBRARIES / f"kscript-{slug}", app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    deps["kscript/client"].update({right: True for right in rights})
    if "kscript/routes" in deps:
        deps["kscript/routes"]["listen"] = True
    (app / "main.kscript").write_text(main, encoding="utf-8")
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}))
    return app


def lock(kscript, app):
    done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
    assert done.returncode == 0, done


def refused(kscript, app):
    done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
    return done.returncode and json.loads(done.stdout)["diagnostics"][0]["code"]


def ran(done):
    assert done.returncode == 0, (done.stdout, done.stderr)
    return done.stdout.splitlines()


def main():
    kscript, built = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
    server.daemon_threads = True
    server.seen, server.gone = [], threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        (root / "private").mkdir()
        service = Path(shutil.copy2(built, root / "private"))
        service.chmod(0o700)
        config = root / "private/kscript-services.json"
        config.write_text(json.dumps({"origins": [origin]}))
        config.chmod(0o600)

        # Fetching alone lets the package keep nothing, and only this program
        # asks for more.
        source = MAIN.replace("ORIGIN", f'"{origin}"')
        assert refused(kscript, project(root, source, ["service"], "alone")) == "KS_GRANT"
        assert not refused(kscript, project(root, source.split("fn told")[0], ["service"], "reads"))
        over = OVER.replace("ORIGIN", f'"{origin}"')
        assert refused(kscript, project(root, over, ["service", "write"], "less")) == "KS_GRANT"

        app = project(root, source, ["service", "write"])
        other = project(root, over, ["service", "edit"], "other")
        for folder in (app, other):
            lock(kscript, folder)
        programs = []
        for folder in (app, other):
            program = folder / ("program.exe" if os.name == "nt" else "program")
            subprocess.run([kscript, "build", "main.kscript", "--out", str(program), "--locked"], cwd=folder, check=True, capture_output=True)
            programs.append(program)
        for number, (command, second) in enumerate((
            ([kscript, "run", "main.kscript"], [kscript, "run", "main.kscript"]),
            ([str(programs[0])], [str(programs[1])]),
        )):
            data = root / f"data{number}"
            data.mkdir()
            granted = ["--service", str(service)]
            last = [] if number else ["--locked"]
            lines = ran(subprocess.run([*command, *granted, "--write", str(data), *last], cwd=app, capture_output=True, text=True, timeout=120))
            lines = json.loads(lines[0])["result"]["output"].splitlines() if lines[0].startswith("{") else lines
            assert lines == EXPECTED, [pair for pair in zip(lines, EXPECTED) if pair[0] != pair[1]] or lines
            # Nothing half done, and no name of the host's own.
            assert {item.name for item in data.iterdir()} == {"film.mp4", "empty.bin", "chunks.bin"}
            assert (data / "film.mp4").read_bytes() == BIG and (data / "chunks.bin").read_bytes() == b"\xfe" * 600_000

            # Without the folder, and for a name outside it, nobody asks the
            # other server.
            (data / "film.mp4").unlink()
            (data / "page.txt").write_text("old")
            server.seen.clear()
            done = subprocess.run([*second, *granted, "--write", str(data), *last], cwd=other, capture_output=True, text=True, timeout=60)
            assert done.returncode and "KS_EDIT" in done.stdout + done.stderr, done
            assert not server.seen and (data / "page.txt").read_text() == "old"
            lines = "\n".join(ran(subprocess.run([*second, *granted, "--edit", str(data), *last], cwd=other, capture_output=True, text=True, timeout=60)))
            assert "false/network" in lines and "true/10" in lines, lines
            assert (data / "page.txt").read_bytes() == PNG

        for name in ("../out.bin", "none/x"):
            outside = project(root, f'import "kscript/client" as client\necho client.download("{origin}/picture", "{name}").ok\n', ["service", "write"], f"outside{len(name)}")
            lock(kscript, outside)
            server.seen.clear()
            done = subprocess.run([kscript, "run", "main.kscript", "--service", str(service), "--write", str(root / "data0"), "--locked"], cwd=outside, capture_output=True, text=True, timeout=60)
            assert done.returncode and not server.seen and not (root / "out.bin").exists(), done

        # In a request the time of the request ends it, and the worker goes on.
        from static_files import fetch, listening
        site = project(root, SITE.replace("ORIGIN", f'"{origin}"'), ["service", "write"], "site")
        lock(kscript, site)
        serve = [kscript, "serve", "main.kscript", "--port", "0", "--workers", "1", "--service", str(service), "--write", str(root / "data0"), "--locked"]
        with listening(serve, site, 1) as address:
            started = time.monotonic()
            assert fetch(address, "/fetched")[0] in (500, 503, 504)
            assert time.monotonic() - started < 9
            assert fetch(address, "/alive")[0::2] == (200, b"yes")
        assert not (root / "data0/late").exists() and not list((root / "data0").glob(".kscript-*"))
    server.gone.set()
    print("client files: VM and standalone passed")


if __name__ == "__main__":
    main()
