"""A whole sign-in over loopback HTTP: an app with kscript/oidc-provider and an
app with kscript/oidc as its client. Keys, secrets and accounts are made per run."""

import argparse
from contextlib import closing
import hashlib
import http.client
import json
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import urlencode, urlsplit

from browser_auth import configure, programs
from web import listening


SITE = "https://site.example.test"
ACCOUNTS = "https://accounts.example.test"
SECRET = "fixture client secret"

PROVIDER = """import "kscript/http" as http
import "kscript/web" as web
import "kscript/routes" as routes
import "kscript/auth" as auth
import "kscript/oidc-provider" as provider

fn discovery(): web.Response => routes.text(provider.discovery())
fn keys(): web.Response => routes.text(provider.keys())
fn authorize(request: http.Request): web.Response {
    let step = provider.authorize(request)
    if step.kind == provider.Kind.consent {
        return routes.html(provider.consentPage(step, auth.browser(request).csrf))
    }
    if step.kind == provider.Kind.login { return routes.text("login " + provider.resume(step.back)) }
    return routes.text(step.kind == provider.Kind.redirect ? step.location : "refused " + step.reason)
}
fn decide(request: http.Request): web.Response {
    let step = provider.decide(request, "https://accounts.example.test")
    return routes.text(step.kind == provider.Kind.redirect ? step.location : "refused")
}
fn token(request: http.Request): web.Response {
    let answer = provider.token(request)
    return routes.text(answer.body, answer.status)
}

fn close(request: http.Request): web.Response {
    let done = auth.closeAccount(request, request.body->replace("csrf=", ""))
    let response = routes.text("{done.outcome}")
    return done.setCookie == "" ? response : response->withSession(done.setCookie)
}

fn logout(request: http.Request): web.Response {
    let done = provider.signOut(request)
    if done.page != "" { return routes.html(done.page) }
    if done.status != http.ok { return routes.text("refused") }
    let response = routes.text("out " + done.location)
    return done.setCookie == "" ? response : response->withSession(done.setCookie)
}

fn connected(request: http.Request): web.Response {
    let apps = provider.connectedApps(request)
    if apps == null { return routes.text("visitor") }
    let names = (apps ?? [])->map(fn(app: provider.ConnectedApp) => "{app.id}|{app.name}|{app.trusted}")->join(" ")
    return routes.text("apps [" + names + "] " + auth.browser(request).csrf)
}
fn disconnect(request: http.Request): web.Response {
    return routes.text(provider.disconnectApp(request, "https://accounts.example.test") ? "done" : "refused")
}

routes {
    get("/apps", connected)
    post("/apps", disconnect)
    post("/close", close)
    get("/oidc/logout", logout)
    post("/oidc/logout", logout)
    get("/.well-known/openid-configuration", discovery)
    get("/oidc/jwks", keys)
    get("/oidc/authorize", authorize)
    post("/oidc/authorize", decide)
    post("/oidc/token", token)
}
"""

CHECKS = r"""import "kscript/oidc-provider" as provider

let back = "/oidc/authorize?client_id=shop&redirect_uri=https%3A%2F%2Fshop.example%2F"
if provider.resume(back) != back { throw Check "lost the request" }
for other in ["", "/", "//evil.example", "https://evil.example/oidc/authorize?", "/oidc/authorize", "/oidc/authorize?a b", "/admin?x=1"] {
    if provider.resume(other) != "/" { throw Check "left the authorization request" }
}
let step: provider.Step = {kind: provider.Kind.consent, back: "", location: "", request: "r\"><x", application: "<script>", scopes: ["openid", "<b>"], reason: ""}
let page = provider.consentPage(step, "'<")
if page->contains("<script>") or page->contains("<b>") or page->contains("<x") { throw Check "did not escape" }
let app: provider.ConnectedApp = {id: "a\"><x", name: "<script>", scopes: [], since: 0, trusted: false}
let ask = provider.disconnectPage(app, "'<", "/apps?\"><y")
if ask->contains("<script>") or ask->contains("<x") or ask->contains("<y") or ask->contains("'<") { throw Check "did not escape the disconnect page" }
if not ask->contains("name=\"app\"") or not ask->contains("name=\"csrf\"") { throw Check "not the form of disconnectApp" }
if not ask->contains("subscription that is still running") or not ask->contains("is not told if you delete your account later") { throw Check "no warning" }
if provider.landing("//evil.example")->contains("evil") { throw Check "left the site" }
if not provider.landing("https://shop.example/?a=1&b=2")->contains("url=https://shop.example/?a=1&amp;b=2") { throw Check "lost the address" }
"""

