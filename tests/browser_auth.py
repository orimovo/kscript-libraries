"""Exercise the browser example and private sender on locked VM and standalone.

Add --browser to sign up, in and out with Chromium (see browser_sign_in.js). It
needs Node with Playwright on its module path, and openssl for a disposable
certificate. CHROMIUM_EXECUTABLE_PATH selects a browser.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlencode

from letters import interface
from web import listening, send, verify


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/browser-auth"
HOST = "accounts.example.test"
ORIGIN = "https://" + HOST
NAME = "__Host-kscript"
POLICY = "; Path=/; Max-Age={}; Secure; HttpOnly; SameSite=Lax"
CLEAR = NAME + "=" + POLICY.format(0)
SECRET = re.compile("[a-f0-9]{64}")
PASSWORD = "fixture passphrase only!"
CHANGED = "changed passphrase only!"
RESET = "recovered passphrase only!"


def digest(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def programs(cli, work, name, source, libraries, delegated, modules=(), listening="", http=None):
    work.mkdir()
    for module in modules:
        shutil.copy(EXAMPLE / module, work)
    deps = {}
    for lib in libraries.split():
        package = "kscript-" + lib
        shutil.copytree(ROOT / "libraries" / package, work / package)
        deps["kscript/" + lib] = {"path": package, **({"listen": True} if lib in listening.split() else {})}
    manifest = work / "kscript.json"
    (work / "main.kscript").write_text(source, encoding="utf-8")
    exe = work / (name + (".exe" if os.name == "nt" else ""))

    def run(*args, denied=False):
        result = subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=60)
        if denied:
            assert result.returncode and b"KS_GRANT" in result.stdout + result.stderr
        else:
            assert result.returncode == 0, result.stdout + result.stderr

    def write():
        manifest.write_text(json.dumps({"schemaVersion": 1, "dependencies": deps, **({"http": http} if http else {})}), encoding="utf-8")

    for lib in delegated.split():
        write()
        run("lock", "main.kscript", denied=True)
        deps["kscript/" + lib]["service"] = True
    write()
    run("lock", "main.kscript")
    run("check", "main.kscript", "--locked")
    run("build", "main.kscript", "--out", exe, "--locked")
    return ([cli, "run", "main.kscript"], [exe])


def configure(provider, private, settings):
    private.mkdir(mode=0o700, exist_ok=True)
    exe = private / provider.name
    if not exe.exists():
        shutil.copy2(provider, exe)
    path = private / "kscript-services.json"
    path.touch(mode=0o600)
    path.write_text(json.dumps(settings), encoding="utf-8")
    return exe


def sender(cli, provider, root, receiver):
    # Use the tested mail protocol against a private loopback fake. The web
    # app has neither this --read grant nor the mail-only provider.
    work = root / "sender"
    source = (EXAMPLE / "deliver.kscript").read_text(encoding="utf-8")
    commands = programs(cli, work, "deliver", source, "mail service terminal io", "mail")
    origin = f"http://127.0.0.1:{receiver.server_port}"
    service = configure(provider, root / "sender-provider", {"mail": {
        "default": "accounts", "from": {"email": "accounts@example.test"},
        "mailers": {"accounts": {"transport": "sendgrid", "origin": origin, "key": receiver.key}}}})
    private = root / "claimed"
    private.mkdir(mode=0o700)

    def deliver(index, path):
        message = json.loads(path.read_text(encoding="utf-8"))
        assert message["expiresAt"] > time.time() * 1000
        claimed = path.rename(private / "message.json")
        cmd = commands[index]
        flags = ["--locked"] if not index else []

        def run(args):
            result = subprocess.run([*cmd, *args, *flags], cwd=work, capture_output=True, timeout=15)
            output = result.stdout + result.stderr
            assert receiver.key.encode() not in output and message["code"].encode() not in output
            return result.returncode, output

        for insufficient in (["--service", service], ["--read", private]):
            status, output = run(insufficient)
            assert status and b"KS_GRANT" in output and not receiver.received
        status, output = run(["--service", service, "--read", private])
        assert status == 0, output
        (route, mime, authorized, payload), = receiver.received
        assert route == "/v3/mail/send" and mime == "application/json" and authorized
        assert payload["personalizations"] == [{"to": [{"email": message["address"]}]}]
        assert payload["content"][0]["type"] == "text/plain"
        assert message["code"] in payload["content"][0]["value"]
        receiver.received.clear()
        claimed.unlink()

    return deliver


@contextmanager
def tls_front(host, address, folder):
    """The applications only answer their HTTPS origin, so put TLS in front of one."""
    key, cert = folder / "key.pem", folder / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                    "-subj", "/CN=" + host, "-keyout", key, "-out", cert], check=True, capture_output=True, timeout=30)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    listener = socket.create_server(("127.0.0.1", 0))

    def pump(source, target):
        try:
            while data := source.recv(65536):
                target.sendall(data)
        except OSError:
            pass

    def relay(plain):
        try:
            with context.wrap_socket(plain, server_side=True) as client, socket.create_connection(address, timeout=20) as server:
                threading.Thread(target=pump, args=(client, server), daemon=True).start()
                pump(server, client)
        except OSError:
            pass

    def accept():
        while True:
            try:
                plain, _ = listener.accept()
            except OSError:
                return
            plain.settimeout(20)
            threading.Thread(target=relay, args=(plain,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    try:
        yield listener.getsockname()[1]
    finally:
        listener.close()


def sign_in_with_chromium(host, address, folder, path):
    with tls_front(host, address, folder) as port:
        config = dict(origin="https://" + host, host=host, port=port, path=path, password=PASSWORD)
        subprocess.run(["node", ROOT / "tests/browser_sign_in.js"], input=json.dumps(config).encode(), timeout=120, check=True)


def exercise(cli, provider, root, receiver, browser=False):
    deliver = sender(cli, provider, root, receiver)
    work = root / "accounts"
    source = (EXAMPLE / "main.kscript").read_text(encoding="utf-8")
    # A JSON body reaches the same proof and origin checks as a form.
    routed = '    post("/private", privatePage)\n'
    assert source.count(routed) == 1
    source = source.replace(routed, routed + '    post("/json", jsonPage)\n    get("/strict", strictHome)\n    post("/strict-login", strictLogin)\n    post("/strict-rotate", strictRotate)\n'
                                             + "".join(f'    {method}("/{guard}", passed)->use(auth.{guard})\n' for guard in ("member", "visitor")
                                                       for method in ("get", "post", "delete"))
                                             + '    get("/enter", enter)->use(auth.guest, to: home)\n    group("/mine", use: auth.member, to: enter) { get("/page", mine) }\n').replace("routes {\n", """interface Proof { csrf: string }
