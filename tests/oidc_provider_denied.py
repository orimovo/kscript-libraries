"""What the sign-in provider refuses, over HTTP, on locked VM and standalone.

tests/oidc_provider.py signs a person in and out. Here are the refusals: at the
consent page, at each endpoint, and of codes and tokens that are spent, revoked
or left behind. Loopback only; the key is made per run.
"""

import argparse
import base64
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
from urllib.parse import parse_qs, urlencode, urlsplit

from browser_auth import configure, programs
from web import listening


PROVIDER_HOST, CLIENT_HOST = "account.example.test", "site.example.test"
PROVIDER, SITE = "https://" + PROVIDER_HOST, "https://" + CLIENT_HOST
CLIENT, SECRET = "site", "fixture client secret that is long"
CALLBACK = SITE + "/auth/callback"
PASSWORD = "fixture passphrase only!"

ACCOUNTS = '''import "kscript/auth" as auth
import "kscript/http" as http
import "kscript/oidc-provider" as provider
import "kscript/routes" as routes
import "kscript/web" as web

fn cookied(response: web.Response, cookie: string): web.Response => cookie == "" ? response : response->withSession(cookie)

fn fields(request: http.Request): map => web.read(request).values

fn start(request: http.Request): web.Response {
    let view = auth.browser(request)
    return cookied(routes.text(view.csrf), view.setCookie)
}

fn register(request: http.Request): web.Response {
    let input = fields(request)
    let ok = auth.browserRegister(request, input->get("csrf", ""), input->get("address", ""), input->get("password", ""), "Ada")
    return routes.text("{ok}")
}

fn login(request: http.Request): web.Response {
    let input = fields(request)
    let cookie = auth.browserLogin(request, input->get("csrf", ""), input->get("address", ""), input->get("password", ""))
    if cookie == null { return routes.text("", http.forbidden) }
    return routes.text("in")->withSession(cookie ?? "")
}

fn logout(request: http.Request): web.Response {
    let cookie = auth.browserLogout(request, fields(request)->get("csrf", ""))
    if cookie == null { return routes.text("", http.forbidden) }
    return routes.text("out")->withSession(cookie ?? "")
}

fn shown(request: http.Request, step: provider.Step): web.Response {
    if step.kind == provider.Kind.redirect { return routes.text(step.location) }
    if step.kind == provider.Kind.login { return routes.text("login {step.location}") }
    if step.kind == provider.Kind.consent {
        let view = auth.browser(request)
        return routes.html(provider.consentPage(step, view.csrf))
    }
    return routes.text(step.reason, http.badRequest)
}

fn authorize(request: http.Request): web.Response => shown(request, provider.authorize(request))
fn decide(request: http.Request): web.Response => shown(request, provider.decide(request, "https://account.example.test"))
fn said(answer: provider.Answer): web.Response => routes.json(answer.body, answer.status)
fn discovery(): web.Response => routes.json(provider.discovery())
fn keys(): web.Response => routes.json(provider.keys())
fn token(request: http.Request): web.Response => said(provider.token(request))
fn userinfo(request: http.Request): web.Response => said(provider.userinfo(request))
fn revoke(request: http.Request): web.Response => said(provider.revoke(request))
fn leave(request: http.Request): web.Response => routes.text("out {provider.signOut(request).location}")

routes {
    get("/login", start)
    post("/register", register)
    post("/login", login)
    post("/logout", logout)
    get("/.well-known/openid-configuration", discovery)
    get("/oidc/jwks", keys)
    get("/oidc/authorize", authorize)
    post("/oidc/authorize", decide)
    post("/oidc/token", token)
    get("/oidc/userinfo", userinfo)
    post("/oidc/revoke", revoke)
    get("/oidc/logout", leave)
}
'''

APPLICATION = '''import "kscript/http" as http
import "kscript/oidc" as oidc
import "kscript/routes" as routes
import "kscript/web" as web

fn cookied(response: web.Response, cookies: list<http.Cookie>): web.Response {
    var result = response
    for cookie in cookies { result = result->addCookie(cookie) }
    return result
}

fn login(request: http.Request): web.Response {
    let signin = oidc.begin(request)
    if signin == null { return routes.text("", http.serviceUnavailable) }
    return cookied(routes.text(signin?.location ?? ""), signin?.cookies ?? [])
}

fn callback(request: http.Request): web.Response {
    let finish = oidc.finish(request)
    return cookied(routes.text("{finish.outcome}|{finish.reason ?? oidc.Reason.unavailable}"), finish.cookies)
}

fn home(request: http.Request): web.Response {
    let account = oidc.viewer(request).account
    if account == null { return routes.text("signed out") }
    return routes.text("{account?.subject}|{account?.name}|{account?.email}")
}

routes {
    get("/", home)
    get("/auth/login", login)
    get("/auth/callback", callback)
}
'''


