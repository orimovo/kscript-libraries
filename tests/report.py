"""Run with python3 -B tests/report.py /path/to/kscript /path/to/kscript-services

kscript/report against a loopback server of this test, which keeps what it gets.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import sqlite3
import tempfile
import threading
import time

from static_files import fetch, listening

LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
SLUGS = ("report", "calendar", "client", "http", "log", "random", "service")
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
echo report.webhook("BASE/slow")->start(report.entry("slow"))
let typed = report.webhook("BASE/typed", headers: [["content-type", "application/vnd.shop+json"]])
echo typed->send(report.entry("typed")).ok
let waited = hook->send(report.entry("last"), timeout: 8s)
echo waited.ok
echo sentry
echo hook
"""

# A page has five seconds, so a longer wait is refused before anything is sent.
SITE = r"""import "kscript/report" as report
import "kscript/routes" as routes

fn late(): string => report.webhook("HOOK")->send(report.entry("page"), timeout: 5s).code

routes {
    get("/late", late)
}
"""
ROUTES = "component html io middleware policy query router routes view web".split()

# Written as JSON, each of these characters takes six: more than one value holds.
HUGE = """import "kscript/report" as report
var entries: list<report.Entry> = []
for index in 0..30 { entries->push(report.entry("\\u{1}"->repeat(8000))) }
echo report.webhook("HOOK")->sendAll(entries).code
"""

# The operator says whether a mail target mails, and whom. A provider that only
# logs mail answers with the letter's subject.
MAILED = """import "kscript/report" as report
let sent = report.to("mail")->send(report.entry("Card 4111 refused", where: "checkout"))
echo "{sent.ok} {sent.code} {sent.sent}"
"""
LOGGED = {"default": "log", "from": {"email": "shop@books.test"}, "errors": {"to": ["ops@books.test"]}}

# A mail server that takes the connection and never speaks: each call keeps its
# own time limit and not the 30 s of the provider. Each runs with a fresh state,
# so that its mail is one the provider tries to send at once.
SILENT = """import "kscript/report" as report { watched }

error Payment { code: string }

fn fails(): int->watched("mail", "checkout") { throw Payment "No money" { code: "declined" } }

let mail = report.to("mail")
CALL
"""
WAITS = [
    ('let one = mail->send(report.entry("one"), timeout: 1s)\necho "{one.ok} {one.code} {one.sent}"', "true pending 1"),
    ('echo mail->start(report.entry("two"))', "true"),
    ('try { let n = fails() } catch Payment as err { echo err.code }', "declined"),
    ('let many = mail->sendAll([report.entry("a"), report.entry("b")], timeout: 1s)\necho "{many.ok} {many.code} {many.sent}"', "false timeout 1"),
]

MANY = """import "kscript/report" as report
import "kscript/mail" as mail

let failures = report.to("mail")
for i in 0..300 { let told = failures->start(report.entry("x")) }
echo mail.compose(to: "ann@books.test", subject: "Sign in", text: "Here")->send(timeout: 1s).code
"""

# What nobody outside kscript/report reads.
PEEK = """import "kscript/report" as report
echo report.webhook("http://127.0.0.1:9/").URL
"""


class Server(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        headers = {name.lower(): value for name, value in self.headers.items()}
        headers["types"] = self.headers.get_all("Content-Type")
        self.server.got.append((self.path, headers, body))
        # The script waits for this answer, so it lives until what it sent
        # without waiting has arrived.
        if self.path == "/slow":
            time.sleep(5)
        if b'"later"' in body:
            self.server.later.set()
        if b'"last"' in body:
            self.server.later.wait(3)
            time.sleep(4.5)
        answer = b"a" * 5000 if b'"later"' in body else b""
        self.send_response(500 if self.path == "/down" else 200)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)