CLIENT = """import "kscript/http" as http
import "kscript/web" as web
import "kscript/routes" as routes
import "kscript/oidc" as oidc

fn login(request: http.Request): web.Response {
    let signin = oidc.begin(request)
    if signin == null { return routes.text("unavailable") }
    var response = routes.text(signin?.location ?? "")
    for cookie in signin?.cookies ?? [] { response = response->addCookie(cookie) }
    return response
}
fn callback(request: http.Request): web.Response {
    let done = oidc.finish(request, http.SameSite.Lax)
    var response = routes.text("{done.outcome} {done.account?.email ?? "-"} {done.account?.name ?? "-"}")
    for cookie in done.cookies { response = response->addCookie(cookie) }
    return response
}

routes {
    get("/auth/login", login)
    get("/auth/callback", callback)
}
"""


def free_port():
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


def request(address, host, path, cookie="", body=None, **headers):
    sent = {"Host": host, **({"Cookie": cookie} if cookie else {}), **headers}
    if body is not None:
        sent["Content-Type"] = "application/x-www-form-urlencoded"
    client = http.client.HTTPConnection(*address, timeout=18)
    client.request("GET" if body is None else "POST", path, body and urlencode(body), sent)
    reply = client.getresponse()
    text = reply.read().decode()
    client.close()
    assert reply.status == 200, (path, reply.status, text)
    if reply.headers.get("Content-Type", "").startswith("text/html"):
        # A consent or sign-out page is never framed and never stored.
        assert "frame-ancestors 'none'" in reply.headers["Content-Security-Policy"], dict(reply.headers)
        assert reply.headers["Cache-Control"] == "no-store", dict(reply.headers)
    assert SECRET not in text
    return text, dict(c.split(";")[0].split("=", 1) for c in reply.headers.get_all("Set-Cookie", []))


