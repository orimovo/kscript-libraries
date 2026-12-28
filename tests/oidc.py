"""Exercise sessions, forms and signed messages on locked VM and standalone.

The identity provider is a loopback fake. Its ES256 key is made per run with
openssl, and no real account, secret or host is used."""

import argparse
import base64
from contextlib import closing
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from browser_auth import configure, programs
from web import listening


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/oidc-site"
HOST = "site.example.test"
ORIGIN = "https://" + HOST
CLIENT, SECRET = "site", "fixture client secret"
HEX = re.compile("[a-f0-9]{64}")
PURGED = "https://schemas.openid.net/secevent/risc/event-type/account-purged"


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Signer:
    def __init__(self, work):
        self.key = work / "idp.pem"
        subprocess.run(["openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", self.key],
                       check=True, capture_output=True)
        der = subprocess.run(["openssl", "ec", "-in", self.key, "-pubout", "-outform", "DER"],
                             check=True, capture_output=True).stdout
        point = der[-65:]
        assert point[0] == 4
        self.jwk = {"kty": "EC", "crv": "P-256", "use": "sig", "alg": "ES256", "kid": "one",
                    "x": encode(point[1:33]), "y": encode(point[33:])}

    def token(self, typ, claims):
        head = {"alg": "ES256", "kid": "one", "typ": typ}
        signed = ".".join(encode(json.dumps(part).encode()) for part in (head, claims))
        der = subprocess.run(["openssl", "dgst", "-sha256", "-sign", self.key], input=signed.encode(),
                             check=True, capture_output=True).stdout
        # SEQUENCE { INTEGER r, INTEGER s } to the fixed 64-byte JWS form.
        assert der[0] == 0x30
        offset, parts = 2 if der[1] < 0x80 else 3, []
        for _ in range(2):
            assert der[offset] == 2
            length = der[offset + 1]
            number = der[offset + 2:offset + 2 + length].lstrip(b"\0")
            parts.append(number.rjust(32, b"\0"))
            offset += 2 + length
        return signed + "." + encode(b"".join(parts))


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        issuer = self.server.issuer
        if self.path == "/.well-known/openid-configuration":
            self.answer(200, {"issuer": issuer, "authorization_endpoint": issuer + "/authorize",
                              "token_endpoint": issuer + "/token", "jwks_uri": issuer + "/keys",
                              "end_session_endpoint": issuer + "/logout"})
        elif self.path == "/keys":
            self.answer(200, {"keys": [self.server.signer.jwk]})
        else:
            self.answer(404, {})

    def do_POST(self):
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        expected = "Basic " + base64.b64encode(f"{CLIENT}:{SECRET.replace(' ', '+')}".encode()).decode()
        grant = self.server.codes.pop(form.get("code", [""])[0], None)
        if (self.path != "/token" or self.headers["Authorization"] != expected or grant is None
                or encode(hashlib.sha256(form["code_verifier"][0].encode()).digest()) != grant["challenge"]):
            return self.answer(400, {"error": "invalid_grant"})
        now = int(time.time())
        claims = {"iss": self.server.issuer, "aud": CLIENT, "sub": "player-2", "name": "Ada",
                  "email": "ada@example.test", "nonce": grant["nonce"], "iat": now, "exp": now + 300,
                  **grant["claims"]}
        self.answer(200, {"id_token": self.server.signer.token("JWT", claims)})