def free_port():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return server.getsockname()[1]


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def decode(text):
    return json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))


class Browser:
    """Cookies of one host, sent back by hand: they are Secure and this is loopback."""

    def __init__(self, address, host):
        self.address, self.host, self.cookies = address, host, {}

    def send(self, path, form=None, expected=200, headers=None):
        sent = {"Host": self.host, **(headers or {})}
        if self.cookies:
            sent["Cookie"] = "; ".join(f"{n}={v}" for n, v in self.cookies.items())
        if form is not None:
            sent = {"Content-Type": "application/x-www-form-urlencoded", "Origin": "https://" + self.host,
                    "Sec-Fetch-Site": "same-origin", **sent}
        client = http.client.HTTPConnection(*self.address, timeout=18)
        client.request("GET" if form is None else "POST", path, None if form is None else urlencode(form), sent)
        reply = client.getresponse()
        text = reply.read().decode()
        client.close()
        assert reply.status == expected, (path, expected, reply.status, text)
        for cookie in reply.headers.get_all("Set-Cookie", []):
            name, value = cookie.split(";")[0].split("=", 1)
            if value:
                self.cookies[name] = value
            else:
                self.cookies.pop(name, None)
        return text


def field(page, name):
    found = re.search(rf'name="{name}" value="([^"]*)"', page)
    assert found, page
    return found[1]


def query(address):
    return {name: values[0] for name, values in parse_qs(urlsplit(address).query).items()}


def path(address):
    parts = urlsplit(address)
    return parts.path + "?" + parts.query


def exercise(cli, service, root, kind):
    port = free_port()
    issuer = f"http://127.0.0.1:{port}"
    home = root / kind
    home.mkdir()
    accounts = programs(cli, home / "accounts", "accounts", ACCOUNTS,
                        "oidc-provider auth service web query router http html middleware policy json routes shared component view",
                        "auth oidc-provider", listening="routes", http={"origin": PROVIDER})
    application = programs(cli, home / "site", "site", APPLICATION,
                           "oidc service web query router http html middleware policy json routes shared component view",
                           "shared oidc", listening="routes")

    provider = home / "provider"
    provider.mkdir(mode=0o700)
    key = provider / "signing.pem"
    helper = configure(service, home / "keys", {})
    made = subprocess.run([helper, "new-key", key], check=True, capture_output=True, text=True, timeout=60)
    kid = made.stdout.strip()
    assert "PRIVATE" not in made.stdout + made.stderr and key.stat().st_mode & 0o077 == 0

    database = home / "accounts.sqlite"
    provider = configure(service, provider, {"identity": str(database), "oidcProvider": {
        "issuer": issuer, "keyFile": str(key), "signIn": "/login", "clients": [{
            "id": CLIENT, "name": "The site", "secretHash": hashlib.sha256(SECRET.encode()).hexdigest(),
            "redirectUris": [CALLBACK], "postLogoutRedirectUris": [SITE + "/"]}]}})
    client = configure(service, home / "client", {
        "identity": str(home / "sessions.sqlite"), "shared": {"path": str(home / "shared.sqlite")}, "oidc": {
            "issuer": issuer, "clientId": CLIENT, "clientSecret": SECRET, "redirectUri": CALLBACK,
            "postLogoutRedirectUri": SITE + "/"}})
    for binary in (provider, client):
        subprocess.run([binary], input=b"", check=True, capture_output=True, timeout=60)

    command = 0 if kind == "vm" else 1
    with listening([*accounts[command], "--service", provider, "--listen", f"127.0.0.1:{port}", "--serve", "--workers", "2"],
                   home / "accounts") as (_, at_provider):
        with listening([*application[command], "--service", client, "--listen", "127.0.0.1:0", "--serve", "--workers", "2"],
                       home / "site") as (_, at_site):
            flow(at_provider, at_site, issuer, kid, database)


