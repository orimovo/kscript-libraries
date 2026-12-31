"""Exercise accounts, mailed links and the application's powers on locked VM and standalone.

    python3 -B tests/accounts.py KSCRIPT SERVICE [--browser]

Loopback only, with made-up people. --browser opens a mailed link from another
site in Chromium. It needs what browser_auth.py needs for the same flag.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlencode

from browser_auth import configure, tls_front
from web import listening


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/accounts"
HOST = "accounts.example.test"
ORIGIN = "https://" + HOST
NAME = "__Host-kscript"
PASSWORD = "fixture passphrase only"
SUFFIX = ".exe" if os.name == "nt" else ""
WEB = "auth service web query router http html middleware policy json routes component view"


class Receiver(BaseHTTPRequestHandler):
    """A mail service on loopback. It fails as often as `failures` says."""

    timeout = 5

    def log_message(self, *_):
        pass

    def do_POST(self):
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v3/mail/send" and self.headers["Authorization"] == "Bearer " + self.server.key
        failed = self.server.failures > 0
        self.server.failures -= failed
        self.send_response(503 if failed else 202)
        self.send_header("Content-Length", "0")
        self.end_headers()
        if not failed:
            self.server.received.append(message)


def project(cli, work, entry, sources, libraries, origin=None):
    """Locks and builds a program. Returns the commands for the VM and the executable."""
    work.mkdir()
    for name, text in sources.items():
        (work / name).write_text(text, encoding="utf-8", newline="\n")
    deps = {}
    for lib in libraries.split():
        shutil.copytree(ROOT / "libraries" / ("kscript-" + lib), work / ("kscript-" + lib))
        deps["kscript/" + lib] = {"path": "kscript-" + lib}
    for lib, grant in (("auth", "service"), ("sql", "service"), ("routes", "listen")):
        if "kscript/" + lib in deps:
            deps["kscript/" + lib][grant] = True
    (work / "kscript.json").write_text(json.dumps({
        "schemaVersion": 1, "http": {"referrerPolicy": ["same-origin"], **({"origin": origin} if origin else {})},
        "dependencies": deps}), encoding="utf-8")
    exe = work / ("program" + SUFFIX)
    for args in (["lock", entry], ["check", entry, "--locked"], ["build", entry, "--out", exe, "--locked"]):
        result = subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=120)
        assert result.returncode == 0, result.stdout + result.stderr
    return ([cli, "run", entry], [exe])


def powers(cli, provider, root):
    """accounts.test.kscript with the key, and the refusals without it."""
    source = Path(__file__).with_suffix(".test.kscript").read_text(encoding="utf-8")
    # No page is served here, and a site with accounts needs its address to build.
    commands = project(cli, root / "powers", "main.test.kscript", {"main.test.kscript": source}, "auth service http io", ORIGIN)
    refused = '''import "kscript/auth" as auth
import "kscript/io" as io
let accounts = auth.accounts(io.readText("accounts.key"))
let outcome = (accounts->count() >= 0 ? "allowed" : "") catch AuthService => "refused"
echo outcome
'''
    denied = project(cli, root / "refused", "refused.test.kscript", {"refused.test.kscript": refused}, "auth service http io", ORIGIN)
    for index, command in enumerate(commands):
        key = secrets.token_hex(32)
        keys = root / f"keys-{index}"
        keys.mkdir(mode=0o700)
        (keys / "accounts.key").write_text(key + "\n", encoding="utf-8")
        flags = ["--locked"] if not index else []
        identity = str(root / f"powers-{index}.sqlite")

        def run(command, access):
            config = {"identity": identity, **({"accounts": access} if access else {})}
            service = configure(provider, root / f"powers-provider-{index}", config)
            result = subprocess.run([*command, "--service", service, "--read", keys, *flags],
                                    cwd=root / ("powers" if command in commands else "refused"),
                                    capture_output=True, timeout=120)
            output = result.stdout + result.stderr
            assert key.encode() not in output and PASSWORD.encode() not in output
            assert result.returncode == 0, output
            text = result.stdout.decode()
            return (json.loads(text)["result"]["output"] if command[0] == cli else text).splitlines()[-1]

        digest = hashlib.sha256(key.encode()).hexdigest()
        every = ["read", "signIn", "manage", "import"]
        fields = ["email", "name", "facts", "createdAt", "updatedAt", "verifiedAt"]
        assert run(command, {"keyDigest": digest, "allow": every, "fields": fields}) == "accounts passed"
        assert run(denied[index], {"keyDigest": digest, "allow": ["read"]}) == "allowed"
        for access in (None, {"keyDigest": digest, "allow": every[1:]},
                       {"keyDigest": hashlib.sha256(b"x").hexdigest(), "allow": every}):
            assert run(denied[index], access) == "refused"


class Browser:
    """One cookie jar and what a browser adds to a request."""

    def __init__(self, address):
        self.address, self.cookie = address, None

    def send(self, path, fields=None, expected=200, **headers):
        sent = {"Host": HOST, "Sec-Fetch-Site": "same-origin" if fields is not None else "none"}
        if fields is not None:
            sent.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": ORIGIN})
        if self.cookie:
            sent["Cookie"] = NAME + "=" + self.cookie
        sent.update(headers)
        client = http.client.HTTPConnection(*self.address, timeout=20)
        client.request("GET" if fields is None else "POST", path, None if fields is None else urlencode(fields), sent)
        reply = client.getresponse()
        self.headers = reply.headers
        text = reply.read().decode()
        client.close()
        assert reply.status == expected, (path, expected, reply.status, text[:200])
        for cookie in reply.headers.get_all("Set-Cookie", []):
            assert "Path=/" in cookie and "Secure; HttpOnly; SameSite=Lax" in cookie
            self.cookie = cookie.split(";")[0].split("=", 1)[1] or None
        return text

    def proof(self, path="/"):
        return re.search(r'name="csrf" value="([a-f0-9]{64})"', self.send(path))[1]

    def post(self, path, expected=200, page="/", **fields):
        return self.send(path, dict(csrf=self.proof(page), **fields), expected)

    def open(self, link, expected=200, **fields):
        """Opens a mailed link and presses its button."""
        path, code = re.fullmatch(re.escape(ORIGIN) + r"(/[a-z-]+)\?code=([a-f0-9]{64})", link).groups()
        return self.post(path, expected, page=f"{path}?code={code}", code=code, **fields)


def password_minimum(provider, root):
    """Only the provider's file lowers the minimum, never below 8, and its start log says so."""
    folder = root / "minimum"
    folder.mkdir()
    exe = folder / ("kscript-services" + SUFFIX)
    shutil.copy2(provider, exe)
    settings = folder / "kscript-services.json"
    for minimum, code in ((7, "configuration"), (8, None)):
        settings.write_text(json.dumps({"identity": str(folder / "identity.sqlite"),
                                        "passwordMinimum": minimum}), encoding="utf-8")
        settings.chmod(0o600)
        result = subprocess.run([exe, "check"], stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=60)
        if code:
            assert result.returncode == 1 and f"({code})" in result.stderr, (result.returncode, result.stderr)
            # Settings that are refused are announced nowhere.
            assert "passwordMinimum" not in result.stderr, result.stderr
            asked = subprocess.run([exe], input=struct.pack("<II", 12, 8) + b"features",
                                   capture_output=True, timeout=60)
            assert asked.returncode == 1 and b"passwordMinimum" not in asked.stdout + asked.stderr, asked
        else:
            assert result.returncode == 0 and f"passwordMinimum is {minimum}" in result.stderr, result.stderr
    # A host does not show what the provider prints, so its features say it.
    features = struct.pack("<II", 12, 8) + b"features"
    result = subprocess.run([exe], input=features, capture_output=True, timeout=60)
    assert b"say:passwordMinimum is 8" in result.stdout, result.stdout


