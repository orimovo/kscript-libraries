"""Run with python3 -B tests/report.py /path/to/kscript /path/to/kscript-services

kscript/report against a loopback server of this test, which keeps what it gets.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
SLUGS = ("report", "calendar", "client", "http", "random", "service")
MAIN = r"""import "kscript/report" as report

error Payment { code: string, card: hidden string }

let sentry = report.sentry("DSN", environment: "production", release: "1.4.2")
let hook = report.webhook("HOOK", headers: [["Authorization", "Bearer k"]])
try {
    throw Payment "No money \u{e9}" { code: "declined", card: "4111-1111" }
} catch err {
    let failure = report.failure(err, where: "checkout", fields: {order: 7})
    let sent = sentry->send(failure)
    echo "{sent.ok} {sent.status} {sent.sent}"
    echo hook->send(failure).ok
}
let many = [report.entry("one", level: "warn"), report.entry("two", level: "info")]
echo sentry->sendAll(many).sent
echo hook->sendAll(many).sent
let down = report.webhook("BASE/down")->sendAll(many)
echo "{down.ok} {down.code} {down.status} {down.sent}"
echo report.webhook("http://127.0.0.1:9/")->send(report.entry("x")).code
let elsewhere = report.webhook("https://elsewhere.invalid/")->send(report.entry("x"))
echo "{elsewhere.code} {elsewhere.sent}"
echo report.webhook("https://elsewhere.invalid/")->start(report.entry("x"))
echo hook->start(report.entry("later"))
let waited = hook->send(report.entry("last"))
echo waited.ok
"""


class Server(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.path, {name.lower(): value for name, value in self.headers.items()}, body))
        # The script waits for this answer, so it lives until what it sent
        # without waiting has arrived.
        if b'"later"' in body:
            self.server.later.set()
        if b'"last"' in body:
            self.server.later.wait(3)
        self.send_response(500 if self.path == "/down" else 200)
        self.send_header("Content-Length", "0")
        self.end_headers()


def project(root):
    app = root / "app"
    app.mkdir()
    dependencies = {}
    for slug in SLUGS:
        shutil.copytree(LIBRARIES / f"kscript-{slug}", app / f"kscript-{slug}")
        dependencies[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    for slug in ("client", "report"):
        dependencies[f"kscript/{slug}"]["service"] = True
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}))
    return app


def call(app, *command):
    return subprocess.run([str(part) for part in command], cwd=app, capture_output=True, text=True, encoding="utf-8", timeout=300)


def envelope(body):
    head, item, payload, end = body.split(b"\n")
    head, item, event = json.loads(head), json.loads(item), json.loads(payload)
    assert end == b"" and item == {"type": "event", "content_type": "application/json", "length": len(payload)}, body
    assert head == {"event_id": event["event_id"]} and len(event["event_id"]) == 32, body
    return event


def checked(got):
    paths = [path for path, _, _ in got]
    events = [(headers, envelope(body)) for path, headers, body in got if path == "/base/api/42/envelope/"]
    assert len(events) == 3, paths
    headers, event = events[0]
    assert headers["content-type"] == "application/x-sentry-envelope", headers
    assert headers["x-sentry-auth"] == "Sentry sentry_version=7, sentry_client=kscript-report/0.1, sentry_key=abc123", headers
    assert event["exception"] == {"values": [{"type": "Payment", "value": "No money é"}]}, event
    assert (event["level"], event["transaction"], event["tags"], event["extra"]) == ("error", "checkout", {"code": "declined"}, {"order": 7}), event
    assert (event["environment"], event["release"]) == ("production", "1.4.2"), event
    assert [(event["message"]["formatted"], event["level"]) for _, event in events[1:]] == [("one", "warning"), ("two", "info")]
    hooks = [(headers, json.loads(body)["entries"]) for path, headers, body in got if path == "/in"]
    # One request for each call, and `later` may come before or after `last`.
    sent = sorted([entry["message"] for entry in entries] for _, entries in hooks)
    assert sent == [["No money é"], ["last"], ["later"], ["one", "two"]], hooks
    assert all(headers["authorization"] == "Bearer k" and headers["content-type"] == "application/json" for headers, _ in hooks), hooks
    # Neither the hidden field of the error nor the secret of an old DSN goes out.
    for path, headers, body in got:
        assert b"4111" not in body and "old" not in str(headers), (path, body)


def main():
    kscript, built = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"127.0.0.1:{server.server_address[1]}"
    expected = ["true 200 1", "true", "2", "2", "false http 500 0", "network", "denied 0", "false", "true", "true"]
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        (root / "private").mkdir()
        service = Path(shutil.copy2(built, root / "private"))
        service.chmod(0o700)
        config = root / "private/kscript-services.json"
        config.write_text(json.dumps({"origins": [f"http://{base}", "http://127.0.0.1:9"]}))
        config.chmod(0o600)
        app = project(root)
        main = MAIN.replace("DSN", f"http://abc123:old@{base}/base/42").replace("HOOK", f"http://{base}/in").replace("BASE", f"http://{base}")
        (app / "main.kscript").write_text(main, encoding="utf-8")
        shutil.copy(app / "kscript-report/src/report.test.kscript", app / "unit.test.kscript")
        locked = call(app, kscript, "lock", "--tests")
        assert locked.returncode == 0, locked.stdout
        tested = call(app, kscript, "test", "unit.test.kscript")
        assert tested.returncode == 0, tested.stdout
        locked = call(app, kscript, "lock", "main.kscript")
        assert locked.returncode == 0, locked.stdout
        program = app / ("program.exe" if os.name == "nt" else "program")
        done = call(app, kscript, "build", "main.kscript", "--out", program, "--locked")
        assert done.returncode == 0, done.stdout
        # `run` takes `--locked` after the flags.
        for command in ([kscript, "run", "main.kscript", "--service", service, "--locked"], [program, "--service", service]):
            server.got, server.later = [], threading.Event()
            done = call(app, *command)
            assert done.returncode == 0, (done.stdout, done.stderr)
            lines = done.stdout.splitlines()
            if lines[0].startswith("{"):
                lines = json.loads(lines[0])["result"]["output"].splitlines()
            assert lines == expected, (lines, done.stderr)
            checked(server.got)
    server.shutdown()
    print("report: VM and standalone passed")


if __name__ == "__main__":
    main()