def flow(at_provider, at_site, issuer, kid, database):
    host = f"127.0.0.1:{at_provider[1]}"
    ada, site = Browser(at_provider, PROVIDER_HOST), Browser(at_site, CLIENT_HOST)
    # The application reaches the provider by its issuer, as a server does.
    back = Browser(at_provider, host)

    found = json.loads(back.send("/.well-known/openid-configuration"))
    assert found["issuer"] == issuer and found["jwks_uri"] == issuer + "/oidc/jwks"
    published = json.loads(back.send("/oidc/jwks"))["keys"]
    assert [k["kid"] for k in published] == [kid] and "d" not in published[0]

    csrf = ada.send("/login")
    assert ada.send("/register", {"csrf": csrf, "address": "ada@example.test", "password": PASSWORD}) == "true"

    def sign_in():
        ada.cookies.clear()
        ada.send("/login", {"csrf": ada.send("/login"), "address": "ada@example.test", "password": PASSWORD})

    def begin():
        target = site.send("/auth/login")
        assert target.startswith(issuer + "/oidc/authorize?"), target
        assert query(target)["code_challenge_method"] == "S256"
        return target

    def decide(page, allow, **options):
        form = {"request": field(page, "request"), "csrf": field(page, "csrf"), "allow": allow}
        return ada.send("/oidc/authorize", {**form, **options.pop("changed", {})}, **options)

    # Nobody signed in: the person is sent to sign in first.
    assert Browser(at_provider, PROVIDER_HOST).send(path(begin())) == "login /login"

    # An address that was never confirmed signs nobody in anywhere.
    sign_in()
    answer = ada.send(path(begin()))
    assert query(answer)["error"] == "access_denied" and "code" not in query(answer), answer
    with closing(sqlite3.connect(database)) as db:
        db.execute("UPDATE users SET verified_at=?", (int(time.time()),))
        db.commit()
    sign_in()

    # An address or application that is not registered gets a page, no redirect.
    target = path(begin())
    for changed, reason in (("redirect_uri", "unknown_redirect"), ("client_id", "unknown_client")):
        wrong = dict(query(target), **{changed: "https://evil.example/cb"})
        assert ada.send("/oidc/authorize?" + urlencode(wrong), expected=400) == reason

    # Denied consent comes back as an error, and the application stays signed out.
    page = ada.send(path(begin()))
    assert "The site asks to" in page, page
    answer = decide(page, "deny")
    assert query(answer)["error"] == "access_denied", answer
    outcome = site.send(path(answer))
    assert outcome == "declined|unavailable", outcome
    assert site.send("/") == "signed out"

    # A forged consent: another proof, another site, or no session.
    page = ada.send(path(begin()))
    decide(page, "allow", changed={"csrf": "0" * 64}, expected=400)
    # The server itself refuses a post from another site.
    decide(page, "allow", headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}, expected=403)
    stranger = Browser(at_provider, PROVIDER_HOST)
    stranger.send("/oidc/authorize", {"request": field(page, "request"), "csrf": field(page, "csrf"), "allow": "allow"},
                  expected=400)

    # Allowed: the real client takes the code, checks the ID token and signs in.
    answer = decide(page, "allow")
    assert answer.startswith(CALLBACK + "?") and query(answer)["iss"] == issuer, answer
    assert site.send(path(answer)).startswith("signedIn|")
    subject, name, email = site.send("/").split("|")
    assert subject and (name, email) == ("Ada", "ada@example.test")
    # The consent was taken once.
    decide(page, "allow", expected=400)

    # The rest of the endpoints, spoken to directly as an application would.
    basic = {"Authorization": "Basic " + base64.b64encode(f"{CLIENT}:{SECRET.replace(' ', '+')}".encode()).decode()}

    def code(scope="openid profile email offline_access"):
        verifier = secrets.token_urlsafe(48)
        asked = {"client_id": CLIENT, "redirect_uri": CALLBACK, "response_type": "code", "scope": scope,
                 "state": "s", "nonce": "n", "code_challenge_method": "S256",
                 "code_challenge": encode(hashlib.sha256(verifier.encode()).digest())}
        answer = ada.send("/oidc/authorize?" + urlencode(asked))
        if not answer.startswith(CALLBACK):
            answer = decide(answer, "allow")
        return {"grant_type": "authorization_code", "code": query(answer)["code"],
                "redirect_uri": CALLBACK, "code_verifier": verifier}

    def token(form, expected=200, headers=basic):
        return json.loads(back.send("/oidc/token", form, expected, headers))

    def userinfo(value, expected=200):
        return json.loads(back.send("/oidc/userinfo", expected=expected, headers={"Authorization": "Bearer " + value}))

    wrong = {"Authorization": "Basic " + base64.b64encode(f"{CLIENT}:not the secret".encode()).decode()}
    form = code()
    assert token(form, 401, wrong)["error"] == "invalid_client"
    assert token(form, 401, {})["error"] == "invalid_client"
    assert token(dict(form, code_verifier="v" * 64), 400)["error"] == "invalid_grant"
    form = code()
    assert token(dict(form, redirect_uri=CALLBACK + "/other"), 400)["error"] == "invalid_grant"

    form = code()
    issued = token(form)
    header, claims = (decode(part) for part in issued["id_token"].split(".")[:2])
    assert (header["alg"], header["kid"]) == ("ES256", kid)
    assert (claims["iss"], claims["aud"], claims["sub"], claims["nonce"]) == (issuer, CLIENT, subject, "n")
    assert userinfo(issued["access_token"])["sub"] == subject
    assert userinfo(issued["id_token"], 401)["error"] == "invalid_token"
    assert userinfo(issued["refresh_token"], 401)["error"] == "invalid_token"
    # A code used twice ends what it gave.
    assert token(form, 400)["error"] == "invalid_grant"
    userinfo(issued["access_token"], 401)

    # A refresh token works once. A second use ends the newer one too.
    first = token(code("openid offline_access"))
    again = {"grant_type": "refresh_token", "refresh_token": first["refresh_token"]}
    # Scopes never grow: more than was given is refused, and the token still works.
    assert token(dict(again, scope="openid email"), 400)["error"] == "invalid_scope"
    # A scope that the provider does not know is dropped, not given.
    assert token(dict(again, scope="openid admin"))["scope"] == "openid"

    first = token(code())
    again = {"grant_type": "refresh_token", "refresh_token": first["refresh_token"]}
    second = token(again)
    assert token(again, 400)["error"] == "invalid_grant"
    userinfo(second["access_token"], 401)
    token(dict(again, refresh_token=second["refresh_token"]), 400)

    # Revocation takes the application's secret.
    third = token(code())
    back.send("/oidc/revoke", {"token": third["access_token"]}, 401, wrong)
    userinfo(third["access_token"])
    back.send("/oidc/revoke", {"token": third["access_token"]}, 200, basic)
    userinfo(third["access_token"], 401)

    # A spent refresh token still ends its grant when it is revoked.
    old = token(code())
    newer = token({"grant_type": "refresh_token", "refresh_token": old["refresh_token"]})
    back.send("/oidc/revoke", {"token": old["refresh_token"]}, 200, basic)
    userinfo(newer["access_token"], 401)

    # Only a registered address after signing out, and signing out ends the grant.
    asked = {"client_id": CLIENT, "post_logout_redirect_uri": SITE + "/", "state": "x"}
    nobody = Browser(at_provider, PROVIDER_HOST)
    assert nobody.send("/oidc/logout?" + urlencode(asked)) == "out " + SITE + "/?state=x"
    elsewhere = urlencode(dict(asked, post_logout_redirect_uri="https://evil.example/"))
    assert "evil.example" not in nobody.send("/oidc/logout?" + elsewhere)
    last = token(code())
    ada.send("/logout", {"csrf": ada.send("/login")})
    userinfo(last["access_token"], 401)
    token({"grant_type": "refresh_token", "refresh_token": last["refresh_token"]}, 400)
    assert ada.send("/oidc/authorize?" + urlencode(
        {"client_id": CLIENT, "redirect_uri": CALLBACK, "response_type": "code", "scope": "openid",
         "code_challenge_method": "S256", "code_challenge": "a" * 43})) == "login /login"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        for kind in ("vm", "standalone"):
            exercise(args.cli.resolve(), args.provider.resolve(), Path(temporary).resolve(), kind)
    print("oidc provider refusals: ok")


if __name__ == "__main__":
    main()