def project(root, name="app", more=()):
    app = root / name
    app.mkdir()
    dependencies = {}
    for slug in (*SLUGS, *more):
        shutil.copytree(LIBRARIES / f"kscript-{slug}", app / f"kscript-{slug}")
        dependencies[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    for slug in ("client", "report"):
        dependencies[f"kscript/{slug}"]["service"] = True
    if more:
        dependencies["kscript/routes"]["listen"] = True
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
    # A content type that is given stands alone.
    assert [headers["types"] for path, headers, _ in got if path == "/typed"] == [["application/vnd.shop+json"]], got
    assert all(headers["authorization"] == "Bearer k" and headers["content-type"] == "application/json" for headers, _ in hooks), hooks
    # Neither the hidden field of the error nor the secret of an old DSN goes out.
    for path, headers, body in got:
        # The whole card number and its name: four digits alone can stand in a time or an ID.
        assert b"4111-1111" not in body and b"card" not in body and "old" not in str(headers), (path, body)


def kept(state):
    """The codes of the requests that nobody waited for, as the provider keeps them."""
    database = sqlite3.connect(state)
    found = sorted(database.execute("SELECT code, length(body) FROM calls"), key=str)
    database.close()
    return found


def main():
    kscript, built = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"127.0.0.1:{server.server_address[1]}"
    expected = ["true 200 1", "true", "2", "2", "false http 500 0", "network", "denied 0", "false", "true", "true", "true", "true",
                "{by: , environment: production, headers: <hidden>, release: 1.4.2, sentry: true, url: <hidden>}",
                "{by: , environment: , headers: <hidden>, release: , sentry: false, url: <hidden>}"]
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
        # The tests of the package: it asks the service, so an application runs them.
        shutil.copy(Path(__file__).with_name("report.test.kscript"), app / "unit.test.kscript")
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
            # A record prints its fields by name or as written, by the compiler.
            lines = ["{" + ", ".join(sorted(line[1:-1].split(", "))) + "}" if line.startswith("{") else line for line in lines]
            assert lines == expected, (lines, done.stderr)
            checked(server.got)
            # A long answer to `start` is not kept, and a slow one is given up
            # after 3.5 s. The third is the `send` that waited 8 s.
            state = root / "private/kscript-services-state.sqlite"
            assert kept(state) == [("", 0), ("limit", 0), ("timeout", 0)], kept(state)
            database = sqlite3.connect(state)
            database.execute("DELETE FROM calls")
            database.commit()
            database.close()
        (app / "huge.kscript").write_text(HUGE.replace("HOOK", f"http://{base}/in"), encoding="utf-8")
        locked = call(app, kscript, "lock", "huge.kscript")
        assert locked.returncode == 0, locked.stdout
        server.got = []
        done = call(app, kscript, "run", "huge.kscript", "--service", service, "--locked")
        assert done.returncode != 0 and json.loads(done.stdout)["diagnostics"][0]["code"] == "KS_VALUE_LIMIT", done.stdout
        assert server.got == [], server.got
        for field in ("url", "headers"):
            (app / "peek.kscript").write_text(PEEK.replace("URL", field), encoding="utf-8")
            refused = call(app, kscript, "lock", "peek.kscript")
            assert refused.returncode != 0 and json.loads(refused.stdout)["diagnostics"][0]["code"] == "KS_PRIVATE", refused.stdout
        (app / "mailed.kscript").write_text(MAILED, encoding="utf-8")
        locked = call(app, kscript, "lock", "mailed.kscript")
        assert locked.returncode == 0, locked.stdout
        config.write_text(json.dumps({"mail": LOGGED}))
        done = call(app, kscript, "run", "mailed.kscript", "--service", service, "--locked")
        assert done.returncode == 0 and "true  1" in done.stdout, (done.stdout, done.stderr)
        told = done.stdout + done.stderr
        assert "No mail is sent" in told and "ops@books.test" in told and "4111" not in told, told
        config.write_text(json.dumps({"mail": {key: value for key, value in LOGGED.items() if key != "errors"}}))
        done = call(app, kscript, "run", "mailed.kscript", "--service", service, "--locked")
        assert done.returncode == 0 and "false off 0" in done.stdout, (done.stdout, done.stderr)
        silent = socket.create_server(("127.0.0.1", 0))
        mailer = {"transport": "smtp", "host": "127.0.0.1", "port": silent.getsockname()[1], "encryption": "none"}
        config.write_text(json.dumps({"mail": dict(LOGGED, default="shop", mailers={"shop": mailer})}))
        for number, (written, answer) in enumerate(WAITS):
            program = app / f"silent{number}.kscript"
            program.write_text(SILENT.replace("CALL", written), encoding="utf-8")
            locked = call(app, kscript, "lock", program.name)
            assert locked.returncode == 0, locked.stdout
            state.unlink(missing_ok=True)
            began = time.monotonic()
            done = call(app, kscript, "run", program.name, "--service", service, "--locked")
            # The longest limit here is 2 s, and the provider would wait 30 s.
            assert time.monotonic() - began < 15, (written, time.monotonic() - began)
            assert done.returncode == 0, (done.stdout, done.stderr)
            output = json.loads(done.stdout)["result"]["output"] if done.stdout.startswith("{") else done.stdout
            assert output.strip() == answer, (written, output, done.stderr)
        # Many reports that nobody waits for leave room for other mail.
        other = root / "many"
        other.mkdir()
        dependencies = {}
        for slug in (*SLUGS, "mail", "terminal"):
            shutil.copytree(LIBRARIES / f"kscript-{slug}", other / f"kscript-{slug}")
            dependencies[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
        for slug in ("client", "report", "mail"):
            dependencies[f"kscript/{slug}"]["service"] = True
        (other / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}))
        (other / "many.kscript").write_text(MANY, encoding="utf-8")
        locked = call(other, kscript, "lock", "many.kscript")
        assert locked.returncode == 0, locked.stdout
        state.unlink(missing_ok=True)
        done = call(other, kscript, "run", "many.kscript", "--service", service, "--locked")
        assert done.returncode == 0, (done.stdout, done.stderr)
        output = json.loads(done.stdout)["result"]["output"] if done.stdout.startswith("{") else done.stdout
        assert output.strip() == "timeout", (output, done.stderr)
        silent.close()
        config.write_text(json.dumps({"origins": [f"http://{base}", "http://127.0.0.1:9"]}))
        site = project(root, "site", ROUTES)
        (site / "main.kscript").write_text(SITE.replace("HOOK", f"http://{base}/in"), encoding="utf-8")
        locked = call(site, kscript, "lock", "main.kscript")
        assert locked.returncode == 0, locked.stdout
        server.got = []
        with listening([kscript, "serve", "main.kscript", "--port", "0", "--service", str(service), "--locked"], site) as address:
            status, _, body = fetch(address, "/late")
            assert (status, body) == (200, b"page"), (status, body)
        assert server.got == [], server.got
    server.shutdown()
    print("report: VM and standalone passed")


if __name__ == "__main__":
    main()
