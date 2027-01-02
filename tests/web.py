"""Run with python3 -B tests/web.py /path/to/kscript. Uses loopback only."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time

from locks import committed


SOURCE = Path(__file__).resolve().parents[1] / "libraries"
NAME = """Joë ☀ & "'</h1><script>bad()</script> {name} ```"""
PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Welcome</title>
</head>
<body>
<main>
<article class="hello-card">
  <h1>Hello, Joë ☀ &amp; &quot;&#39;&lt;/h1&gt;&lt;script&gt;bad()&lt;/script&gt; {name} ```!</h1>
</article>
</main>
</body>
</html>""".encode()
GET = b"GET / HTTP/1.1\r\n"
HOST = b"Host: localhost\r\n"
OK = GET + HOST + b"\r\n"
POST = b"POST /echo HTTP/1.1\r\n" + HOST
CASES = [
    (OK, 200),
    (GET.replace(b"/ ", b"/?page=1&q=a%20b ") + HOST + b"\r\n", 200),
    (GET + b"hOsT: 127.0.0.1:8000\r\nAccept: */*\r\nContent-Length: 0\r\n\r\n", 200),
    (b"GET /missing HTTP/1.1\r\n" + HOST + b"\r\n", 404),
    (b"POST / HTTP/1.1\r\n" + HOST + b"\r\n", 405),
    (b"TRACE / HTTP/1.1\r\n" + HOST + b"\r\n", 405),
    (b"bad request\r\n\r\n", 400),
    (b"GET / HTTP/2\r\n" + HOST + b"\r\n", 400),
    (b"GET  / HTTP/1.1\r\n" + HOST + b"\r\n", 400),
    (b"GET /?a=%0 HTTP/1.1\r\n" + HOST + b"\r\n", 400),
    (b"GET /#bad HTTP/1.1\r\n" + HOST + b"\r\n", 400),
    (b"GET /" + b"x" * 8192 + b" HTTP/1.1\r\n" + HOST + b"\r\n", 414),
    (GET + b"\r\n", 400),
    (GET + b"Host: \r\n\r\n", 400),
    (GET + b"Host: localhost:abc\r\n\r\n", 400),
    (GET + b"Host: local..host\r\n\r\n", 400),
    (GET + HOST + b"HOST: localhost\r\n\r\n", 400),
    (GET + HOST + b"bad header: val\r\n\r\n", 400),
    (GET + HOST + b"X-Invalid: line\nbreak\r\n\r\n", 400),
    (GET + HOST + b"X-Value: \t" + bytes(range(32, 127)) + b"\r\n\r\n", 200),
    (GET + HOST + b"X-Value: bad\x7f\r\n\r\n", 400),
    (GET + HOST + b"X-Value: \xc3\xa9\r\n\r\n", 400),
    (GET + HOST + b": empty\r\n\r\n", 400),
    (POST + b"Content-Length: \r\n\r\n", 400),
    (b"GET /?a=%xx HTTP/1.1\r\n" + HOST + b"\r\n", 400),
    (GET + HOST + b"Content-Length: 7\r\n\r\n", 400),
    (GET + HOST + b"Transfer-Encoding: chunked\r\n\r\n", 400),
    (POST + b"Content-Length: 3\r\nCONTENT-LENGTH: 3\r\n\r\nabc", 400),
    (POST + b"Content-Length: +3\r\n\r\nabc", 400),
    (POST + b"Content-Length: 3\r\ntransfer-Encoding: chunked\r\n\r\nabc", 400),
    (POST + b"Content-Length: 4\r\n\r\nabc", 400),
    (POST + b"Content-Type: text/plain\r\nContent-Length: 1\r\n\r\n\xff", 400),
    (POST + b"Content-Length: 917505\r\n\r\n", 413),
    (POST + b"Content-Length: 99999999999999999999\r\n\r\n", 413),
    (POST + b"Expect: 200-ok\r\n\r\n", 417),
    (POST + b"X: " + b"a" * 8192 + b"\r\n\r\n", 431),
    (POST + b"X: v\r\n" * 100 + b"\r\n", 431),
]


def check_uploads(folder, wanted):
    """Only a host staging file may linger briefly after an HTTP response."""
    for attempt in range(41):
        found = set(folder.iterdir())
        if found == wanted:
            return
        extra = found - wanted
        if wanted - found or any(not re.fullmatch(r"\.kscript-[0-9]+-[0-9]+-[0-9]+\.tmp", p.name) for p in extra):
            break
        if attempt < 40:
            time.sleep(0.05)
    raise AssertionError({"found": sorted(p.name for p in found), "wanted": sorted(p.name for p in wanted)})


@contextmanager
def listening(command, cwd, *, socket_clock=False, drain=True):
    opts = {}
    if socket_clock:
        opts = dict(stdin=subprocess.PIPE, env=dict(os.environ, KSCRIPT_TEST_SOCKET_CLOCK="stdin"))
    with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **opts) as server:
        try:
            line = server.stderr.readline().strip()
            match = re.fullmatch(rb"LISTENING 127\.0\.0\.1:(\d+)", line)
            assert match, (line, server.communicate(timeout=8))
            if drain:
                server.said = reading(server.stderr)
            yield server, ("127.0.0.1", int(match[1]))
        finally:
            if server.poll() is None:
                server.kill()


def reading(log):
    """Reads what a server says while it runs: a full pipe stalls it. Gives a function
    for the last of it, to call when the server has ended. A caller that reads the
    pipe itself passes `drain=False`."""
    kept = bytearray()

    def read():
        for line in iter(log.readline, b""):
            kept.extend(line)
            del kept[:-4000]

    reader = threading.Thread(target=read, daemon=True)
    reader.start()

    def said():
        reader.join(5)
        return bytes(kept).decode(errors="replace")
    return said


def send(address, request, denied=False):
    with socket.create_connection(address, timeout=8) as client:
        if isinstance(request, tuple):
            for part in request:
                client.sendall(part)
                time.sleep(0.01)
        else:
            client.sendall(request)
        client.shutdown(socket.SHUT_WR)
        try:
            with client.makefile("rb") as response:
                return response.read()
        except ConnectionResetError:
            # Windows can reset the socket when a process exits with an error.
            if os.name != "nt" or not denied:
                raise
            return b""


def verify(data, status, expected=None, mime=b"text/plain; charset=utf-8", head_only=False, allow=None,
           components=False, location=None):
    head, separator, body = data.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    assert separator and lines[0].startswith(f"HTTP/1.1 {status} ".encode()), data[:300]
    # A KScript that keeps connections open says so instead. `send` ends its side, so the server still closes.
    assert b"Connection: close" in lines or b"Keep-Alive: timeout=3" in lines, head
    assert b"Cache-Control: no-store" in lines, head
    policy = b"default-src 'none'"
    if components:
        policy += b"; frame-src 'self'; frame-ancestors 'self'; form-action 'self'; base-uri 'none'"
    elif mime.startswith(b"text/html"):
        policy += b"; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    assert b"Content-Security-Policy: " + policy in lines, head
    assert b"X-Content-Type-Options: nosniff" in lines, head
    assert b"X-Frame-Options: " + (b"SAMEORIGIN" if components else b"DENY") in lines, head
    # With `no-referrer` a browser posts the forms of this site as `Origin: null`.
    assert b"Referrer-Policy: same-origin" in lines, head
    assert b"Cross-Origin-Resource-Policy: same-origin" in lines, head
    assert b"Cross-Origin-Opener-Policy: same-origin" in lines, head
    assert b"Permissions-Policy: camera=(), microphone=(), geolocation=()" in lines, head
    names = [line.partition(b":")[0].lower() for line in lines[1:]]
    assert len(names) == len(set(names)), head
    assert not {b"strict-transport-security", b"server", b"x-powered-by", b"access-control-allow-origin"}.intersection(names)
    assert [s[7:] for s in lines if s.startswith(b"Allow: ")] == ([allow] if allow else []), head
    assert [s[10:] for s in lines if s.startswith(b"Location: ")] == ([location] if location else []), head
    if status == 204:
        assert b"Content-Length" not in head and not body, head
        return
    assert b"Content-Type: " + mime in lines, head
    if expected is None:
        expected = lines[0][9:]
    assert f"Content-Length: {len(expected)}".encode() in lines, head
    assert body == (b"" if head_only else expected), data[:300]


def refuse(data):
    """The host answers for a program that fails first, and says nothing about it."""
    head, separator, body = data.partition(b"\r\n\r\n")
    assert separator and head.startswith(b"HTTP/1.1 500 ") and not body, data[:300]
    assert b"set-cookie:" not in head.lower(), head


def exchange(command, cwd, cases, error=None):
    with listening(command, cwd, drain=False) as (server, address):
        for request, status in cases:
            data = send(address, request, denied=bool(error))
            if error:
                assert not data, data
            else:
                verify(data, status, PAGE if status == 200 else None, b"text/html; charset=utf-8",
                       allow=b"GET, HEAD" if status == 405 else None)
        out, err = server.communicate(timeout=8)
        if error:
            assert server.returncode and error.encode() in out + err, (out, err)
        else:
            assert server.returncode == 0 and not err, (out, err)


def upgrades(command, cwd):
    """A program without a socket takes no `Upgrade`."""
    for protocol in (b"websocket", b"h2c"):
        head = GET + HOST + b"Upgrade: " + protocol + b"\r\nConnection: Upgrade\r\n\r\n"
        with listening(command, cwd, drain=False) as (server, address):
            assert send(address, head).startswith(b"HTTP/1.1 400 "), protocol
            server.communicate(timeout=8)


def persistent(command, cwd):
    with listening(command, cwd) as (server, address):
        verify(send(address, OK.replace(b"GET ", b"HEAD ")), 200, PAGE,
               b"text/html; charset=utf-8", head_only=True)
        verify(send(address, OK.replace(b"/ ", b"/echo ")), 405, allow=b"POST")
        body = "Joë ☀\r\n\r\n<script>untrusted</script>".encode()
        head = POST + f"Content-Length: {len(body)}\r\n\r\n".encode()
        verify(send(address, head + body), 200, body)
        # Split a multibyte code point, with initial payload next to the headers.
        verify(send(address, (head + body[:3], body[3:])), 200, body)
        limit = b"x" * 917504
        verify(send(address, POST + b"Content-Length: 917504\r\n\r\n" + limit), 200, limit)
        # Contents that are not text reach the program as bytes, not as text.
        verify(send(address, POST + b"Content-Length: 1\r\n\r\n\xff"), 200, b"")
        # A second request on the same connection is never dispatched.
        verify(send(address, head + body + OK), 200, body)
        for incomplete in [b"", GET]:
            assert not send(address, incomplete, denied=True)
        # The host answers a head that is not UTF-8. No program sees it.
        assert send(address, GET + b"Host: \xff\r\n\r\n", denied=True).startswith(b"HTTP/1.1 400 ")
        for _ in range(10):
            verify(send(address, OK.replace(b"/ ", b"/health ")), 200, b"ok")
        assert server.poll() is None


def api(command, cwd):
    with listening(command, cwd) as (server, address):
        target = b" /note?a=%20&b=2 HTTP/1.1\r\n" + HOST + b"X-Trace: demo\r\n"
        payload = b"Content-Length: 4\r\n\r\ntrue"
        verify(send(address, b"PUT" + target + payload), 201, b"true", b"application/json")
        verify(send(address, b"PATCH" + target + payload), 202, b"demo a=%20&b=2 true")
        verify(send(address, b"DELETE" + target + b"\r\n"), 204)
        verify(send(address, b"OPTIONS" + target + b"\r\n"), 200, b"ready")
        frames = send(address, OK.replace(b"/ ", b"/frames "))
        verify(frames, 200, b"frame", b"text/html; charset=utf-8", components=True)
        assert b"Set-Cookie:" not in frames
        # This program has no `http` in kscript.json: an answer has the strict
        # headers, and a challenge and a cookie still go with it.
        for route, own in ((b"/guest", False), (b"/unauthorized", True)):
            answer = send(address, OK.replace(b"/ ", route + b" "))
            verify(answer, 401)
            lines = answer.partition(b"\r\n\r\n")[0].split(b"\r\n")
            assert b"WWW-Authenticate: Bearer" in lines and (b"Retry-After: 5" in lines) == own, answer
        answer = send(address, OK.replace(b"/ ", b"/theme "))
        verify(answer, 200, b"kept")
        assert b"Set-Cookie: theme=dark; Path=/; Max-Age=60; Secure; SameSite=Strict; HttpOnly" in answer, answer
        # Neither an explicit body nor a session change should escape a 5xx.
        for route, status in [(b"/failure", 500), (b"/unavailable", 503)]:
            for method in (b"GET", b"HEAD"):
                request = method + b" " + route + b"?private=value HTTP/1.1\r\n" + HOST
                response = send(address, request + b"Authorization: Bearer fixture-secret\r\n\r\n")
                verify(response, status, head_only=method == b"HEAD")
                assert all(s not in response for s in (b"fixture-secret", b"private=value", b"Set-Cookie:", b"/app/main"))
        verify(send(address, OK.replace(b"/ ", b"/invalid-form ")), 422, b"<p>Enter a name</p>",
               b"text/html; charset=utf-8")
        for token, age in ((b"a" * 64, b"2592000"), (b"", b"0")):
            value = b"__Host-kscript=" + token + b"; Path=/; Max-Age=" + age + b"; Secure; HttpOnly; SameSite=Strict"
            request = b"POST /cookie HTTP/1.1\r\n" + HOST + b"Content-Length: %d\r\n\r\n" % len(value)
            response = send(address, request + value)
            assert response.count(b"Set-Cookie: ") == 1 and b"Set-Cookie: " + value + b"\r\n" in response
            assert b"frame-src" not in response
            for bad in [value + b"\r\nX-Test: data", value + b"; Domain=other", value.replace(b"HttpOnly", b""),
                        value.replace(b"Strict", b"None"), value.replace(b"__Host-", b""),
                        value.replace(age + b"; Secure", b"2592001; Secure"),
                        value.replace(age + b"; Secure", b"01; Secure")]:
                head = b"POST /cookie HTTP/1.1\r\n" + HOST + b"Content-Length: %d\r\n\r\n" % len(bad)
                refuse(send(address, head + bad))
        for route in [b"/invalid-type", b"/invalid-allow", b"/invalid-status", b"/invalid-frames",
                      b"/location-without-redirect"]:
            refuse(send(address, OK.replace(b"/ ", route + b" ")))
        verify(send(address, OK.replace(b"/ ", b"/next ")), 303, b"", location=b"/done?a=%20")
        # Only a path on this origin may follow Location.
        for index in range(13):
            hostile = b"/invalid-location?%d " % index
            refuse(send(address, OK.replace(b"/ ", hostile)))
        verify(send(address, b"OPTIONS" + target + b"\r\n"), 200, b"ready")
        assert server.poll() is None


def check(kscript, root):
    app = shutil.copytree(SOURCE, root / "app", ignore=shutil.ignore_patterns("kscript.libs.lock"))
    data = root / "data"
    data.mkdir()
    (data / "name.txt").write_text(NAME, encoding="utf-8")
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def cli(*args, error=None):
        p = subprocess.run([kscript, *args], cwd=app, capture_output=True, timeout=120)
        assert (p.returncode == 0) == (error is None), (args, p.stdout, p.stderr)
        doc = json.loads(p.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, doc
        else:
            return doc["result"]

    # The starter owns the manifest and lock that web.kscript runs against.
    for name in ("kscript.json", "kscript.lock"):
        shutil.copyfile(SOURCE / "_starter" / name, app / name)
    committed(kscript, app, "lock", "web.kscript")
    cli("check", "web.kscript", "--locked")
    for label in ("io", "html", "http", "web"):
        result = cli("lib", "get", f"--omit={label}")
        packages = ["html", "http", "io"] if label == "web" else [label]
        assert result["omitted"] == ["kscript/" + name for name in packages], result
        cli("check", "web.kscript", "--locked", error="KS_IMPORT")
    cli("lib", "get")
    # An application file may change under the lock. A locked dependency may not.
    card = app / "_components/hello-card.kscript"
    original = card.read_bytes()
    card.write_bytes(original + b"\n")
    cli("check", "web.kscript", "--locked")
    card.write_bytes(original)
    dependency = app / "kscript-html/src/index.kscript"
    original = dependency.read_bytes()
    dependency.write_bytes(original + b"\n")
    cli("check", "web.kscript", "--locked", error="KS_LOCK_DRIFT")
    dependency.write_bytes(original)

    exe = root / ("web.exe" if os.name == "nt" else "web")
    cli("build", "web.kscript", "--out", exe, "--locked")
    cli("run", "web.kscript", "--locked", error="KS_GRANT")
    cli("run", "web.kscript", "--listen", "0.0.0.0:0", "--locked", error="KS_GRANT")
    cli("run", "web.kscript", "--serve", "--listen", "0.0.0.0:0", "--locked", error="KS_GRANT")
    cli("run", "web.kscript", "--listen-public", "224.0.0.1:0", "--locked", error="KS_GRANT")
    listener = ["--listen", "127.0.0.1:0"]
    vm = [kscript, "run", "web.kscript"]
    for command, cwd, flags in ((vm, app, ["--locked"]), ([exe], root, [])):
        server = [*command, *listener]
        exchange([*server, *flags], cwd, [(OK, None)], error="KS_GRANT")
        granted = [*server, "--read", data, *flags]
        for case in CASES:
            exchange(granted, cwd, [case])
        upgrades(granted, cwd)
        exchange(granted, cwd, [(GET, None)], error="KS_STREAM")
        exchange(granted, cwd, [(GET + b"Host: \xff\r\n\r\n", None)], error="KS_UTF8")
        persistent([*server, "--read", data, "--serve", *flags], cwd)

    # The entry owns the request count. The imported graph must stay locked.
    entry = app / "web.kscript"
    single = b'if not handle(http.receive()) => throw HttpWrite "Could not send response"'
    assert single in entry.read_bytes()
    entry.write_bytes(entry.read_bytes().replace(single, b"for i in 0..3 { " + single + b" }"))
    exchange([*vm, *listener, "--read", data, "--locked"], app, [CASES[0], (b"bad\r\n\r\n", 400), CASES[1]])

    # A separate application consumes the public API without a file grant.
    (app / "api.test.kscript").write_text(r'''import "kscript/http" as http
let req = http.receive()
if req.path == "/frames" {
    assert(http.respond(req, http.ok, "frame", "text/html", components: true))
} else if req.path == "/unauthorized" {
    assert(http.respond(req, http.unauthorized, headers: {"Retry-After": "5"}))
} else if req.path == "/guest" {
    assert(http.respond(req, http.unauthorized))
} else if req.path == "/theme" {
    http.addCookie({name: "theme", value: "dark", maxAge: 60})
    assert(http.respond(req, http.ok, "kept"))
} else if req.path == "/failure" {
    let secret = req.headers->get("authorization")
    let cookie = "__Host-kscript=" + "a"->repeat(64) + "; Path=/; Max-Age=60; Secure; HttpOnly; SameSite=Strict"
    assert(http.respond(req, http.internalServerError, "<pre>/app/main {secret} {req.query}</pre>", "text/html", setCookie: cookie, components: true))
} else if req.path == "/unavailable" {
    assert(http.respond(req, http.serviceUnavailable, req.query, "application/json"))
} else if req.path == "/invalid-form" {
    assert(http.respond(req, http.unprocessableContent, "<p>Enter a name</p>", "text/html"))
} else if req.path == "/invalid-frames" {
    assert(http.respond(req, http.ok, components: true))
} else if req.path == "/cookie" {
    assert(http.respond(req, http.noContent, setCookie: req.body))
} else if req.path == "/invalid-type" {
    assert(http.respond(req, http.ok, "oops", req.query + "text/plain\r\nInjected: true"))
} else if req.path == "/invalid-allow" {
    assert(http.respond(req, http.methodNotAllowed, allow: "GET\r\nInjected: true"))
} else if req.path == "/next" {
    assert(http.respond(req, http.seeOther, location: "/done?a=%20"))
} else if req.path == "/invalid-location" {
    let hostile = ["", "//evil.example", "https://evil.example", "/\\evil", "/a\r\nX-Test: data", "/a%zz", "evil", "/" + "a"->repeat(2048), "/a b", "/..//evil.example", "/.//evil.example", "/a/../b", "/a//b"]
    assert(http.respond(req, http.seeOther, location: hostile[req.query->toInt()]))
} else if req.path == "/location-without-redirect" {
    assert(http.respond(req, http.ok, "ok", location: "/done"))
} else if req.path == "/invalid-status" {
    assert(http.respond(req, req.status + 799))
} else if req.method == "PUT" {
    assert(http.respond(req, http.created, req.body, "application/json"))
} else if req.method == "PATCH" {
    let trace = req.headers->get("x-trace")
    assert(http.respond(req, http.accepted, "{trace} {req.query} {req.body}"))
} else if req.method == "DELETE" {
    assert(http.respond(req, http.noContent))
} else {
    assert(req.method == "OPTIONS")
    assert(http.respond(req, http.ok, "ready"))
}
''', encoding="utf-8")
    cli("lock", "api.test.kscript")
    api_exe = root / ("api.exe" if os.name == "nt" else "api")
    cli("build", "api.test.kscript", "--out", api_exe, "--locked")
    api([kscript, "run", "api.test.kscript", "--serve", *listener, "--locked"], app)
    api([api_exe, "--serve", *listener], root)

    # The single-route helper and the developer command share the same
    # transport and checked response path as a full HTTP application.
    (app / "text.kscript").write_text(
        'import "kscript/http" as http\nhttp.serveText("/status", "ready")\n', encoding="utf-8")
    cli("lock", "text.kscript")
    text_exe = root / ("text.exe" if os.name == "nt" else "text")
    cli("build", "text.kscript", "--out", text_exe, "--locked")
    for command, cwd in (([kscript, "serve", "text.kscript", "--port", "0", "--locked"], app),
                         ([text_exe, "--serve", *listener], root)):
        with listening(command, cwd) as (_, address):
            def get(line):
                return send(address, line + b" HTTP/1.1\r\n" + HOST + b"\r\n")
            verify(get(b"GET /status?check=1"), 200, b"ready")
            verify(get(b"HEAD /status"), 200, b"ready", head_only=True)
            verify(get(b"GET /other"), 404)
            verify(get(b"POST /status"), 405, allow=b"GET, HEAD")
            verify(send(address, b"GET /status HTTP/1.1\r\n\r\n"), 400)

    def probe(source, *args, error=None):
        (app / "probe.test.kscript").write_text(source, encoding="utf-8")
        cli("lock", "probe.test.kscript")
        return cli("run", "probe.test.kscript", *args, "--locked", error=error)

    render = 'import "kscript/html" as html\necho html.render'
    output = probe(render + "('<p>{a} {b} {a}</p>', {a: '{b}', b: '<b>'})")
    assert output["output"] == "<p>{b} &lt;b&gt; {b}</p>", output
    for invalid in [
        '<span class="{a}">text</span>', '<span title="> {a}">text</span>',
        '<{a}>', '<script>{a}</script>', '<style>{a}</style>', '<!-- {a} -->',
        '{missing}', '{a + b}', '{a', 'a}', '{{a}}',
    ]:
        probe(render + f"('{invalid}', {{a: 'x'}})", error="KS_THROW")
    compose = 'import "kscript/html" as html\necho html.compose'
    limits = '<input minlength="{{@min}}" maxlength="{{@max}}">'
    output = probe(compose + f"('{limits}', {{min: '15', max: '128'}}, {{}})")
    assert output["output"] == '<input minlength="15" maxlength="128">'
    template = '<a href="{{@link}}" title="{{@name}}">{{name}}</a>{{>body}}'
    output = probe(compose + f"('{template}', " +
                   """{link: "/docs/?p=1&x=2#id", name: '<&"{{>body}}'}, {body: "<br>"})""")
    name = "&lt;&amp;&quot;{{&gt;body}}"
    assert output["output"] == f'<a href="/docs/?p=1&amp;x=2#id" title="{name}">{name}</a><br>', output
    for template, value in [
        ('<a href="{{@v}}">', 'javascript:alert(1)'),
        ('<img src="{{@v}}">', '//elsewhere'),
        ('<a title="{{@v}}" href="{{v}}">', 'http://example.invalid'),
        ('<a title="{{@v}}" href="{{@v}}">', 'http://example.invalid'),
        ('<a title="{{@v}}" href="{{>v}}">', 'text'),
        ('<input minlength="{{@v}}">', ''), ('<input minlength="{{@v}}">', '-1'),
        ('<input maxlength="{{@v}}">', '2147483648'),
        ('<input maxlength="{{@v}}">', '15" required="true'),
        ('<param value="{{@v}}">', 'unsafe'),
        ('<embed maxlength="{{@v}}">', '64'),
        ('<a onclick="{{@v}}">', 'alert(1)'),
        ('<a onclick="if (x > 0) {{v}}">', 'unsafe'),
        ('<a title="literal > {{v}}">', 'unsafe'),
        ('<a title="{{@v}}" onclick="{{@v}}">', 'unsafe'),
        ('<a title="{{@v}}"href="{{@v}}">', 'unsafe'),
        ('<a title="{{@v}}" style="{{@v}}">', 'unsafe'),
        ('<a href="{{@v}}">', 'https://'),
        ('<a href="{{@v}}">', 'https://name@other.invalid'),
        ('<script src="{{@v}}"></script>', 'https://other.invalid/code.js'),
        ('<link rel="stylesheet" href="{{@v}}">', 'https://other.invalid/style.css'),
        ('<base href="{{@v}}">', 'https://elsewhere.invalid'),
        ('<iframe src="{{@v}}"></iframe>', '/page'),
        ('<iframe srcdoc="{{@v}}"></iframe>', 'text'),
        ('<ScRiPt type="module">{{v}}</sCrIpT>', 'text'),
        ('<script/>{{v}}</script>', 'text'),
        ('<script/x>{{v}}</script>', 'text'),
        ('<style>body { color: {{v}} }</style>', 'red'),
        ('<svg><text>{{v}}</text></svg>', 'text'),
        ('<math>{{v}}</math>', 'text'),
        ('<!-- {{v}} -->', 'text'),
        ('<div {{v}}>text</div>', 'text'),
        ('<a href="{{v}}">', 'unsafe'), ('<a href="{{@v}}more">', 'unsafe'),
        ('{{>v}}', 'user text'), ('{{missing}}', ''), ('{{v', ''),
    ]:
        probe(compose + f"('{template}', {{v: '{value}'}}, {{}})", error="KS_THROW")
    for invalid in [
        """('<script>{{>v}}</script>', {}, {v: 'text'})""",
        """('<title>{{>v}}</title>', {}, {v: '<b>'})""",
        """('<a title="{{>v}}">', {}, {v: 'text'})""",
        """('{{v}}'->repeat(257), {v: 'text'}, {})""",
        """('<p>'->repeat(1025), {}, {})""",
        """('a'->repeat(65537), {}, {})""",
    ]:
        probe(compose + invalid, error="KS_THROW")
    for script, code in [
        ('import "./_components/hello-card.kscript" as card\necho card.render(42)', "KS_TYPE"),
        ('import "kscript/http" as http\necho http.Method.POTS', "KS_ENUM"),
        ('import "kscript/http" as http\nlet code: http.StatusCode = 600', "KS_REFINEMENT"),
        ('import "kscript/http" as http\nlet req: http.Request = {method: "GET"}', "KS_FIELD"),
        ('echo hostRead("name.txt")', "KS_CALL"),
        ('echo hostReceiveBytes(3)', "KS_CALL"),
        ('echo hostByteLength("hello")', "KS_CALL"),
    ]:
        (app / "probe.test.kscript").write_text(script, encoding="utf-8")
        cli("lock", "probe.test.kscript", error=code)

    io = 'import "kscript/io" as io\n'
    copy = io + 'assert(io.writeText("copy.txt", io.readText("name.txt")))'
    probe(copy, "--read", data, error="KS_GRANT")
    assert not (data / "copy.txt").exists()
    probe(copy, "--read", data, "--write", data)
    assert (data / "copy.txt").read_bytes() == NAME.encode()
    probe(copy, "--read", data, "--write", data, error="KS_EXISTS")
    probe(io + 'echo io.readText("../app/web.kscript")', "--read", data, error="KS_GRANT")
    print(f"Passed {len(CASES)} one-shot HTTP cases, persistent page and API tests on both backends, grants, locks and components")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
