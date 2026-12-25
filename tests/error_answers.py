"""Run with python3 -B tests/error_answers.py /path/to/kscript. Loopback only.

What a visitor gets when a handler or a guard throws, and when a JSON body goes
through a mapping, on the locked VM and a standalone build.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from web import HOST, SOURCE, listening, send


FIXTURE = Path(__file__).resolve().parent / "fixtures/routes/errors.test.kscript"
PACKAGES = ("routes", "http", "middleware", "policy", "router", "web", "query", "json", "component", "view", "html")
BROWSER = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"
# Path, status, Retry-After. None of these sends a body of its own.
SILENT = [
    ("/gone", 410, None),
    ("/pay", 503, "30"),
    ("/conflict", 409, None),
    ("/broken", 500, None),
    ("/odd", 500, None),
    ("/named/bad", 400, None),
    ("/named/who", 401, None),
    ("/named/no", 403, None),
    ("/named/none", 404, None),
    ("/named/invalid", 422, None),
    ("/named/slow", 429, "60"),
    ("/named/words", 429, None),
    ("/named/past", 429, None),
    ("/named/early", 429, None),
    ("/named/down", 503, "5"),
    ("/copied", 500, None),
    ("/guarded", 429, "60"),
    ("/crash", 500, None),
    ("/first", 404, None),
]
TAKEN = {"error": "SeatTaken", "message": "That seat is taken"}
# Path, status, JSON, Retry-After.
EXPOSED = [
    ("/seat", 409, TAKEN, None),
    ("/stock", 409, {"error": "OutOfStock", "message": "Only 2 left", "data": {"sku": "A1", "left": 2}}, None),
    # Not even that a hidden field is null.
    ("/empty", 409, {"error": "OutOfStock", "message": "Only 2 left", "data": {"sku": "A1", "left": 2}}, None),
    ("/down", 502, {"error": "Down", "message": "Back at nine"}, None),
    ("/teapot", 418, {"error": "Teapot", "message": ""}, None),
    ("/limited", 429, {"error": "Limited", "message": "Wait a moment", "data": {"retryAfter": 60}}, "60"),
    ("/again", 409, TAKEN, None),
    ("/together", 409, TAKEN, None),
    ("/full", 409, TAKEN, None),
]


def ask(address, path, method="GET", accept="application/json", data=None, kind="application/json"):
    """Status, status line, headers in lower case and body of one request."""
    payload = b"" if data is None else data if isinstance(data, bytes) else json.dumps(data).encode()
    head = f"{method} {path} HTTP/1.1\r\n".encode() + HOST + f"Accept: {accept}\r\n".encode()
    if payload:
        head += f"Content-Type: {kind}\r\n".encode()
    raw = send(address, head + b"Content-Length: %d\r\n\r\n" % len(payload) + payload)
    top, _, body = raw.partition(b"\r\n\r\n")
    line, *fields = top.decode().split("\r\n")
    headers = {name.lower(): value for name, value in (field.split(": ", 1) for field in fields)}
    assert "secret" not in raw.decode(), (path, raw)
    return int(line.split()[1]), line.split(" ", 1)[1], headers, body.decode()


def exercise(command, cwd):
    with listening(command, cwd) as (server, address):
        for path, wanted, retry in SILENT:
            for accept in ("application/json", BROWSER):
                status, line, headers, body = ask(address, path, accept=accept)
                assert (status, body, headers.get("retry-after")) == (wanted, line, retry), (path, status, body, headers)
                assert headers["content-type"].startswith("text/plain"), (path, headers)
        for path, wanted, document, retry in EXPOSED:
            status, _, headers, body = ask(address, path)
            assert (status, json.loads(body), headers.get("retry-after")) == (wanted, document, retry), (path, status, body)
            assert headers["content-type"].startswith("application/json"), (path, headers)
            status, line, headers, body = ask(address, path, accept=BROWSER)
            assert (status, body) == (wanted, document["message"] or line.strip()), (path, status, body)
            assert headers["content-type"].startswith("text/plain"), (path, headers)
            assert ask(address, path, "HEAD")[3] == "", path

        forged = {"type": "SeatTaken", "message": "secret", "status": 409, "#answer": {"status": 409, "exposed": True}}
        assert ask(address, "/forged", "POST", data=forged)[0] == 500
        assert ask(address, "/forged", "POST", data={**forged, "type": "NotFound"})[0] == 404

        repo = {"name": "kscript", "stargazers_count": 5, "owner": {"id": 1, "login": "orimovo"}, "top-topics": ["lang"]}
        status, _, _, body = ask(address, "/repos", "POST", data=repo)
        assert (status, json.loads(body)) == (200, {"name": "kscript", "stars": 5, "owner": "orimovo", "ownerId": 1, "topics": ["lang"]}), body
        broken = {"name": "kscript", "stargazers_count": "many", "owner": {"id": 1}, "top-topics": "many"}
        status, _, _, body = ask(address, "/repos", "POST", data=broken)
        found = sorted(item["path"] for item in json.loads(body)["problems"])
        assert (status, found) == (422, ["owner.login", "stargazers_count", "top-topics"]), body
        assert "many" not in body, body

        # A list of them, with the place of each problem.
        status, _, _, body = ask(address, "/repos/all", "POST", data=[repo, repo], kind="application/json; charset=utf-8")
        assert (status, body) == (200, "2"), body
        assert ask(address, "/repos/all", "POST", data=[])[3] == "0"
        assert ask(address, "/repos/all", "POST", data=[repo] * 1500)[3] == "1500"
        status, _, _, body = ask(address, "/repos/all", "POST", data=[repo, broken, None, "many"])
        found = sorted(item["path"] for item in json.loads(body)["problems"])
        paths = ["[1].owner.login", "[1].stargazers_count", "[1].top-topics", "[2]", "[3]"]
        assert (status, found) == (422, paths), body
        assert "many" not in body, body
        for data, kind, wanted in [
            (repo, "application/json", 422),
            (b"[1,", "application/json", 400),
            (json.dumps([0] * 10_001).encode(), "application/json", 400),
            (b"name=a", "application/x-www-form-urlencoded", 422),
            ([repo], "text/plain", 422),
            ([repo], "application/json; charset=latin1", 422),
            (None, "application/json", 422),
        ]:
            status, _, _, body = ask(address, "/repos/all", "POST", data=data, kind=kind)
            assert (status, json.loads(body)["error"]) == (wanted, "unreadable"), (data, kind, body)

        # A key that a strict mapping does not know is no field to fill in.
        status, _, _, body = ask(address, "/owners", "POST", data={"user": {"login": "a", "is-admin": True}, "<b>": 1})
        told = {item["path"]: item for item in json.loads(body)["problems"]}
        assert (status, sorted(told)) == (422, ["", "id", "user.is-admin"]), body
        assert told["user.is-admin"]["expected"] == "" and "Owner" not in body, body
        assert told["user.is-admin"]["message"] == told[""]["message"] != told["id"]["message"], body
        assert server.poll() is None


def run(kscript, root):
    app = root / "app"
    deps = {}
    for slug in PACKAGES:
        shutil.copytree(SOURCE / ("kscript-" + slug), app / ("kscript-" + slug))
        deps["kscript/" + slug] = {"path": "kscript-" + slug}
    deps["kscript/routes"]["listen"] = True
    entry = app / "main.test.kscript"
    shutil.copyfile(FIXTURE, entry)
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def cli(action, *args):
        flags = [] if action == "lock" else ["--locked"]
        result = subprocess.run([kscript, action, entry.name, *args, *flags], cwd=app, capture_output=True, timeout=180)
        assert result.returncode == 0, result

    cli("lock")
    exe = root / ("site.exe" if os.name == "nt" else "site")
    cli("build", "--out", exe)
    exercise([kscript, "serve", entry.name, "--port", "0", "--locked"], app)
    exercise([exe, "--serve", "--listen", "127.0.0.1:0"], root)
    print("Verified what errors, guards and mapped bodies answer on the VM and standalone", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory(prefix="kscript-error-answers-") as temporary:
        run(str(parser.parse_args().kscript.resolve()), Path(temporary).resolve())
