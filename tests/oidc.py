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
from urllib.parse import urlencode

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

def exercise(cli, provider, root):
    idp = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    idp.issuer = f"http://127.0.0.1:{idp.server_port}"
    idp.signer = Signer(root)
    threading.Thread(target=idp.serve_forever, daemon=True).start()

    source = (EXAMPLE / "main.kscript").read_text(encoding="utf-8")
    commands = programs(cli, root / "site", "site", source,
                        "oidc service web query router http html middleware policy json routes",
                        "oidc", listening="routes")
    settings = {"identity": str(root / "accounts.sqlite"), "oidc": {
        "issuer": idp.issuer, "clientId": CLIENT, "clientSecret": SECRET,
        "redirectUri": ORIGIN + "/auth/callback", "postLogoutRedirectUri": ORIGIN + "/"}}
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

    post = {"Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
    signed_out = "<p>Signed out</p>"

    # Sign-in arrives with the login routes, so seed the provider's own store.
    def session():
        value = secrets.token_hex(32)
        with closing(sqlite3.connect(root / "accounts.sqlite")) as database:
            database.execute("INSERT INTO oidc_sessions VALUES (?,?,?,?,?,?,?)",
                             (hashlib.sha256(value.encode()).hexdigest(), CLIENT, idp.issuer,
                              "player-1", "Ada", "", int(time.time()) + 600))
            database.commit()
        return "__Host-oidc-session=" + value

    def token(cookie):
        value, = HEX.findall(request("/", cookie)[0])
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
                            {"Origin": "null"}, {"Origin": "null", "Sec-Fetch-Site": "same-site"}):
                request(path, cookie, form, expected=403, **headers)
            request(path, cookie, urlencode({"csrf": "0" * 64}), expected=403, **post)
            request(path, "", form, expected=403, **post)
            # What a browser sends from a page with `Referrer-Policy: no-referrer`.
            request(path, cookie, form, Origin="null", **{"Sec-Fetch-Site": "same-origin"})
            assert request("/", cookie)[0] == signed_out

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
    idp.shutdown()
    idp.server_close()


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