def open_from_webmail(address, folder, file, person, mail):
    with tls_front(HOST, address, folder) as port:
        config = dict(origin=ORIGIN, host=HOST, port=port, mail=str(file), address=person)
        with subprocess.Popen(["node", ROOT / "tests/accounts_link.js"], stdin=subprocess.PIPE) as page:
            try:
                page.stdin.write(json.dumps(config).encode())
                page.stdin.close()
                link = mail(person)
                file.with_suffix(".part").write_text(link, encoding="utf-8")
                file.with_suffix(".part").rename(file)
                assert page.wait(timeout=60) == 0
            finally:
                page.kill()


def exercise(cli, provider, root, chromium):
    sources = {name.name: name.read_text(encoding="utf-8") for name in EXAMPLE.glob("*.kscript")}
    # The shortest quiet time that the provider takes.
    assert sources["main.kscript"].count("idleSeconds = 172800") == 1
    sources["main.kscript"] = sources["main.kscript"].replace("idleSeconds = 172800", "idleSeconds = 300")
    commands = project(cli, root / "accounts", "main.kscript", sources, WEB, ORIGIN)
    # Each command has a receiver, a database and a provider of its own, so their waits overlap.
    def one(index, command):
        receiver = HTTPServer(("127.0.0.1", 0), Receiver)
        receiver.key, receiver.received, receiver.failures = "SG.fixture", [], 0
        threading.Thread(target=receiver.serve_forever, daemon=True).start()
        database, outbox = root / f"identity-{index}.sqlite", root / f"outbox-{index}"
        outbox.mkdir(mode=0o700)
        service = configure(provider, root / f"provider-{index}", {
            "identity": str(database), "recoveryOutbox": str(outbox),
            "accountMail": {"site": ORIGIN, "from": "accounts@example.test", "mailer": "accounts"},
            "mail": {"default": "accounts", "from": {"email": "accounts@example.test"},
                     "mailers": {"accounts": {"transport": "sendgrid", "key": receiver.key,
                                              "origin": f"http://127.0.0.1:{receiver.server_port}"}}}})
        flags = ["--locked"] if not index else []

        def db(query, *args):
            with closing(sqlite3.connect(database, timeout=10)) as connection:
                result = connection.execute(query, args).fetchall()
                connection.commit()
                return result

        def mail(to):
            """The one message on its way, and the link in it."""
            deadline = time.monotonic() + 20
            while not receiver.received:
                assert time.monotonic() < deadline
                time.sleep(0.02)
            message = receiver.received.pop(0)
            assert message["personalizations"] == [{"to": [{"email": to}]}]
            return re.search(r"https://\S+", message["content"][0]["value"])[0]

        def quiet():
            # Longer than a sender needs, so nothing was on its way.
            time.sleep(0.4)
            assert not receiver.received and not list(outbox.glob("*.json"))

        grants = ["--service", service, "--listen", "127.0.0.1:0", "--serve", "--workers", "2", *flags]
        with listening([*command, *grants], root / "accounts") as (_, address):
            jo, work = Browser(address), Browser(address)
            who = f"Jo{index}@example.test"
            account = {"address": who, "password": PASSWORD}
            jo.post("/register", 202, **account, name="Jo", city="Örebro")
            # A second sign-up says the same and changes nothing.
            jo.post("/register", 202, **account, name="Mallory")
            jo.post("/login", **account)
            page = jo.send("/")
            assert "Hello Jo" in page and "Örebro" in page and "Mallory" not in page
            (seconds,), = db("SELECT expires_at-unixepoch() FROM browsers WHERE user_id IS NOT NULL")
            assert 2591900 < seconds < 2592001
            # While another password is being checked, an imported one is asked again.
            (kept,), = db("SELECT password_hash FROM users")
            db("UPDATE users SET password_hash=?", "$2b$04$" + "a" * 53)
            db("INSERT INTO auth_attempts(digest,expires_at) VALUES('turn',unixepoch('subsec')+9)")
            attempts = db("SELECT count(*) FROM auth_attempts")
            later = Browser(address)
            later.post("/login", 429, **account)
            assert later.headers["Retry-After"] == "1"
            assert db("SELECT count(*) FROM auth_attempts") == attempts
            db("DELETE FROM auth_attempts WHERE digest='turn'")
            db("UPDATE users SET password_hash=?", kept)
            jo.post("/profile", name="Jo B", city="Umeå")
            page = jo.send("/")
            assert "Hello Jo B" in page and "Umeå" in page
            jo.send("/profile", {"csrf": "0" * 64, "name": "Mallory"}, 403)
            jo.send("/profile", {"csrf": jo.proof(), "name": "Mallory"}, 403, Origin="https://elsewhere.test")

            # Confirm the address. The button page alone does nothing.
            jo.send("/members", expected=403)
            jo.post("/ask-verify", 202)
            link = mail(who)
            jo.send(link.removeprefix(ORIGIN))
            jo.send("/members", expected=403)
            # A click elsewhere vouches for nobody. It may be somebody else's account.
            Browser(address).open(link, 403)
            jo.send("/members", expected=403)
            jo.open(link)
            assert jo.send("/members") == "Members"
            jo.open(link, 403)
            jo.post("/ask-verify", 202)
            quiet()

            # A mailed sign-in: once, in time, and only in the browser that asked.
            tablet, thief = Browser(address), Browser(address)
            tablet.post("/mail-login", 202, address="nobody@example.test")
            quiet()
            receiver.failures = 1
            tablet.post("/mail-login", 202, address=who.lower())
            deadline = time.monotonic() + 20
            while not list(outbox.glob("*.claim")) or receiver.failures:
                assert time.monotonic() < deadline
                time.sleep(0.02)
            claim, = outbox.glob("*.claim")
            # As if half a minute had passed since the refused try.
            claim.rename(outbox / (claim.name.split(".")[0] + ".1700000000.claim"))
            link = mail(who)
            # From webmail the first page only leads to the same address again.
            path = link.removeprefix(ORIGIN)
            elsewhere = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
            held = tablet.cookie
            assert 'name="csrf"' not in tablet.send(path, **elsewhere) and tablet.cookie == held
            tablet.send("/", expected=403, **elsewhere)
            thief.open(link, 403)
            tablet.open(link)
            assert "Hello Jo B" in tablet.send("/")
            Browser(address).open(link, 403)
            late = Browser(address)
            late.post("/mail-login", 202, address=who)
            link = mail(who)
            db("UPDATE codes SET expires_at=unixepoch()")
            late.open(link, 403)
            db("DELETE FROM codes")

            # Nobody learns from the time of an answer who has an account.
            def fastest(address_):
                times = []
                for _ in range(5):
                    guest = Browser(address)
                    proof = guest.proof()
                    start = time.monotonic()
                    guest.send("/mail-login", {"csrf": proof, "address": address_}, 202)
                    times.append(time.monotonic() - start)
                return min(times)
            known, unknown = fastest(who), fastest("nobody@example.test")
            assert known >= 0.05 and unknown >= 0.05 and abs(known - unknown) < 0.04, (known, unknown)
            for _ in range(5):
                mail(who)

            # Signed out after a quiet time, and everywhere at once.
            db("UPDATE browsers SET seen_at=seen_at-301 WHERE digest=?", hashlib.sha256(tablet.cookie.encode()).hexdigest())
            tablet.send("/", expected=403)
            assert tablet.cookie is None
            work.post("/login", **account)
            work.post("/logout-everywhere")
            assert work.cookie is None
            jo.send("/", expected=403)
            jo.post("/login", **account)

            # Another address. The old one hears of it, and works until the code is used.
            new = f"new{index}@example.test"
            work = Browser(address)
            work.post("/register", 202, address=f"alex{index}@example.test", password=PASSWORD)
            jo.post("/ask-address", 403, address=new, password="not the passphrase")
            quiet()
            jo.post("/ask-address", 202, address=new, password=PASSWORD)
            deadline = time.monotonic() + 20
            while len(receiver.received) < 2:
                assert time.monotonic() < deadline
                time.sleep(0.02)
            sent = {m["personalizations"][0]["to"][0]["email"]: m["content"][0]["value"] for m in receiver.received}
            receiver.received.clear()
            assert set(sent) == {who, new} and "code=" not in sent[who]
            link = re.search(r"https://\S+", sent[new])[0]
            assert who in jo.send("/")
            work.open(link, 403)
            jo.open(link)
            assert new in jo.send("/")

            # A reset link leads to a page of this site too.
            guest = Browser(address)
            guest.post("/recover", 202, address=new)
            guest.open(mail(new), password="recovered passphrase only")
            jo.send("/", expected=403)
            guest.post("/login", address=new, password="recovered passphrase only")

            guest.post("/delete", 403, password=PASSWORD)
            guest.post("/delete", password="recovered passphrase only")
            assert guest.cookie is None
            guest.post("/login", 403, address=new, password="recovered passphrase only")
            assert db("SELECT count(*) FROM users") == [(1,)]
            quiet()
            if chromium:
                open_from_webmail(address, root / f"provider-{index}", root / f"link-{index}",
                                  f"alex{index}@example.test", mail)
        receiver.shutdown()
        receiver.server_close()

    with ThreadPoolExecutor(len(commands)) as pool:
        list(pool.map(one, *zip(*enumerate(commands))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        password_minimum(args.provider.resolve(), root)
        powers(args.cli.resolve(), args.provider.resolve(), root)
        exercise(args.cli.resolve(), args.provider.resolve(), root, args.browser)
    print("accounts passed")