def exercise(cli, provider, root):
    idp = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    idp.issuer = f"http://127.0.0.1:{idp.server_port}"
    idp.signer = Signer(root)
    idp.codes = {}
    threading.Thread(target=idp.serve_forever, daemon=True).start()

    source = (EXAMPLE / "main.kscript").read_text(encoding="utf-8")
    # A handler that only asks for the account, for what `provide` gives a write.
    assert source.count("routes {\n") == 1
    source = source.replace("routes {\n", """fn me(user: oidc.Account): web.Response => routes.text(user.subject)
fn claimed(request: http.Request): web.Response => routes.text((oidc.claims(request) ?? {})->toJson())
fn why(request: http.Request): web.Response => routes.text("{oidc.finish(request, http.SameSite.Lax).reason ?? oidc.Reason.unavailable}")
fn hinted(request: http.Request): web.Response => routes.text(oidc.begin(request, loginHint: "ada@site.test", locales: "da")?.location ?? "")

routes {
    get("/me", me)
    post("/me", me)
    get("/claims", claimed)
    get("/why", why)
    get("/hinted", hinted)
""")
    commands = programs(cli, root / "site", "site", source,
                        "oidc service web query router http html middleware policy json routes shared component view",
                        "shared oidc", listening="routes")
    settings = {"identity": str(root / "accounts.sqlite"), "shared": {"path": str(root / "shared.sqlite")}, "oidc": {
        "issuer": idp.issuer, "clientId": CLIENT, "clientSecret": SECRET,
        "redirectUri": ORIGIN + "/auth/callback", "postLogoutRedirectUri": ORIGIN + "/", "claims": ["picture"]}}
    service = configure(provider, root / "provider", settings)
    # A first launch of a fresh copy can be slow enough to miss the request
    # deadline. This one also creates the provider's tables.
    subprocess.run([service], input=b"", check=True, capture_output=True, timeout=60)
    grants = ["--service", service, "--listen", "127.0.0.1:0", "--serve", "--workers", "2"]

    def request(path, cookie="", body=None, mime=None, expected=200, **headers):
        sent = {"Host": HOST, **({"Cookie": cookie} if cookie else {}), **headers}
        if body is not None:
            sent["Content-Type"] = mime or "application/x-www-form-urlencoded"
        client = http.client.HTTPConnection(*address, timeout=18)
        client.request("GET" if body is None else "POST", path, body, sent)
        reply = client.getresponse()
        text = reply.read().decode()
        client.close()
        assert reply.status == expected, (path, expected, reply.status, text)
        assert SECRET not in text
        return text, {c.split("=", 1)[0]: c for c in reply.headers.get_all("Set-Cookie", [])}

    def refresh(page):
        match = re.search(r'content="0;url=([^"]+)"', page)
        assert match, page
        return match[1].replace("&amp;", "&")

    def sign_in(code, entry="/auth/login", claims=None, step=False):
        page, cookies = request(entry)
        target = urlsplit(refresh(page))
        query = {k: v[0] for k, v in parse_qs(target.query).items()}
        assert (target.path, query["response_type"], query["code_challenge_method"]) == ("/authorize", "code", "S256")
        # Only a step-up asks the provider for a new login and a recent one.
        assert ("prompt" in query, "max_age" in query) == (step, step)
        if step:
            assert (query["prompt"], query["max_age"]) == ("login", "300")
        login = cookies["__Host-oidc-login"]
        assert all(flag in login for flag in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/"))
        idp.codes[code] = {"challenge": query["code_challenge"], "nonce": query["nonce"], "claims": claims or {}}
        callback = "/auth/callback?" + urlencode({"code": code, "state": query["state"], "session_state": "x"})
        return login.split(";")[0], callback

    # `landing` sends anything that could leave the named place to `/`.
    rejected = ["", "evil.example", "//evil.example", "/\t/evil.example", "/\\evil.example", "/a b",
                "/a\"b", "javascript:alert(1)", "http://evil.example/", "http://127.0.0.1.evil.example/"]
    entries = ", ".join(json.dumps(target) for target in rejected)
    (root / "site" / "landing.kscript").write_text(
        'import "kscript/oidc" as oidc\n'
        'fn stays(target: string): bool => oidc.landing(target)->contains(\'content="0;url=/"\')\n'
        f'for target in [{entries}] {{ if not stays(target) {{ throw Landing "left the site" }} }}\n'
        'if stays("https://account.example.org/logout") { throw Landing "refused https" }\n', encoding="utf-8")
    for step in (["lock"], ["run"]):
        result = subprocess.run([cli, *step, "landing.kscript", *(["--locked"] if step == ["run"] else [])],
                                cwd=root / "site", capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
    # The lock now names the last entry, so restore the site's own.
    subprocess.run([cli, "lock", "main.kscript"], cwd=root / "site", check=True, capture_output=True, timeout=60)

    post = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
    signed_out = '<p>Signed out</p><a href="/auth/login">Sign in</a>'

    # A session seeded in the provider's own store, without a browser sign-in.
    def session():
        value = secrets.token_hex(32)
        with closing(sqlite3.connect(root / "accounts.sqlite")) as database:
            database.execute("INSERT INTO oidc_sessions (digest, client, issuer, subject, name, email, expires_at)"
                             " VALUES (?,?,?,?,?,?,?)",
                             (hashlib.sha256(value.encode()).hexdigest(), CLIENT, idp.issuer,
                              "player-1", "Ada", "", int(time.time()) + 600))
            database.commit()
        return "__Host-oidc-session=" + value

    def token(cookie):
        value = HEX.findall(request("/", cookie)[0])[0]
        return value

    for index, command in enumerate(commands):
        flags = ["--locked"] if not index else []
        # A refused grant is fatal, so the request may get no reply at all.
        with listening([*command, "--listen", "127.0.0.1:0", "--serve", *flags], root / "site") as (_, address):
            try:
                request("/", "__Host-oidc-session=" + "a" * 64, expected=500)
            except http.client.RemoteDisconnected:
                pass
        with listening([*command, *grants, *flags], root / "site") as (_, address):
            assert request("/", "__Host-oidc-session=" + "a" * 64)[0] == signed_out
            cookie = session()
            form = urlencode({"csrf": token(cookie)})
            assert request("/", cookie + "; " + cookie)[0] == signed_out
            assert request("/", "__Host-oidc-session=" + "0" * 64)[0] == signed_out
            path = "/auth/sign-out-everywhere"
            for headers in ({}, {**post, "Origin": ORIGIN + ".bad"}, {**post, "Sec-Fetch-Site": "cross-site"},
                            {"Origin": "null"}, {"Origin": "null", "Sec-Fetch-Site": "same-site"},
                            {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}):
                request(path, cookie, form, expected=403, **headers)
            request(path, cookie, urlencode({"csrf": "0" * 64}), expected=403, **post)
            request(path, "", form, expected=403, **post)
            # What a browser sends from a page with `Referrer-Policy: no-referrer`.
            request(path, cookie, form, Origin="null", **{"Sec-Fetch-Site": "same-origin"})
            assert request("/", cookie)[0] == signed_out

            # A handler that asks for the account gets one on a write only with
            # the proof of the form, from this origin.
            cookie = session()
            proof = token(cookie)
            form = urlencode({"csrf": proof})
            assert request("/me", cookie)[0] == "player-1"
            assert request("/me", cookie, form, **post)[0] == "player-1"
            assert request("/me", cookie, "", **post, **{"X-CSRF-Token": proof})[0] == "player-1"
            foreign = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
            for body, headers in (("", post), (urlencode({"csrf": "0" * 64}), post), (form + "&" + form, post),
                                  (form, {**post, "X-CSRF-Token": "0" * 64}), (form, {}),
                                  (form, {**post, "Origin": ORIGIN + ".bad"})):
                request("/me", cookie, body, expected=401, **headers)
            # `routes` refuses a write of another site before any handler.
            for headers in (foreign, {**post, "Sec-Fetch-Site": "same-site"}):
                request("/me", cookie, form, expected=403, **headers)
            request("/me", "", form, expected=401, **post)
            assert request("/", cookie)[0] != signed_out

            cookie = session()
            now = int(time.time())
            subject = {"format": "iss_sub", "iss": idp.issuer, "sub": "player-1"}
            base = {"iss": idp.issuer, "aud": CLIENT, "iat": now, "sub_id": subject}
            question = idp.signer.token("data-export-query+jwt", {**base, "exp": now + 60, "jti": f"q{index}"})
            text, _ = request("/auth/data-export", "", question, "application/jwt")
            assert json.loads(text) == {}
            request("/auth/data-export", "", question, "application/jwt", expected=400)
            request("/auth/data-export", "", question, "text/plain", expected=400)

            notice = idp.signer.token("secevent+jwt", {**base, "jti": f"n{index}", "events": {PURGED: {}}})
            request("/auth/account-deleted", "", notice, "application/jwt", expected=400)
            assert token(cookie)
            request("/auth/account-deleted", "", notice, "application/secevent+jwt", expected=202)
            request("/auth/account-deleted", "", notice, "application/secevent+jwt", expected=400)
            assert request("/", cookie)[0] == signed_out

            asked = parse_qs(urlsplit(request("/hinted")[0]).query)
            assert (asked["login_hint"], asked["ui_locales"]) == (["ada@site.test"], ["da"])
            # Why a sign-in failed is a fixed word.
            login, callback = sign_in(f"refused-{index}")
            assert request("/why?" + callback.split("?")[1] + "&error=server_error", login)[0] == "provider"

            login, callback = sign_in(f"code-{index}", claims={"picture": "ada.png", "hidden": "x"})
            # A callback without this browser's cookie, or with another state,
            # signs nobody in and leaves the sign-in waiting.
            _, cookies = request(callback)
            assert "__Host-oidc-session" not in cookies
            _, cookies = request("/auth/callback?state=" + "0" * 64 + "&code=x", login)
            assert not cookies
            page, cookies = request(callback, login)
            assert refresh(page) == "/"
            session_cookie = cookies["__Host-oidc-session"]
            assert "SameSite=Lax" in session_cookie and "Max-Age=2592000" in session_cookie
            cookie = session_cookie.split(";")[0]
            assert json.loads(request("/claims", cookie)[0]) == {"picture": "ada.png"}
            assert request("/claims")[0] == "{}"
            _, replay = request(callback, login)
            assert "__Host-oidc-session" not in replay

            path, form = "/auth/logout", urlencode({"csrf": token(cookie)})
            foreign = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
            for headers in ({}, {**post, "Origin": ORIGIN + ".bad"}, {**post, "Sec-Fetch-Site": "cross-site"}, foreign):
                request(path, cookie, form, expected=403, **headers)
            request(path, cookie, expected=405, **{"Sec-Fetch-Site": "cross-site"})
            assert token(cookie)
            page, cookies = request(path, cookie, form, Origin="null", **{"Sec-Fetch-Site": "same-origin"})
            assert urlsplit(refresh(page)).path == "/logout"
            assert "Max-Age=0" in cookies["__Host-oidc-session"]
            assert not HEX.findall(request("/", cookie)[0])
    # A step-up needs a signed-in person and a recent `auth_time` from the same
    # account, after the start this site recorded. Every other case leaves the
    # protected page closed. The claim is never read from the URL.
    address = list(address)

    def step_up(code, claims, cookie):
        """Run a step-up from `cookie`. Returns the session cookie it ended with, if any."""
        page, cookies = request("/auth/step-up", cookie)
        query = {k: v[0] for k, v in parse_qs(urlsplit(refresh(page)).query).items()}
        assert (query["prompt"], query["max_age"]) == ("login", "300")
        idp.codes[code] = {"challenge": query["code_challenge"], "nonce": query["nonce"], "claims": claims}
        login = cookies["__Host-oidc-login"].split(";")[0]
        callback = "/auth/callback?" + urlencode({"code": code, "state": query["state"]})
        page, cookies = request(callback, cookie + "; " + login)
        assert refresh(page) == "/step-up"
        return cookies["__Host-oidc-session"].split(";")[0] if "__Host-oidc-session" in cookies else None

    with listening([*commands[0], *grants, "--locked"], root / "site") as (_, bound):
        address[:] = bound

        def person(code, claims=None):
            login, callback = sign_in(code, claims=claims)
            return request(callback, login)[1]["__Host-oidc-session"].split(";")[0]

        # A visitor cannot start a step-up. A plain sign-in with a sound claim and
        # a claim in the URL do not open the protected page.
        request("/auth/step-up", expected=403)
        request("/step-up?authTime=9999999999", expected=403)
        now = int(time.time())
        cookie = person("plain", {"auth_time": now})
        request("/step-up?authTime=9999999999", cookie, expected=403)

        # Each of these ends with the page still closed.
        for label, claims in {
            "before-start": {"auth_time": now - 30},
            "missing": {},
            "string": {"auth_time": str(now)},
            "future": {"auth_time": now + 3600},
            "old": {"auth_time": now - 3600},
            "old-token": {"auth_time": now, "iat": now - 4000, "exp": now - 3000},
            "other-account": {"auth_time": now + 5, "sub": "player-3"},
        }.items():
            session = step_up("step-" + label, claims, cookie)
            assert (session is not None) == (label in ("before-start", "other-account")), label
            request("/step-up", session or cookie, expected=403)
            request("/step-up", cookie, expected=403)

        # The same account, signed in again after this site began the step-up.
        session = step_up("step-fresh", {"auth_time": int(time.time()) + 5}, cookie)
        assert request("/step-up?authTime=0", session)[0] == "<p>Confirmed</p>"
        # The start was spent, so a second callback for it opens nothing new.
        login, callback = sign_in("step-replay", claims={"auth_time": now})
        assert "__Host-oidc-session" in request(callback, login)[1]
        assert "__Host-oidc-session" not in request(callback, login)[1]

    # The parameter, then the manifest, hold the session to Strict. The state
    # cookie stays Lax, which `sign_in` asserts.
    entry = root / "site" / "main.kscript"
    assert source.count("oidc.finish(request)") == 1

    def strict(code):
        subprocess.run([cli, "lock", "main.kscript"], cwd=root / "site", check=True, capture_output=True, timeout=60)
        with listening([*commands[0], *grants, "--locked"], root / "site") as (_, bound):
            address[:] = bound
            login, callback = sign_in(code)
            _, cookies = request(callback, login)
            assert "SameSite=Strict" in cookies["__Host-oidc-session"]

    entry.write_text(source.replace("oidc.finish(request)", "oidc.finish(request, http.SameSite.Strict)"), encoding="utf-8")
    address = list(address)
    strict("code-parameter")
    entry.write_text(source, encoding="utf-8")
    manifest = root / "site" / "kscript.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["http"] = {"sessionSameSite": ["Strict"]}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    strict("code-manifest")
    one_session(cli, provider, root, idp)
    idp.shutdown()
    idp.server_close()


# One kind of session: a sign-in at the provider ends as `auth.browser` knows it.
ACCOUNTS = """import "kscript/auth" as auth
import "kscript/http" as http
import "kscript/oidc" as oidc
import "kscript/routes" as routes
import "kscript/web" as web

fn login(request: http.Request): web.Response {
    let signin = oidc.begin(request)
    if signin == null { return routes.text("", http.serviceUnavailable) }
    var reply = routes.text(signin?.location ?? "")
    for cookie in signin?.cookies ?? [] { reply = reply->addCookie(cookie) }
    return reply
}

fn callback(request: http.Request): web.Response {
    let back = oidc.signIn(request)
    var reply = routes.text("{back.outcome}")
    for cookie in back.cookies { reply = reply->addCookie(cookie) }
    return back.setCookie == "" ? reply : reply->withSession(back.setCookie)
}

fn home(request: http.Request): web.Response {
    let view = auth.browser(request)
    let providers = oidc.connections(request)->map(fn(each) => each.issuer)->join(" ")
    let reply = routes.text("{view.csrf}|{view.identity.user?.address ?? ""}|{providers}")
    return view.setCookie == "" ? reply : reply->withSession(view.setCookie)
}

fn join(request: http.Request): web.Response {
    let input = web.read(request)
    let csrf: string = input.values->get("csrf", "")
    let started = oidc.connect(request, csrf, input.values->get("password", ""), "/")
    if started == null { return routes.text("", http.forbidden) }
    var reply = routes.text(started?.location ?? "")
    for cookie in started?.cookies ?? [] { reply = reply->addCookie(cookie) }
    return reply
}

fn leave(request: http.Request): web.Response {
    let input = web.read(request)
    return routes.text("{oidc.disconnect(request, input.values->get("csrf", ""))}")
}

routes {
    get("/", home)
    get("/auth/login", login)
    get("/auth/callback", callback)
    post("/auth/connect", join)
    post("/auth/disconnect", leave)
}
"""


def one_session(cli, provider, root, idp):
    commands = programs(cli, root / "accounts", "accounts", ACCOUNTS,
                        "oidc auth service web query router http html middleware policy json routes shared component view",
                        "auth oidc", listening="routes", http={"origin": ORIGIN})
    settings = {"identity": str(root / "one.sqlite"), "oidc": {
        "issuer": idp.issuer, "clientId": CLIENT, "clientSecret": SECRET,
        "redirectUri": ORIGIN + "/auth/callback", "accounts": True}}
    service = configure(provider, root / "one-provider", settings)
    subprocess.run([service], input=b"", check=True, capture_output=True, timeout=60)
    post = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
    with listening([*commands[1], "--service", service, "--listen", "127.0.0.1:0", "--serve"], root / "accounts") as (_, address):
        def request(path, cookie="", body=None, expected=200):
            sent = {"Host": HOST, **({"Cookie": cookie} if cookie else {})}
            if body is not None:
                sent |= post | {"Content-Type": "application/x-www-form-urlencoded"}
            client = http.client.HTTPConnection(*address, timeout=18)
            client.request("GET" if body is None else "POST", path, body and urlencode(body), sent)
            reply = client.getresponse()
            text = reply.read().decode()
            client.close()
            assert reply.status == expected, (path, expected, reply.status, text)
            return text, dict(c.split(";")[0].split("=", 1) for c in reply.headers.get_all("Set-Cookie", []))

        def come_back(target, cookie, code, **claims):
            query = {k: v[0] for k, v in parse_qs(urlsplit(target).query).items()}
            idp.codes[code] = {"challenge": query["code_challenge"], "nonce": query["nonce"], "claims": claims}
            return request("/auth/callback?" + urlencode({"code": code, "state": query["state"]}), cookie)

        def sign_in(code, **claims):
            target, cookies = request("/auth/login")
            return come_back(target, "__Host-oidc-login=" + cookies["__Host-oidc-login"], code, **claims)

        assert sign_in("a")[0] == "refused"
        outcome, cookies = sign_in("b", email_verified=True)
        assert outcome == "signedIn"
        session = "__Host-kscript=" + cookies["__Host-kscript"]
        csrf, email, providers = request("/", session)[0].split("|")
        assert (email, providers) == ("ada@example.test", idp.issuer)
        # No password and no passkey: the connection is the last way in.
        assert request("/auth/disconnect", session, {"csrf": csrf})[0] == "false"
        # A signed-in person connects, here the same person of the provider again.
        target, cookies = request("/auth/connect", session, {"csrf": csrf, "password": ""})
        both = session + "; __Host-oidc-login=" + cookies["__Host-oidc-login"]
        assert come_back(target, both, "c")[0] == "connected"
        request("/auth/connect", session, {"csrf": "0" * 64, "password": ""}, expected=403)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        exercise(args.cli.resolve(), args.provider.resolve(), Path(temporary).resolve())
    print("oidc: ok")


if __name__ == "__main__":
    main()
