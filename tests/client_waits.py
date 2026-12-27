"""Run with python3 -B tests/client_waits.py /path/to/kscript /path/to/kscript-services

Answers that take longer than a page has. The other server is a loopback one of
this test, and says how often it was asked.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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

from client_files import lock, project, ran
from static_files import fetch, listening

SLOW = 5.4
MAIN = r"""import "kscript/client" as client
import "kscript/http" as http

let origin = ORIGIN
let report = client.get(origin + "/slow/report", timeout: 60s)
echo "{report.ok}/{report.status}/{report.body}"
let both = parallel {
    one: client.get(origin + "/slow/one", timeout: 60s),
    two: client.getBytes(origin + "/slow/two", timeout: 60s, maxBytes: 900000)
}
echo "{both.one.body}/{both.two.body->utf8Text()}"
let sent = client.post(origin + "/slow/order", body: "Å 5512", headers: [["X-Key", "k-1"]], timeout: 1m)
echo "{sent.status}/{sent.body}/{sent->header("x-key")}"
echo client.get(origin + "/slow/late", timeout: 4.2s).code
echo client.get(origin + "/missing", timeout: 60s).code
echo client.get(origin + "/raw", timeout: 60s).code
echo client.get(origin + "/slow/never", timeout: 16m).code
echo client.get("http://127.0.0.1:1/", timeout: 60s).code

let task = client.start(http.Method.POST, origin + "/quick", body: "hi")
var answer = client.result(task)
while answer == null { answer = client.result(task) }
echo "{answer?.status}/{answer?.body}"
echo client.result("0"->repeat(64))?.code
let unsent: string = client.start(http.Method.GET, "http://127.0.0.1:1/") catch client.ClientError => err.code
echo unsent
"""
EXPECTED = [
    "true/200/GET /slow/report", "GET /slow/one/GET /slow/two", "200/Å 5512/k-1",
    "timeout", "http", "encoding", "input", "denied", "200/hi", "gone", "denied",
]
SITE = r"""import "kscript/client" as client
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

fn begin(): string => client.start(http.Method.GET, ORIGIN + "/slow/page", timeout: 5m)
fn read(task: client.Task): web.Response {
    let answer = client.result(task)
    if answer == null => return routes.text("busy", status: 202)
    return routes.text(answer.body)
}
fn wait(): string => client.get(ORIGIN + "/slow/wrong", timeout: 30s).body

routes {
    get("/begin", begin)
    get("/read/:task", read)
    get("/wait", wait)
}
"""


class Origin(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        key = self.headers.get("X-Key", "").replace("\r", "").replace("\n", "")
        self.send_header("X-Key", key)
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            self.close_connection = True

    def do_GET(self):
        self.server.seen.append(self.path)
        if self.path.startswith("/slow/"):
            time.sleep(SLOW)
            self.answer(200, f"GET {self.path}".encode())
        elif self.path == "/raw":
            self.answer(200, b"\xff")
        else:
            self.answer(404, b"none")

    def do_POST(self):
        self.server.seen.append(self.path)
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path.startswith("/slow/"):
            time.sleep(SLOW)
        self.answer(200, body)


@contextmanager
def origin():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
    server.daemon_threads = True
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def built(kscript, app):
    program = app / ("program.exe" if os.name == "nt" else "program")
    subprocess.run([kscript, "build", "main.kscript", "--out", str(program), "--locked"], cwd=app, check=True, capture_output=True)
    return str(program)


def check(kscript, service, source, standalone):
    with origin() as (server, address), tempfile.TemporaryDirectory(prefix="kscript-waits-") as temp:
        root = Path(temp).resolve()
        (root / "bin").mkdir()
        provider = root / "bin/kscript-services"
        shutil.copy2(service, provider)
        config = root / "bin/kscript-services.json"
        config.write_text('{"origins": ["%s"]}' % address)
        config.chmod(0o600)

        app = project(root, source.replace("ORIGIN", f'"{address}"'), ["service"])
        lock(kscript, app)
        grants = ["--service", str(provider)]
        if source == MAIN:
            command = [built(kscript, app), *grants] if standalone else [kscript, "run", "main.kscript", *grants, "--locked"]
            lines = ran(subprocess.run(command, cwd=app, capture_output=True, text=True, timeout=90))
            # With `--locked` the output is a field of the result.
            lines = json.loads(lines[0])["result"]["output"].splitlines() if lines[0].startswith("{") else lines
            assert lines == EXPECTED, lines
            # Each was sent once, and what is not allowed never.
            slow = ["report", "one", "two", "order", "late"]
            assert sorted(server.seen) == sorted(["/quick", "/missing", "/raw", *(f"/slow/{name}" for name in slow)]), server.seen

        else:
            if standalone:
                command = [built(kscript, app), "--listen", "127.0.0.1:0", "--serve", *grants, "--workers", "2"]
            else:
                command = [kscript, "serve", "main.kscript", "--port", "0", *grants, "--workers", "2", "--locked"]
            with listening(command, app, failures=1) as address:
                def page(path):
                    status, _, body = fetch(address, path)
                    return status, body.decode()

                status, task = page("/begin")
                assert status == 200 and len(task) == 64, task
                assert (first := page(f"/read/{task}")) == (202, "busy"), first
                until = time.monotonic() + 20
                while (found := page(f"/read/{task}")) == (202, "busy") and time.monotonic() < until:
                    time.sleep(0.2)
                # Either worker has it, and a page that is loaded again.
                assert found == page(f"/read/{task}") == (200, "GET /slow/page"), found
                assert page("/read/short")[0] == 404
                # A page has no time to wait, so nothing is sent.
                began = time.monotonic()
                assert page("/wait")[0] == 500
                assert time.monotonic() - began < 2
            assert server.seen == ["/slow/page"]


def main():
    kscript, service = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    # Each run has its own provider and loopback origin. Check every request
    # independently while the real delays overlap.
    with ThreadPoolExecutor(4) as pool:
        checks = [pool.submit(check, kscript, service, source, standalone)
                  for source in (MAIN, SITE) for standalone in (False, True)]
        for future in checks:
            future.result()
    print(f"{len(EXPECTED)} answers as a script and as a program, and a page that waits for one")


if __name__ == "__main__":
    main()
