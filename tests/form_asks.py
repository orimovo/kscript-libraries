"""Forms that ask the database whether a value is free or exists.

Run `python3 -B tests/form_asks.py KSCRIPT SERVICES`. A proxy stands in for the
service, passes every byte on and keeps a copy, in which the reads are counted.
Set KSCRIPT_TEST_POSTGRES to a dedicated, disposable PostgreSQL database for the
same suite there.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlencode

import newer
from web import HOST, listening, send

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = "service sql orm shared http middleware policy query router web json html view component routes".split()
PROXY = """#!{python}
import os, subprocess, sys, threading
real = subprocess.Popen([{service!r}, *sys.argv[1:]], stdin=subprocess.PIPE)
with open({log!r}, "ab", buffering=0) as log:
    while part := os.read(0, 65536):
        log.write(part)
        if os.path.exists({stop!r}):
            real.kill()
            sys.exit(1)
        real.stdin.write(part)
        real.stdin.flush()
real.stdin.close()
sys.exit(real.wait())
"""
LONG = "a long enough secret"
FORM = "application/x-www-form-urlencoded"


class App:
    """One listening app with its database, seen through the proxy."""

    def __init__(self, address, log):
        self.address, self.log, self.last = address, log, 0

    def call(self, path, data, who, method="POST", **headers):
        """Status, body and how often the database was asked to read or write."""
        form = isinstance(data, (list, dict)) and not headers.pop("json", False)
        payload = (urlencode(data, doseq=True) if form else json.dumps(data)).encode()
        fields = {"Content-Type": FORM if form else "application/json", "X-Real-IP": who, **headers}
        lines = "".join(f"{name.replace('_', '-')}: {value}\r\n" for name, value in fields.items()).encode()
        head = f"{method} {path} HTTP/1.1\r\n".encode() + HOST + lines + b"Content-Length: %d\r\n\r\n" % len(payload)
        raw = send(self.address, head + payload)
        top, _, body = raw.partition(b"\r\n\r\n")
        sent = self.log.read_bytes() if self.log.exists() else b""
        new, self.last = sent[self.last:], len(sent)
        counts = {name: new.count(name.encode()) for name in ("sql.query", "sql.execute", "shared.take")}
        # A reply without a body says its own status line and nothing else.
        line = top.split(b"\r\n")[0].split(b" ", 1)[1]
        return int(line.split()[0]), "" if body == line else body.decode(), counts


def problems(body):
    document = json.loads(body)
    assert document["error"] == "invalid" and all(item["message"] for item in document["problems"]), document
    return [(item["path"], item["expected"]) for item in document["problems"]]


def exercise(app, stop, once):
    good = {"id": 3, "email": "new@example.test", "team": 7, "password": LONG}

    def refused(who, changes, status=422, **headers):
        found, body, counts = app.call("/users", {**good, **changes}, who, **headers)
        assert found == status, (changes, found, body)
        assert counts["sql.execute"] == 0, (changes, counts)
        for secret in (LONG, "short pw", "ann@example.test"):
            assert secret not in body, (changes, body)
        return problems(body), counts["sql.query"], counts["shared.take"]

    # Everything wrong is in one reply, in the order of the fields and then of
    # the ask lines.
    every = [("password", "string"), ("email", "email"), ("team", "Team.Id")]
    wrong = {"email": "ann@example.test", "team": 99, "password": "short pw"}
    assert refused("a", wrong) == (every, 2, 1)
    assert refused("a", wrong, json=True) == (every, 2, 1)
    # A field that broke its own rule is not asked, and a rule that no field
    # passed spends no try.
    assert refused("a", {"email": "nobody"}) == ([("email", "email")], 1, 1)
    assert refused("a", {"email": "nobody", "team": "x"}) == ([("email", "email"), ("team", "Team.Id")], 0, 0)
    assert refused("a", {"team": "7"}, json=True) == ([("team", "Team.Id")], 1, 1)
    # One query for a list, whatever its length and however often an item repeats.
    assert refused("a", {"teams": ["red", "blue", "red", "green"]}) == ([("teams", "list<string>")], 3, 1)
    # A value no row can hold is not there, and costs no query.
    assert refused("a", {"teams": ["red", "far too long"]}) == ([("teams", "list<string>")], 2, 1)
    assert refused("a", {"teams": ["red"] * 101}, json=True) == ([("teams", "list<string>")], 2, 1)

    # A browser gets its page back with what it typed, never the password.
    found, page, _ = app.call("/users", {**good, **wrong}, "b", Accept="text/html")
    assert found == 422 and 'value="ann@example.test"' in page and 'value="99"' in page, page
    assert "short pw" not in page
    said = [line.split(">", 1)[1] for line in page.split("<p ")[1:]]
    assert said[0].startswith("<") and all(not text.startswith("<") for text in said[1:]), page

    # A value that is free is saved. A value is asked as its column holds it. The two answers cost the same reads.
    found, body, counts = app.call("/users", {**good, "teams": ["red", " BLUE ", "blue"]}, "b")
    assert (found, body, counts["sql.query"]) == (201, "saved new@example.test", 3), body
    assert refused("b", {"id": 4, "teams": ["red"]}) == ([("email", "email")], 3, 1)

    # Two requests can both find a value free. The index decides, and says so
    # on the same field.
    def race(number):
        return app_call_only(app, {**good, "id": number, "email": "race@example.test"}, f"r{number}")

    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(race, range(10, 18)))
    assert sorted(status for status, _ in replies) == [201] + [422] * 7, replies
    assert all([path for path, _ in problems(body)] == ["email"] for status, body in replies if status == 422), replies
    app.last = len(app.log.read_bytes())

    # An edit keeps the record's own value. Nothing sent names the record.
    def edit(url, email, caller, extra={}):
        return app.call(url, {"email": email, **extra}, "c", method="PUT", X_User=caller)

    assert edit("/users/1", "ann@example.test", 1)[:2] == (200, "saved ann@example.test")
    found, body, _ = edit("/users/1", "bob@example.test", 1, {"user": 2, "id": 2, "except": 2})
    assert found == 422 and problems(body) == [("email", "email")]
    assert edit("/users/1?user=2", "bob@example.test", 1)[0] == 422
    # Someone else's record: refused before the body is asked about.
    found, body, counts = edit("/users/2", "bob@example.test", 1)
    assert (found, body, counts["shared.take"], counts["sql.query"]) == (403, "", 0, 1), (found, body, counts)
    assert edit("/users/99", "x@example.test", 1)[0] == 404

    # Over the budget nothing is asked, and nothing is saved either.
    fine = {"email": "last@example.test", "id": 5}
    for _ in range(20):
        assert refused("d", {**fine, "team": 99})[0] == [("team", "Team.Id")]
    assert refused("d", fine, status=429) == ([("", "")], 0, 1)
    assert refused("d", {**fine, "email": "ann@example.test"}, status=429) == ([("", "")], 0, 1)
    assert refused("d", {**fine, "password": "short pw"}) == ([("password", "string")], 0, 1)
    found, page, _ = app.call("/users", {**good, **fine}, "d", Accept="text/html")
    assert found == 429 and '<p class="all"></p>' not in page and "last@example.test" in page and LONG not in page, page
    assert app.call("/users", {**good, **fine}, "e")[0] == 201

    # A guest with many addresses. Everyone together has a limit too, and an
    # address that has no tries left takes none of it.
    news = {"email": "ann@example.test"}
    assert [app.call("/news", news, "g")[0] for _ in range(25)] == [422] * 20 + [429] * 5
    answers = [app.call("/news", news, f"many{number}") for number in range(15)]
    assert [status for status, _, _ in answers] == [422] * 10 + [429] * 5, answers
    assert [counts["sql.query"] for _, _, counts in answers] == [1] * 10 + [0] * 5, answers

    # A database that cannot answer is a service that is away: no body, no
    # handler and no word about the value.
    once("teardown.test.kscript")
    for email in ("ann@example.test", "other@example.test"):
        for accept in ({}, {"Accept": "text/html"}):
            found, body, counts = app.call("/users", {**good, "id": 6, "email": email}, "f", **accept)
            assert (found, body, counts["sql.execute"]) == (503, "", 0), (found, body, counts)
    once("setup.test.kscript")
    assert app.call("/users", {**good, "id": 6, "email": "six@example.test"}, "f")[0] == 201
    # The budget cannot be counted either, which is an error of its own.
    stop.touch()
    found, body, _ = app.call("/users", {**good, "id": 7, "email": "seven@example.test"}, "f")
    assert (found, body) == (500, ""), (found, body)
    stop.unlink()


def app_call_only(app, data, who):
    """A request from a thread, without the shared count."""
    payload = urlencode(data).encode()
    head = b"POST /users HTTP/1.1\r\n" + HOST + f"Content-Type: {FORM}\r\nX-Real-IP: {who}\r\n".encode()
    raw = send(app.address, head + b"Content-Length: %d\r\n\r\n" % len(payload) + payload)
    top, _, body = raw.partition(b"\r\n\r\n")
    return int(top.split()[1]), body.decode()


def check(cli, provider, work):
    postgres = os.environ.pop("KSCRIPT_TEST_POSTGRES", None)
    app = work / "app"
    shutil.copytree(ROOT / "tests/fixtures/asks", app)
    deps = {}
    for slug in PACKAGES:
        shutil.copytree(ROOT / "libraries" / f"kscript-{slug}", app / f"kscript-{slug}")
        newer.loosen(app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    for slug in ("sql", "orm", "shared"):
        deps[f"kscript/{slug}"]["service"] = True
    # The routes library asks nothing itself: it gets the listener and no more.
    deps["kscript/routes"]["listen"] = True
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    service = Path(shutil.copy2(provider, work))
    log, stop, proxy = work / "requests", work / "stop", work / "proxy"
    proxy.write_text(PROXY.format(python=sys.executable, service=str(service), log=str(log), stop=str(stop)), encoding="utf-8")
    proxy.chmod(0o700)
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    os.environ.update(KSCRIPT_HOME=str(work / "home"), KSCRIPT_ENV="prod")

    def run(*args):
        result = subprocess.run(args, cwd=app, capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, (args, result.stdout, result.stderr)
        return result.stdout

    def once(entry):
        run(cli, "lock", entry)
        run(cli, "run", entry, "--service", service, "--locked")

    run(cli, "lock", "main.kscript")
    details = json.loads(run(cli, "tree", "main.kscript", "--why", "kscript/routes", "--locked"))["result"]
    assert details["listenDelegated"] and not details.get("serviceDelegated"), details
    exe = work / ("app.exe" if os.name == "nt" else "server")
    run(cli, "build", "main.kscript", "--out", exe, "--locked")
    databases = {"SQLite": str(work / "asks.db")}
    if postgres:
        databases["PostgreSQL"] = postgres
    for name, database in databases.items():
        for native in (False, True):
            # Each run starts with nobody's tries counted.
            shared = work / f"shared-{name}-{native}"
            config.write_text(json.dumps({"database": database, "shared": {"path": str(shared)}}), encoding="utf-8")
            once("setup.test.kscript")
            run(cli, "lock", "main.kscript")
            grants = ["--service", str(proxy)]
            command = [exe, "--serve", "--listen", "127.0.0.1:0", *grants] if native else [cli, "serve", "main.kscript", "--port", "0", *grants, "--locked"]
            log.unlink(missing_ok=True)
            with listening(command, app) as (_, address):
                exercise(App(address, log), stop, once)
            # The next suite on this PostgreSQL database expects no migration.
            once("teardown.test.kscript")
            print(f"Verified the ask lines on {name}, {'standalone' if native else 'VM'}", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check(args.kscript.resolve(strict=True), args.provider.resolve(strict=True), Path(tmp).resolve())