def exercise(cli, service, root):
    port = free_port()
    issuer = f"http://127.0.0.1:{port}"
    private = root / "keys"
    private.mkdir(mode=0o700)
    subprocess.run([service, "new-key", private / "signing.pem"], check=True, capture_output=True, timeout=60)
    provider = programs(cli, root / "accounts", "accounts", PROVIDER,
                        "oidc-provider auth service web query router http html middleware policy json routes shared component view",
                        "auth oidc-provider", listening="routes", http={"origin": ACCOUNTS})
    site = programs(cli, root / "site", "site", CLIENT,
                    "oidc service web query router http html middleware policy json routes shared component view",
                    "oidc", listening="routes", http={"origin": SITE})
    # What the package decides by itself, without the service.
    (root / "accounts" / "checks.kscript").write_text(CHECKS, encoding="utf-8")
    for step in (["lock"], ["run", "--locked"]):
        result = subprocess.run([cli, step[0], "checks.kscript", *step[1:]], cwd=root / "accounts",
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
    subprocess.run([cli, "lock", "main.kscript"], cwd=root / "accounts", check=True, capture_output=True, timeout=60)
    store = root / "accounts.sqlite"
    provider_service = configure(service, root / "provider", {"identity": str(store), "oidcProvider": {
        "issuer": issuer, "keyFile": str(private / "signing.pem"), "clients": [{
            "id": "site", "name": "The site", "secretHash": hashlib.sha256(SECRET.encode()).hexdigest(),
            "redirectUris": [SITE + "/auth/callback"], "postLogoutRedirectUris": [SITE + "/"],
            "subscriptionsUri": "https://apps.invalid/subscriptions"}]}})
    site_service = configure(service, root / "relying", {"identity": str(root / "site.sqlite"), "oidc": {
        "issuer": issuer, "clientId": "site", "clientSecret": SECRET, "redirectUri": SITE + "/auth/callback"}})
    for exe in (provider_service, site_service):
        subprocess.run([exe], input=b"", check=True, capture_output=True, timeout=60)
    session = secrets.token_hex(32)
    with closing(sqlite3.connect(store)) as database:
        now = int(time.time())
        database.execute("INSERT INTO users (id, subject, address, password_hash, name, created_at, updated_at,"
                         " verified_at) VALUES (1, ?, 'ada@example.test', '!', 'Ada', ?, ?, ?)",
                         (secrets.token_hex(32), now, now, now))
        database.execute("INSERT INTO browsers (digest, user_id, expires_at, auth_at) VALUES (?, 1, ?, ?)",
                         (hashlib.sha256(session.encode()).hexdigest(), now + 600, now))
        database.commit()

    accounts = [*provider[1], "--service", provider_service, "--listen", f"127.0.0.1:{port}", "--serve", "--workers", "2"]
    relying = [*site[1], "--service", site_service, "--listen", "127.0.0.1:0", "--serve", "--workers", "2"]
    with listening(accounts, root / "accounts") as (_, at), listening(relying, root / "site") as (_, client):
        target, cookies = request(client, "site.example.test", "/auth/login")
        target = urlsplit(target)
        assert f"{target.scheme}://{target.netloc}" == issuer and target.path == "/oidc/authorize"
        signed = "__Host-kscript=" + session
        ask = f"{target.path}?{target.query}"
        host = "accounts.example.test"
        assert request(at, host, ask)[0].startswith("login /oidc/authorize?")
        page = request(at, host, ask, signed)[0]
        fields = dict(re.findall(r'name="(request|csrf)" value="([^"]+)"', page))
        post = {"Origin": ACCOUNTS, "Sec-Fetch-Site": "same-origin"}
        forged = request(at, host, "/oidc/authorize", signed, {**fields, "csrf": "0" * 64, "allow": "allow"}, **post)[0]
        assert forged == "refused", forged
        back = urlsplit(request(at, host, "/oidc/authorize", signed, {**fields, "allow": "allow"}, **post)[0])
        assert f"{back.scheme}://{back.netloc}{back.path}" == SITE + "/auth/callback", back
        login = "__Host-oidc-login=" + cookies["__Host-oidc-login"]
        answer, cookies = request(client, "site.example.test", f"{back.path}?{back.query}", login)
        assert answer == "signedIn ada@example.test Ada", answer
        assert cookies["__Host-oidc-session"]
        assert request(at, host, "/apps")[0] == "visitor"
        listed, proof_ = request(at, host, "/apps", signed)[0].rsplit(" ", 1)
        assert listed == "apps [site|The site|false]", listed
        forged = request(at, host, "/apps", signed, {"app": "site", "csrf": "0" * 64}, **post)[0]
        assert forged == "refused", forged
        # An application the person never let in answers as one that they did.
        assert request(at, host, "/apps", signed, {"app": "other", "csrf": proof_}, **post)[0] == "done"
        assert request(at, host, "/apps", signed)[0].startswith(listed + " ")
        assert request(at, host, "/apps", signed, {"app": "site", "csrf": proof_}, **post)[0] == "done"
        assert request(at, host, "/apps", signed)[0].startswith("apps [] ")
        # Consent is gone too: the next sign-in asks again.
        fields = dict(re.findall(r'name="(request|csrf)" value="([^"]+)"', request(at, host, ask, signed)[0]))
        assert fields, "consent is asked again"
        request(at, host, "/oidc/authorize", signed, {**fields, "allow": "allow"}, **post)
        # The site cannot be asked about its subscriptions, so the account stays.
        kept = request(at, host, "/close", signed, {"csrf": proof_}, **post)[0]
        assert kept == "unavailable", kept
        assert request(at, host, ask, signed)[0].startswith(SITE + "/auth/callback?")
        # A link only asks. The session stays until its form is posted with its token.
        leave = "/oidc/logout?" + urlencode({"client_id": "site", "post_logout_redirect_uri": SITE + "/",
                                             "state": "bye"})
        page = request(at, host, leave, signed)[0]
        proof = re.search(r'name="csrf" value="([^"]+)"', page)[1]
        assert request(at, host, ask, signed)[0].startswith(SITE + "/auth/callback?")
        forged = request(at, host, leave, signed, {"csrf": "0" * 64}, **post)[0]
        assert forged == "refused", forged
        assert request(at, host, ask, signed)[0].startswith(SITE + "/auth/callback?")
        left = request(at, host, leave, signed, {"csrf": proof}, **post)[0]
        assert left == "out " + SITE + "/?state=bye", left
        assert request(at, host, ask, signed)[0].startswith("login ")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        exercise(args.cli.resolve(), args.provider.resolve(), Path(temporary).resolve())
    print("oidc provider: ok")


if __name__ == "__main__":
    main()
