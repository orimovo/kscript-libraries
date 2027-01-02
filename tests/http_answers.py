"""Run with python3 -B tests/http_answers.py /path/to/kscript. Loopback only.

Checks functions after an answer, headers for every answer, answers to other
sites, pages of other sites that post, where a refused page goes, who asks
behind a proxy and the limits of a body, on the VM and in a standalone program.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

from web import SOURCE, listening, send


FIXTURE = Path(__file__).resolve().parent / "fixtures/routes/answers.test.kscript"
SITE = "https://app.example.com"
LOCAL = "http://localhost:5173"
POLICY = {
    "headers": {"X-Site": "books", "Strict-Transport-Security": "max-age=60", "Content-Security-Policy": "default-src 'self'"},
    "corsOrigins": [SITE, LOCAL],
    "corsHeaders": ["X-Trace"],
    "corsPaths": ["/api", "/area"],
    "corsCredentials": True,
    "bodyLimit": "4KB",
    "uploadLimit": "8KB",
    "redirectOrigins": ["https://id.example.com"],
}
SECRET = "test-proxy-secret-0123456789"
PAGE = {"Accept": "text/html,application/xhtml+xml"}
JSON = {"Content-Type": "application/json"}


class Answer:
    def __init__(self, raw):
        head, _, self.body = raw.partition(b"\r\n\r\n")
        self.line, *lines = head.decode().split("\r\n")
        self.status = int(self.line.split()[1])
        self.fields = [(name.lower(), value) for name, value in (line.split(": ", 1) for line in lines)]

    def get(self, name):
        found = [value for key, value in self.fields if key == name]
        assert len(found) < 2, (name, self.fields)
        return found[0] if found else None

    def __repr__(self):
        return f"{self.line} {self.fields} {self.body!r}"


def ask(address, path, method="GET", headers=None, body=b"", host="localhost"):
    fields = {"Host": host, **(headers or {})}
    if body:
        fields["Content-Length"] = str(len(body))
    lines = "".join(f"{name}: {value}\r\n" for name, value in fields.items())
    return Answer(send(address, f"{method} {path} HTTP/1.1\r\n{lines}\r\n".encode() + body))


def after(address, pages=False):
    """Which functions saw an answer: the ones of its route, then of the groups, then of the application."""
    whole = "own,area,second,app"
    group = "area,second,app"
    for path, status, trail in (
        ("/", 200, "app"), ("/missing", 404, "app"),
        ("/area/text", 200, whole), ("/area/inner/text", 200, whole), ("/area/refused", 403, whole),
        *((f"/area/{name}", status, group) for name, status in (
            ("data", 200), ("html", 200), ("away", 303), ("pdf", 200), ("taken", 409), ("broken", 503),
            ("masked", 500), ("failure", 503), ("books/7", 200), ("books/x", 404))),
        ("/area/missing", 404, "app"),
    ):
        answer = ask(address, path)
        if pages and path == "/area/broken":
            # The developer gets what failed in place of the answer.
            assert answer.status == status and answer.get("x-trail") is None and b"called from" in answer.body, answer
            continue
        assert (answer.status, answer.get("x-trail"), answer.get("x-served-by")) == (status, trail, "books"), (path, answer)
        assert b"secret" not in answer.body, answer
        assert ask(address, path, "HEAD").get("x-trail") == trail, path
    assert ask(address, "/area/text", "POST").get("x-trail") == "app"
    assert ask(address, "/area/taken").body and ask(address, "/area/failure").body == b'{"error":"busy"}'
    refused = ask(address, "/area/notes", "POST", JSON, b'{"title":1}')
    assert (refused.status, refused.get("x-trail")) == (422, group), refused

    # A function never learns what the visitor does not get either.
    assert ask(address, "/told/text").get("x-told") == "200:text"
    for path, status in (("/told/broken", 503), ("/told/masked", 500)):
        told = None if pages and path == "/told/broken" else f"{status}:"
        assert ask(address, path).get("x-told") == told, path
    louder = ask(address, "/louder")
    assert (louder.status, louder.body) == (202, b"TEXT"), louder
    # One that throws or swaps the contents of a file, and a program that crashes, send nothing.
    for path in ("/throws", "/swaps", "/area/crash"):
        answer = ask(address, path)
        assert (answer.status, answer.body == b"", answer.get("x-trail")) == (500, not pages, None), answer


def answers(address, pages=False):
    for path, status, kind, body in (
        ("/calendar", 200, "text/calendar; charset=utf-8", b"BEGIN:VCALENDAR"),
        ("/gone", 410, "text/plain; charset=utf-8", b"This book is gone"),
        ("/early", 425, "text/plain; charset=utf-8", b"later"),
        ("/unnamed", 299, "text/plain; charset=utf-8", b"own"),
        ("/trace", 200, "application/json", b'{"ok":true}'),
        ("/encoded", 200, "application/json", b"[1,2]"),
        ("/problem", 409, "application/problem+json", b'{"title":"Full"}'),
    ):
        answer = ask(address, path)
        assert (answer.status, answer.get("content-type"), answer.body) == (status, kind, body), answer
        assert answer.get("x-content-type-options") == "nosniff"
    assert ask(address, "/early").line.endswith("Too Early") and ask(address, "/unnamed").line.rstrip() == "HTTP/1.1 299"
    assert ask(address, "/trace").get("x-trace") == "a1"
    empty = ask(address, "/empty")
    assert (empty.status, empty.get("content-length"), empty.body) == (204, None, b""), empty
    reset = ask(address, "/reset")
    assert (reset.status, reset.get("content-type"), reset.body) == (205, None, b""), reset
    moved = ask(address, "/moved")
    assert (moved.status, moved.get("location")) == (301, "/"), moved
    assert ask(address, "/type/fine").status == 200
    for kind, where in (("here", "/people/7"), ("listed", "https://id.example.com/people/7")):
        made = ask(address, "/made/" + kind)
        assert (made.status, made.get("location"), made.body) == (201, where, b'{"id":7}'), made
    for path in ("/made/other", "/made/plain", "/made/host", "/made/back", "/made/line", "/found", "/by-hand"):
        answer = ask(address, path)
        assert (answer.status, answer.get("location"), answer.get("x-injected")) == (500, None, None), answer
    for path in ("/type/none", "/type/name", "/type/line", "/type/letters", "/type/space", "/status"):
        answer = ask(address, path)
        assert (answer.status, answer.get("x-injected"), answer.body == b"") == (500, None, not pages), answer


def site(address):
    for path in ("/", "/missing", "/area/data", "/area/masked", "/static/site.css"):
        answer = ask(address, path)
        assert (answer.get("x-site"), answer.get("strict-transport-security")) == ("books", "max-age=60"), answer
    assert ask(address, "/framed").get("x-site") == "page"
    # The policy of the site is for its pages.
    assert ask(address, "/area/html").get("content-security-policy") == "default-src 'self'"
    for path in ("/", "/area/data", "/area/masked", "/static/site.css"):
        assert ask(address, path).get("content-security-policy") == "default-src 'none'", path
    assert "sandbox" in ask(address, "/area/pdf").get("content-security-policy")
    css = ask(address, "/static/site.css")
    assert (css.status, css.get("x-trail"), css.body) == (200, "own,app", b"p { }\n"), css
    # A cache for everybody never keeps the cookie of one visitor.
    version = hashlib.sha256(b"p { }\n").hexdigest()
    assert "public" in ask(address, "/static/site.css?v=" + version).get("cache-control")
    mine = ask(address, "/mine/site.css?v=" + version)
    assert (mine.status, mine.get("cache-control"), mine.get("set-cookie") is None) == (200, "no-store", False), mine


def cors(address, developing):
    def origin(path, value, **more):
        return ask(address, path, headers={"Origin": value, **more})

    for path, status in (("/area/data", 200), ("/area/taken", 409), ("/area/masked", 500), ("/api/books", 200), ("/area/refused", 403)):
        answer = origin(path, SITE)
        assert answer.status == status, answer
        assert (answer.get("access-control-allow-origin"), answer.get("access-control-allow-credentials")) == (SITE, "true"), answer
        assert (answer.get("vary"), answer.get("cross-origin-resource-policy")) == ("Origin", "cross-origin"), answer
        assert "X-Trail" in answer.get("access-control-expose-headers").split(", ")
    for path, value in (("/area/data", "https://evil.example"), ("/area/data", "null"), ("/area/data", SITE + ".evil.example"),
                        ("/area/data", SITE.upper()), ("/", SITE), ("/apis", SITE)):
        answer = origin(path, value)
        assert answer.get("access-control-allow-origin") is None and answer.get("vary") == "Origin", (value, answer)
        assert answer.get("cross-origin-resource-policy") == "same-origin", answer
    # An origin on this computer is for developing.
    assert origin("/area/data", LOCAL).get("access-control-allow-origin") == (LOCAL if developing else None)

    asks = {"Access-Control-Request-Method": "PUT"}
    first = ask(address, "/api/books", "OPTIONS", {"Origin": SITE, **asks})
    assert (first.status, first.get("access-control-allow-origin"), first.body) == (204, SITE, b""), first
    assert first.get("access-control-allow-methods") == "GET, HEAD, PUT" and first.get("access-control-max-age") == "600"
    assert first.get("access-control-allow-headers") == "Authorization, Content-Type, X-Trace"
    # Neither a guard nor a handler answers that question.
    for path in ("/area/refused", "/api/any", "/api/own"):
        answer = ask(address, path, "OPTIONS", {"Origin": SITE, **asks})
        assert (answer.status, answer.get("access-control-allow-origin"), answer.body) == (204, SITE, b""), (path, answer)
    for path, value in (("/api/books", "https://evil.example"), ("/account", SITE)):
        answer = ask(address, path, "OPTIONS", {"Origin": value, **asks})
        assert answer.status == 204 and not [n for n, _ in answer.fields if n.startswith("access-control-")], answer
    plain = ask(address, "/api/books", "OPTIONS")
    assert (plain.status, plain.get("allow")) == (204, "GET, HEAD, PUT, OPTIONS"), plain
    assert ask(address, "/api/own", "OPTIONS").body == b"text"
    assert ask(address, "/missing", "OPTIONS").status == 404


def posts(address):
    note = b'{"title":"Read"}'

    def status(path, headers, host="localhost", method="POST"):
        return ask(address, path, method, {**JSON, **headers}, note, host).status

    for headers in ({}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {"Origin": "http://localhost"},
                    {"Origin": "https://localhost"}, {"Origin": SITE}, {"Origin": SITE, "Sec-Fetch-Site": "cross-site"}):
        assert status("/area/notes", headers) == 201, headers
    assert status("/area/notes", {"Origin": "http://localhost:80"}, "localhost:80") == 403
    assert status("/area/notes", {"Origin": "http://127.0.0.1:9"}, "127.0.0.1:9") == 201
    for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site", "Origin": "http://localhost"},
                    {"Origin": "null"}, {"Origin": "https://evil.example"}, {"Origin": "http://localhost:81"}):
        assert status("/area/notes", headers) == 403, headers
        assert status("/hook/notes", headers) == 201, headers
        # Before the guard, which would answer 401.
        assert status("/account/save", headers) == 403, headers
    assert status("/account/save", {"X-Member": "1", "Origin": SITE}) == 403
    assert ask(address, "/", headers={"Sec-Fetch-Site": "cross-site"}).status == 200


def sign_in(address):
    def go(path, headers=PAGE, method="GET"):
        answer = ask(address, path, method, headers)
        return answer.status, answer.get("location")

    member = {**PAGE, "X-Member": "1"}
    assert go("/account") == (303, "/sign-in?next=%2Faccount")
    assert go("/account/list?tab=a%20b&x=1") == (303, "/sign-in?next=%2Faccount%2Flist%3Ftab%3Da%2520b%26x%3D1")
    assert go("/account", method="HEAD")[0] == 303
    assert go("/account", {}) == (401, None) and go("/account/save", method="POST") == (401, None)
    assert go("/account", member) == (200, None) and go("/account/shut", member) == (403, None)
    # A link on another site opens the page once more, now from this site.
    for guest_or_member in (PAGE, member):
        link = ask(address, "/account/list?a=%22&b=1", headers={**guest_or_member, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "document"})
        assert (link.status, link.get("location")) == ((200, None)), link
        if guest_or_member is PAGE:
            assert b'content="0;url=/account/list?a=%22&amp;b=1"' in link.body, link
    assert go("/account", {**PAGE, "Sec-Fetch-Dest": "iframe"}) == (401, None)
    assert go("/plain") == (403, None)
    assert go("/sign-in") == (200, None) and go("/sign-in", member) == (303, "/")
    assert go("/sign-in", {"X-Member": "1"}) == (403, None)
    assert go("/sign-in?next=%2Faccount", member) == (303, "/account")
    for query, wanted in (("next=%2Faccount%2Flist%3Ftab%3Da%2520b", "/account/list?tab=a%20b"), ("", "/"), ("next=", "/"),
                          ("next=https%3A%2F%2Fevil.example", "/"), ("next=%2F%2Fevil.example", "/"), ("next=%2F%5Cevil.example", "/"),
                          ("next=%2Fa%0D%0AX-Injected%3A%201", "/"), ("next=%2F..%2F%2Fevil.example", "/"), ("next=account", "/"),
                          ("next=%2F" + "a" * 2050, "/")):
        assert go("/sign-in?" + query, method="POST") == (303, wanted), query


def limits(address):
    def status(size, path="/area/notes"):
        body = b'{"title":"' + b"a" * (size - 12) + b'"}'
        return ask(address, path, "POST", JSON, body).status

    assert status(4096) == 201 and status(4097) == 413
    large = ask(address, "/area/notes", "POST", {**JSON, "Content-Length": "99999999", "Origin": SITE})
    # Refused by its size alone, and a page of a listed site can read that.
    assert (large.status, large.get("access-control-allow-origin")) == (413, SITE), large


def peers(command, cwd):
    """What the program knows of who asks, by the headers that came."""
    with listening(command, cwd) as (_, address):
        def peer(headers, path="/peer"):
            answer = ask(address, path, headers=headers)
            assert answer.status == 200, answer
            return json.loads(answer.body)
        yield peer


def run(kscript, root):
    app = root / "app"
    deps = {}
    for slug in ("routes", "http", "middleware", "policy", "router", "web", "query", "component", "view", "html"):
        shutil.copytree(SOURCE / ("kscript-" + slug), app / ("kscript-" + slug))
        deps["kscript/" + slug] = {"path": "kscript-" + slug}
    deps["kscript/routes"]["listen"] = True
    entry = app / "main.test.kscript"
    shutil.copyfile(FIXTURE, entry)
    public = app / "public"
    public.mkdir()
    (public / "site.css").write_bytes(b"p { }\n")
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod", ANSWERS_PROXY_SECRET=SECRET, ANSWERS_SHORT="short")

    def cli(action, *args, error=None):
        flags = [] if action == "lock" else ["--locked"]
        result = subprocess.run([kscript, action, entry.name, *args, *flags], cwd=app, capture_output=True, timeout=180)
        assert (result.returncode == 0) == (error is None), result
        document = json.loads(result.stdout)
        if error:
            assert document["diagnostics"][0]["code"] == error, document
        return document

    def manifest(policy):
        (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps, "http": policy}), encoding="utf-8")

    manifest(POLICY)
    cli("lock")
    cli("check")
    exe = root / ("site.exe" if os.name == "nt" else "site")
    cli("build", "--out", exe)
    serve = [kscript, "serve", entry.name, "--port", "0", "--public", str(public)]
    alone = [exe, "--serve", "--listen", "127.0.0.1:0", "--public", str(public)]
    # A page with lines of the source needs all of: developing, no --locked and
    # no built program. `--dev` counts for nothing in production.
    for name, command, cwd, environment, developing, pages in (
        ("the VM in production", [*serve, "--dev"], app, "prod", False, False),
        ("a standalone program", alone, root, "prod", False, False),
        ("the VM with --locked", [*serve, "--dev", "--locked"], app, "dev", True, False),
        ("a standalone program on the developer's computer", alone, root, "dev", False, False),
        ("the VM while developing", [*serve, "--dev"], app, "dev", True, True),
    ):
        os.environ["KSCRIPT_ENV"] = environment
        cli("lock")
        with listening(command, cwd, drain=False) as (server, address):
            # The log is read while the server answers: a full pipe loses lines on Windows.
            lines = []
            reader = threading.Thread(target=lambda: lines.extend(server.stderr), daemon=True)
            reader.start()
            after(address, pages)
            answers(address, pages)
            site(address)
            cors(address, developing)
            posts(address)
            sign_in(address)
            limits(address)
            assert server.poll() is None
            # A line can reach the pipe after its answer. Wait for the last one before the server stops.
            until = time.monotonic() + 10
            while developing and b"bodyLimit" not in b"".join(lines) and time.monotonic() < until:
                time.sleep(0.05)
            server.kill()
            reader.join(timeout=30)
            log = b"".join(lines).decode()
            assert ("secret" in log) == developing and "crossSite" in log, log
            assert ("bodyLimit" in log and "nosniff" not in log) == developing, log
        print(f"Verified answers, other sites and limits on {name}", flush=True)

    os.environ["KSCRIPT_ENV"] = "prod"
    forwarded = {"X-Forwarded-For": "198.51.100.1, 203.0.113.9", "X-Forwarded-Proto": "https"}
    for name, command, cwd in (("the VM", serve, app), ("a standalone program", alone, root)):
        for peer in peers(command, cwd):
            mine = {"ip": "127.0.0.1", "scheme": "http", "visitor": "127.0.0.1", "origin": "http://localhost", "secret": False}
            assert peer({}) == mine
            # Anybody can write these headers, so without the flag they say nothing.
            assert peer({**forwarded, "X-Real-IP": "203.0.113.9", "Forwarded": "for=203.0.113.9", "X-Forwarded-Host": "evil.example"}) == mine
        for peer in peers([*command, "--trust-proxy", "127.0.0.1"], cwd):
            assert peer({}) == mine
            shown = {"ip": "203.0.113.9", "scheme": "https", "visitor": "203.0.113.9", "origin": "https://localhost", "secret": False}
            assert peer(forwarded) == shown
            assert peer({**forwarded, "X-Forwarded-Host": "evil.example"}) == shown
            for text, ip, visitor in (("2001:db8:1:2:3::4", "2001:db8:1:2:3::4", "2001:db8:1:2::/64"), ("::ffff:203.0.113.9", "203.0.113.9", "203.0.113.9"),
                                      ("203.0.113.9:4711", "203.0.113.9", "203.0.113.9"), ("203.0.113.9, nonsense", "127.0.0.1", "127.0.0.1"),
                                      ("203.0.113.9, 127.0.0.1", "203.0.113.9", "203.0.113.9")):
                found = peer({"X-Forwarded-For": text})
                assert (found["ip"], found["visitor"]) == (ip, visitor), (text, found)
        for peer in peers([*command, "--trust-proxy", "env:ANSWERS_PROXY_SECRET"], cwd):
            assert peer(forwarded) == mine
            assert peer({**forwarded, "X-Proxy-Secret": SECRET[:-1] + "x"}) == mine
            assert peer({**forwarded, "X-Proxy-Secret": SECRET}) == shown
        for wrong in ("0.0.0.0/0", "::/0", "10.0.0.1/8", "example.com", "env:ANSWERS_SHORT", "env:ANSWERS_NOT_SET"):
            result = subprocess.run([*command, "--trust-proxy", wrong], cwd=cwd, capture_output=True, timeout=30)
            assert result.returncode != 0 and b"LISTENING" not in result.stderr, (wrong, result)
        print(f"Verified who asks behind a proxy on {name}", flush=True)

    for wrong in ({"corsOrigins": ["*"], "corsCredentials": True}, {"corsOrigins": [SITE + "/"]}, {"corsOrigins": ["null"]},
                  {"corsOrigins": ["http://app.example.com"]}, {"corsOrigins": ["https://App.example.com"]}, {"corsPaths": ["api"]},
                  {"headers": {"Set-Cookie": "a=1"}}, {"headers": {"Access-Control-Allow-Origin": "*"}}, {"headers": {"X-A": "1", "x-a": "2"}},
                  {"headers": {"X-A": ""}}, {"headers": {"X-A": "1\r\nX-Injected: 1"}}, {"bodyLimit": "8MB"}, {"bodyLimit": "1B"},
                  {"uploadLimit": "2048MB"}):
        manifest(wrong)
        cli("lock", error="KS_MANIFEST")
    # Any site, and so never with a cookie.
    manifest({"corsOrigins": ["*"]})
    cli("lock")
    with listening(serve, app) as (_, address):
        answer = ask(address, "/api/books", headers={"Origin": "https://any.example"})
        assert answer.get("access-control-allow-origin") == "*" and answer.get("access-control-allow-credentials") is None, answer
        for cookie, status in (({}, 201), ({"Cookie": "a=1"}, 403)):
            assert ask(address, "/area/notes", "POST", {**JSON, "Sec-Fetch-Site": "cross-site", "Origin": "https://any.example", **cookie},
                       b'{"title":"a"}').status == status
    # A listed site sends no cookie until the project says so. This site always does.
    manifest({"corsOrigins": [SITE]})
    cli("lock")
    with listening(serve, app) as (_, address):
        for headers, status in (({"Origin": SITE}, 201), ({"Origin": SITE, "Cookie": "a=1"}, 403),
                                ({"Origin": SITE, "Cookie": "a=1", "Sec-Fetch-Site": "same-site"}, 403),
                                ({"Origin": "http://localhost", "Cookie": "a=1"}, 201)):
            assert ask(address, "/area/notes", "POST", {**JSON, **headers}, b'{"title":"a"}').status == status, headers
    print("Verified refused settings and an open interface", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as temporary:
        run(str(parser.parse_args().kscript.resolve()), Path(temporary).resolve())