fn strictHome(request: http.Request): web.Response {
    let view = auth.browser(request, origin, sameSite: http.SameSite.Strict)
    return cookied(routes.text("ok"), view.setCookie)
}
fn strictLogin(request: http.Request): web.Response {
    let input = submit(request, [proofRule(), addressRule(), passwordRule()], true)
    if not input.ok => return reply(input.status)
    let csrf: string = input.values.csrf
    return issued(auth.browserLogin(request, origin, csrf, input.values.address, input.values.password, sameSite: http.SameSite.Strict))
}
fn strictRotate(request: http.Request): web.Response {
    let input = submit(request, [proofRule()], false)
    if not input.ok => return reply(input.status)
    let csrf: string = input.values.csrf
    return issued(auth.browserRotate(request, origin, csrf, sameSite: http.SameSite.Strict))
}
fn passed(): string => "passed"
fn enter(): string => "enter"
fn mine(user: auth.User): string => "mine {user.id}"
fn jsonPage(request: http.Request, input: Proof): web.Response {
    let identity = auth.browserPost(request, origin, input.csrf)
    return identity->isSignedIn() ? routes.text("Private page") : reply(http.forbidden)
}

routes {
""")
    commands = programs(cli, work, "accounts", source, "auth service web query router http html middleware policy json routes",
                        "auth", modules=["forms.kscript"], listening="routes", http={"referrerPolicy": ["same-origin"]})
    private = root / "provider"
    outbox = root / "outbox"
    outbox.mkdir(mode=0o700)
    database = root / "accounts.sqlite"
    config = {"identity": str(database), "recoveryOutbox": str(outbox),
              "authThrottle": {"maxAttempts": 2, "windowSeconds": 600}}
    service = configure(provider, private, config)
    grants = ["--service", service, "--listen", "127.0.0.1:0", "--serve", "--workers", "2"]

    def db(query, *args):
        with closing(sqlite3.connect(database)) as connection:
            result = connection.execute(query, args).fetchall()
            connection.commit()
            return result

    def request(path="/", cookie=None, fields=None, expected=200, **headers):
        default = {"Host": HOST}
        if fields is not None:
            default.update({"Content-Type": "application/x-www-form-urlencoded",
                            "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"})
        if cookie is not None:
            default["Cookie"] = cookie
        default.update(headers)
        client = http.client.HTTPConnection(*address, timeout=18)
        client.request("GET" if fields is None else "POST", path,
                       None if fields is None else urlencode(fields),
                       {k: v for k, v in default.items() if v is not None})
        reply = client.getresponse()
        text = reply.read().decode()
        client.close()
        allowed = expected if isinstance(expected, tuple) else (expected,)
        assert reply.status in allowed, (path, expected, reply.status)
        assert reply.getheader("Cache-Control") == "no-store"
        assert reply.getheader("X-Frame-Options") == "DENY"
        # Without this a real browser posts `Origin: null` and is refused.
        holds = "<form" in text
        assert reply.getheader("Referrer-Policy") == ("same-origin" if holds else "no-referrer")
        if reply.getheader("Content-Type").startswith("text/html"):
            assert "form-action 'self'" in reply.getheader("Content-Security-Policy")
        assert not any(value in text for value in [PASSWORD, CHANGED, RESET])
        cookies = reply.headers.get_all("Set-Cookie", [])
        assert len(cookies) <= 1
        if reply.status >= 400:
            assert not cookies or (path == "/" and cookies == [CLEAR])
        return text, cookies[0] if cookies else ""

    def post_json(session, expected, **headers):
        cookie, csrf = session
        default = {"Host": HOST, "Content-Type": "application/json", "Origin": ORIGIN,
                   "Sec-Fetch-Site": "same-origin", "Cookie": cookie, **headers}
        client = http.client.HTTPConnection(*address, timeout=18)
        client.request("POST", "/json", json.dumps({"csrf": csrf}),
                       {k: v for k, v in default.items() if v is not None})
        reply = client.getresponse()
        reply.read()
        client.close()
        assert reply.status == expected, (expected, reply.status, headers)

    def guarded(member, visitor, cookie=None, method="GET", **headers):
        """Which of the two ready guards lets a request through."""
        fields = {"Host": HOST, **({"Cookie": cookie} if cookie is not None else {}), **headers}
        for guard, passes in (("member", member), ("visitor", visitor)):
            client = http.client.HTTPConnection(*address, timeout=18)
            client.request(method, "/" + guard, None, {name: value for name, value in fields.items() if value is not None})
            reply = client.getresponse()
            body = reply.read()
            client.close()
            assert reply.status == (200 if passes else 403), (guard, method, headers, reply.status)
            assert not reply.headers.get_all("Set-Cookie") and (body == b"passed") == (passes and method != "HEAD"), (guard, body)

    def pages(guest, signed, key):
        """Where a browser ends up when a page needs somebody who is signed in, or nobody."""
        def visit(path, cookie, **headers):
            steps, site = [], headers.pop("site", "none")
            for _ in range(4):
                fields = {"Host": HOST, "Accept": "text/html", "Sec-Fetch-Site": site, "Sec-Fetch-Dest": "document", **headers}
                client = http.client.HTTPConnection(*address, timeout=18)
                client.request("GET", path, None, fields if cookie is None else {**fields, "Cookie": cookie})
                reply = client.getresponse()
                body = reply.read().decode()
                client.close()
                again = re.search('content="0;url=([^"]+)"', body)
                if reply.status == 303:
                    path = reply.getheader("Location")
                elif again:
                    path, site = again[1], "same-origin"
                else:
                    return reply.status, body.rstrip("0123456789"), steps
                steps.append(path)
            raise AssertionError(steps)

        asked = "/enter?next=%2Fmine%2Fpage"
        for cookie in (None, guest[0], NAME + "=" + "e" * 64):
            assert visit("/mine/page", cookie) == (200, "enter", [asked])
            assert visit("/mine/page", cookie, site="cross-site") == (200, "enter", ["/mine/page", asked])
        assert visit("/mine/page", signed[0]) == (200, "mine ", [])
        assert visit(asked, signed[0]) == (200, "mine ", ["/mine/page"])
        # A signed-in person who follows a link in webmail.
        assert visit("/mine/page", signed[0], site="cross-site") == (200, "mine ", ["/mine/page"])
        assert visit(asked, signed[0], site="same-site") == (200, "mine ", [asked, "/mine/page"])
        assert visit("/mine/page", None, **key) == (200, "mine ", [])
        bad = visit("/mine/page", None, Authorization="Bearer bad", Accept="*/*")
        assert bad == (401, "401 Unauthorized", []), bad

    def ready_guards(guest, signed, account_id):
        ours = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
        key = {"Authorization": "Bearer " + "b" * 64}
        ended = NAME + "=" + "e" * 64
        db("INSERT INTO sessions VALUES(?,?,?)", digest("b" * 64), account_id, time.time() + 600)
        before = db("SELECT count(*) FROM browsers")
        # Signed in by cookie or by token, a visitor with neither, or with a session that ended.
        guarded(True, False, signed[0])
        guarded(True, False, "theme=light; " + signed[0], method="HEAD")
        guarded(True, False, **key)
        # A token is never sent by itself, so it needs no origin.
        guarded(True, False, **key, **{"Sec-Fetch-Site": "cross-site", "Origin": "https://elsewhere.test"})
        guarded(False, True)
        guarded(False, True, guest[0])
        guarded(False, True, ended)
        # Never both kinds of sign-in at once, and a bad token is not a visitor.
        for cookie in (signed[0], guest[0], ended):
            guarded(False, False, cookie, **key)
            guarded(False, False, cookie, Authorization="Bearer bad")
        for bad in ("Bearer " + "c" * 64, "Bearer bad", "Basic YTpi", ""):
            guarded(False, False, Authorization=bad)
        for bad in ("", NAME, NAME + "=", NAME + "=bad", signed[0] + "; " + guest[0], signed[0] + "; " + signed[0], signed[0].lower()):
            guarded(False, False, bad)
        # A read from another site proves nothing: the browser may have left the cookie out.
        for site in ("cross-site", "same-site", "odd"):
            for cookie in (signed[0], guest[0], None):
                guarded(False, False, cookie, **{"Sec-Fetch-Site": site})
        guarded(True, False, signed[0], **{"Sec-Fetch-Site": "none"})
        guarded(False, False, signed[0], Origin="https://elsewhere.test")
        # A write with a cookie must name this site as its origin. Without one it must not name another.
        for method in ("POST", "DELETE"):
            guarded(True, False, signed[0], method=method, **ours)
            guarded(True, False, method=method, **key)
            guarded(False, True, method=method, **ours)
            guarded(False, True, method=method)
            for origin in ({}, {"Origin": "null"}, {"Origin": ORIGIN + ".bad"}, {"Origin": ORIGIN.replace("https", "http")},
                           {"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"}, {"Origin": ORIGIN, "Sec-Fetch-Site": "same-site"},
                           {"Origin": ORIGIN, "Sec-Fetch-Site": "none"}, {"Origin": ORIGIN, "Host": "bad.example.test"}):
                guarded(False, False, signed[0], method=method, **origin)
                if origin:
                    guarded(False, False, method=method, **origin)
        pages(guest, signed, key)
        # Looking never starts a session or ends one.
        assert db("SELECT count(*) FROM browsers") == before
        assert post("/private", signed)[0] == "Private page"
        db("DELETE FROM sessions")
        guarded(False, False, **key)

    def token(cookie):
        return cookie.split("=", 1)[1]

    def issued(value, ttl):
        head = value.split(";")[0]
        assert head.startswith(NAME + "=") and SECRET.fullmatch(token(head))
        assert value == head + POLICY.format(ttl)
        return head

    def form(cookie=None):
        body, header = request(cookie=cookie)
        if cookie is None:
            cookie = issued(header, 900)
            assert "<h1>Sign in</h1>" in body and 'minlength="15" maxlength="1024"' in body
        else:
            assert not header and "<h1>Signed in</h1>" in body
        proofs = re.findall(r'name="csrf" value="([a-f0-9]{64})"', body)
        assert len(proofs) == body.count('<form method="post"') == 4
        csrf, = set(proofs)
        assert token(cookie) not in body and digest(token(cookie)) not in body
        return cookie, csrf

    def post(path, session, expected=200, **fields):
        cookie, csrf = session
        return request(path, cookie, dict(csrf=csrf, **fields), expected)

    def login(session, account):
        body, header = post("/login", session, **account)
        signed = issued(header, 3600)
        assert signed != session[0] and token(signed) not in body
        assert request(cookie=session[0], expected=403)[1] == CLEAR
        signed = form(signed)
        assert signed[1] != session[1]
        return signed

    def fetch_message():
        path, = outbox.glob("ks-reset-*.json")
        if os.name == "posix":
            assert path.stat().st_mode & 0o777 == 0o600
        message = json.loads(path.read_text(encoding="utf-8"))
        code = message["code"]
        assert SECRET.fullmatch(code) and path.name == f"ks-reset-{digest(code)}.json"
        assert message["kind"] == "password-reset-v1" and message["address"] == user["address"]
        assert time.time() * 1000 < message["expiresAt"] <= (time.time() + 901) * 1000
        assert db("SELECT digest,expires_at * 1000 FROM password_resets") == [(digest(code), message["expiresAt"])]
        assert all(code.encode() not in p.read_bytes() for p in root.glob("accounts.sqlite*"))
        return code

    for index, command in enumerate(commands):
        flags = ["--locked"] if not index else []
        denied = subprocess.run([*command, "--service", service, *flags], cwd=work, capture_output=True, timeout=10)
        assert denied.returncode and b"KS_GRANT" in denied.stdout + denied.stderr, denied
        user = {"address": f"Jo{index}@example.test", "password": PASSWORD}
        with listening([*command, *grants, *flags], work) as (server, address):
            duplicate = b"GET / HTTP/1.1\r\nHost: accounts.example.test\r\nCookie: a=1\r\nCOOKIE: a=2\r\n\r\n"
            verify(send(address, duplicate), 400)
            request(expected=403, Host="wrong.test")
            guest = form()
            other = form()
            assert guest != other
            sessions = db("SELECT count(*) FROM browsers")
            request("/private", expected=405)
            request("/missing", expected=404)
            assert db("SELECT count(*) FROM browsers") == sessions
            assert not request(cookie="theme=light; " + guest[0])[1]
            request(cookie=guest[0], expected=403, Authorization="Bearer bad")
            for invalid in ("", NAME, NAME + "=", NAME + "=bad", guest[0] + "; " + other[0],
                            guest[0] + "; " + guest[0], guest[0].lower(), NAME + "=" + "e" * 64):
                request(cookie=invalid, expected=403)
            for headers in ({"Origin": None}, {"Origin": "null"}, {"Origin": ORIGIN + ".bad"},
                            {"Host": "bad.example.test"}, {"Sec-Fetch-Site": "cross-site"},
                            {"Sec-Fetch-Site": "same-site"}):
                request("/register", guest[0], dict(user, csrf=guest[1]), 403, **headers)
            request("/register", None, dict(user, csrf=guest[1]), 403)
            request("/register", guest[0], user, 422)
            request("/register", guest[0], dict(user, csrf=other[1]), 403)
            post("/private", guest, 403)
            post("/password", guest, 403, current=PASSWORD, password=CHANGED)
            post("/login", guest, 422, **dict(user, owner="other"))
            post("/rotate", guest, 403)
            post("/logout", guest, 403)
            before = db("SELECT count(*) FROM auth_attempts")
            first = post("/register", guest, 202, **user)
            assert post("/register", guest, 202, **dict(user, password=CHANGED)) == first
            assert post("/register", other, 202, **user) == first
            # Failed CSRF and cross-origin attempts must never use the budget.
            post("/login", (guest[0], other[1]), 403, **user)
            request("/login", guest[0], dict(user, csrf=guest[1]), 403, Origin="https://elsewhere.test")
            assert db("SELECT count(*) FROM auth_attempts") == [(before[0][0] + 2,)]
            post("/login", guest, 403, **dict(user, password=CHANGED))
            signed = login(guest, user)
            post("/register", signed, 403, **user)
            post("/login", signed, 403, **user)
            post("/recover", signed, 403, address=user["address"])
            assert post("/private", signed)[0] == "Private page"
            # A Lax cookie still refuses every cross-site write, even with a
            # valid proof, and a cross-site navigation changes nothing.
            foreign = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
            state = "SELECT * FROM browsers ORDER BY digest", "SELECT * FROM users ORDER BY id"
            before = [db(query) for query in state]
            for path, fields in (("/register", user), ("/login", user), ("/recover", {"address": user["address"]}),
                                 ("/reset", {"code": "0" * 64, "password": RESET}), ("/rotate", {}), ("/logout", {}),
                                 ("/password", {"current": PASSWORD, "password": CHANGED}), ("/private", {})):
                request(path, signed[0], dict(fields, csrf=signed[1]), 403, **foreign)
                request(path, signed[0], expected=405, **{"Sec-Fetch-Site": "cross-site"})
            assert not request(cookie=signed[0], expected=403, **{"Sec-Fetch-Site": "cross-site"})[1]
            assert [db(query) for query in state] == before
            post_json(signed, 200)
            post_json((signed[0], other[1]), 403)
            for headers in ({"Origin": None}, {"Origin": "https://elsewhere.test"},
                            {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
                post_json(signed, 403, **headers)
            request("/private", signed[0], [("csrf", signed[1])] * 2, 400)
            post("/private", signed, 422, address=user["address"])
            for path in ("/private", "/rotate", "/logout"):
                post(path, (signed[0], other[1]), 403)
                request(path, signed[0], {"csrf": signed[1]}, 403, Origin="https://elsewhere.test")
            before = db("SELECT expires_at FROM browsers WHERE digest=?", digest(token(signed[0])))
            assert len(before) == 1
            rotated = post("/rotate", signed)[1]
            age = int(rotated.split("Max-Age=")[1].split(";")[0])
            assert 0 < age <= 3600
            updated = form(issued(rotated, age))
            assert signed[0] != updated[0] and signed[1] != updated[1]
            assert db("SELECT expires_at FROM browsers WHERE digest=?", digest(token(updated[0]))) == before
            post("/private", signed, 403)
            post("/private", (updated[0], signed[1]), 403)
            assert post("/logout", updated)[1] == CLEAR
            post("/private", updated, 403)
            guarded(False, True, updated[0])
            second = login(other, user)
            db("UPDATE browsers SET expires_at=0 WHERE digest=?", digest(token(second[0])))
            request(cookie=second[0], expected=403)
            post("/rotate", second, 403)
            one = login(form(), user)
            two = login(form(), user)
            account_id, = db("SELECT id FROM users WHERE address=?", user["address"])[0]
            ready_guards(form(), one, account_id)
            db("INSERT INTO sessions VALUES(?,?,?)", digest("a" * 64), account_id, time.time() + 600)
            recover = form()
            missing = post("/recover", recover, 202, address="unknown@example.test")
            assert not list(outbox.iterdir())
            got = post("/recover", recover, 202, address=user["address"].lower())
            assert got == missing and not SECRET.search(str(got))
            code = fetch_message()
            assert post("/recover", recover, 202, address=user["address"]) == got
            assert fetch_message() == code
            post("/password", one, 403, current=RESET, password=CHANGED)
            assert post("/password", one, current=PASSWORD, password=CHANGED)[1] == CLEAR
            for stale in (one, two):
                post("/private", stale, 403)
            assert not db("SELECT * FROM sessions") and not list(outbox.iterdir())
            post("/reset", recover, 403, code=code, password=RESET)
            post("/login", form(), 403, **user)
            changed = login(form(), dict(user, password=CHANGED))
            # Share the password budget across guests and signed-in password
            # changes. Keep active sessions and recovery usable under throttle.
            unknown = dict(user, address=f"nobody{index}@example.test")
            rejected = post("/login", recover, 403, **unknown)
            assert post("/login", form(), 403, **unknown) == rejected
            assert post("/login", recover, 403, **unknown) == rejected
            assert post("/login", recover, 403, **dict(user, address=user["address"].lower())) == rejected
            post("/password", changed, 403, current=PASSWORD, password=RESET)
            assert post("/login", form(), 403, **dict(user, password=CHANGED)) == rejected
            post("/password", changed, 403, current=CHANGED, password=RESET)
            assert post("/private", changed)[0] == "Private page"
            post("/recover", recover, 202, address=user["address"])
            expired = fetch_message()
            db("UPDATE password_resets SET expires_at=0")
            post("/reset", recover, 403, code=expired, password=RESET)
            post("/recover", recover, 202, address=user["address"])
            code = fetch_message()
            assert code != expired
            post("/reset", recover, 403, code=digest(code), password=RESET)
            post("/reset", recover, 403, code="x" * 64, password=RESET)
            post("/reset", recover, 422, code=code, password="weak")
            post("/reset", changed, 403, code=code, password=RESET)
            post("/reset", (recover[0], changed[1]), 403, code=code, password=RESET)
            db("INSERT INTO sessions VALUES(?,?,?)", digest("a" * 64), account_id, time.time() + 600)
            deliver(index, next(outbox.glob("ks-reset-*.json")))
            contender = form()

            def claim(session):
                return post("/reset", session, (200, 403), code=code, password=RESET)[1]
            with ThreadPoolExecutor(2) as pool:
                assert sorted(pool.map(claim, [recover, contender])) == ["", CLEAR]
            assert not list(outbox.iterdir()) and not db("SELECT * FROM password_resets")
            assert not db("SELECT * FROM sessions")
            post("/reset", form(), 403, code=code, password=CHANGED)
            post("/private", changed, 403)
            post("/login", form(), 403, **dict(user, password=CHANGED))
            if index:
                # Another account's password changes must leave the first
                # session usable, including across a runtime restart.
                assert post("/private", current)[0] == "Private page"
            # The parameter holds every cookie it issues to Strict.
            strict = request("/strict")[1]
            assert strict.endswith("SameSite=Strict")
            guest = form()
            body, header = post("/strict-login", guest, **dict(user, password=RESET))
            assert header.endswith("SameSite=Strict")
            signed = form(header.split(";")[0])
            assert post("/strict-rotate", signed)[1].endswith("SameSite=Strict")
            current = login(form(), dict(user, password=RESET))
            assert post("/private", current)[0] == "Private page"
            if browser:
                sign_in_with_chromium(HOST, address, private, "/")
        output, errors = server.communicate()
        assert not SECRET.search((output + errors).decode()) and PASSWORD.encode() not in output + errors


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("service", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, interface(secrets.token_urlsafe(32)) as receiver:
        exercise(args.kscript.resolve(strict=True), args.service.resolve(strict=True), Path(tmp).resolve(), receiver, args.browser)
    print("Locked VM and standalone browser sign-up, throttle, CSRF, rotation, expiry, revocation and recovery passed")
