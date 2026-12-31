"""Exercise named tokens, session values and the guest's basket on locked VM and standalone.

    python3 -B tests/sessions.py KSCRIPT SERVICE

Loopback only, with made-up people and SQLite files of its own.
"""

import argparse
from contextlib import closing
import hashlib
import hmac
import http.client
import json
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import urlencode

from accounts import project
from browser_auth import configure
from web import listening


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/basket"
HOST = "shop.example.test"
ORIGIN = "https://" + HOST
SESSION, GUEST = "__Host-kscript", "__Host-guest"
PASSWORD = "fixture passphrase only"
WEB = "auth service sql web query router http html middleware policy json routes component view"


def library(cli, provider, root, name="sessions"):
    """NAME.test.kscript with an account key."""
    root = root / name
    root.mkdir()
    source = Path(__file__).with_name(name + ".test.kscript").read_text(encoding="utf-8")
    commands = project(cli, root / "library", "main.test.kscript", {"main.test.kscript": source}, "auth service http io", ORIGIN)
    for index, command in enumerate(commands):
        key = secrets.token_hex(32)
        keys = root / f"keys-{index}"
        keys.mkdir(mode=0o700)
        (keys / "accounts.key").write_text(key, encoding="utf-8")
        database = root / f"library-{index}.sqlite"
        service = configure(provider, root / f"library-provider-{index}", {
            "identity": str(database),
            "accounts": {"keyDigest": hashlib.sha256(key.encode()).hexdigest(), "allow": ["manage"]}})
        result = subprocess.run([*command, "--service", service, "--read", keys, *([] if index else ["--locked"])],
                                cwd=root / "library", capture_output=True, timeout=120)
        output = (result.stdout + result.stderr).decode()
        assert result.returncode == 0, output
        assert PASSWORD not in output and "s3cret" not in output and not re.search("[0-9a-f]{64}", output)
        text = output if index else json.loads(result.stdout)["result"]["output"]
        assert text.splitlines()[-1] == name.replace("-", " ") + " passed"


class Browser:
    """A cookie jar and what a browser adds to a request."""

    def __init__(self, address):
        self.address, self.jar = address, {}

    def send(self, path, fields=None, expected=200, method=None, **headers):
        sent = {"Host": HOST, "Sec-Fetch-Site": "same-origin" if fields is not None else "none"}
        if fields is not None:
            sent.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": ORIGIN})
        if self.jar:
            sent["Cookie"] = "; ".join(f"{name}={value}" for name, value in self.jar.items())
        sent.update({name.replace("_", "-"): value for name, value in headers.items()})
        client = http.client.HTTPConnection(*self.address, timeout=20)
        client.request(method or ("GET" if fields is None else "POST"), path,
                       None if fields is None else urlencode(fields), {k: v for k, v in sent.items() if v is not None})
        reply = client.getresponse()
        text = reply.read().decode()
        client.close()
        assert reply.status == expected, (path, expected, reply.status, text[:200])
        for cookie in reply.headers.get_all("Set-Cookie", []):
            name, value = cookie.split(";")[0].split("=", 1)
            for flag in ("Path=/", "Secure", "HttpOnly", "SameSite=Lax"):
                assert flag in cookie.split("; "), cookie
            self.jar[name] = value
            if "Max-Age=0" in cookie:
                del self.jar[name]
        return text

    def page(self, path="/"):
        text = self.send(path)
        return {"theme": re.search('<html lang="en" class="([^"]*)"', text)[1],
                "note": (re.search('<p id="note">([^<]*)</p>', text) or [None, None])[1],
                "items": re.findall("<li>([^<]*)</li>", text), "text": text,
                "csrf": (re.search('name="csrf" value="([0-9a-f]{64})"', text) or [None, None])[1]}

    def post(self, path, expected=303, page="/", **fields):
        return self.send(path, dict(csrf=self.page(page)["csrf"], **fields), expected)


def shop(cli, provider, root):
    sources = {name.name: name.read_text(encoding="utf-8") for name in EXAMPLE.glob("*.kscript")}
    migrate = {name: sources[name] for name in ("basket.kscript", "migrate.kscript")}
    migrations = project(cli, root / "migrate", "migrate.kscript", migrate, "sql service")
    commands = project(cli, root / "shop", "main.kscript", sources, WEB, ORIGIN)
    for index, command in enumerate(commands):
        identity, database = root / f"identity-{index}.sqlite", root / f"shop-{index}.sqlite"
        flags = [] if index else ["--locked"]

        def service(folder, settings):
            return configure(provider, root / f"{folder}-{index}", settings)

        subprocess.run([*migrations[index], "--service", service("migrator", {"database": str(database)}), *flags],
                       cwd=root / "migrate", check=True, capture_output=True, timeout=60)

        def db(query, *args, file=identity):
            with closing(sqlite3.connect(file, timeout=10)) as connection:
                result = connection.execute(query, args).fetchall()
                connection.commit()
                return result

        def rows():
            return [db(f"SELECT count(*) FROM {table}")[0][0]
                    for table in ("browsers", "session_values", "spent_guests", "auth_attempts", "sessions", "tokens")]

        config = {"identity": str(identity), "database": str(database), "tokens": {"maxSeconds": 86400 * 365}}
        grants = ["--service", service("provider", config), "--listen", "127.0.0.1:0", "--serve", "--workers", "2", *flags]
        with listening([*command, *grants], root / "shop") as (_, address):
            # Whoever only looks leaves nothing behind, also not a crowd.
            for _ in range(40):
                Browser(address).page()
            jo = Browser(address)
            jo.page()
            assert rows() == [0] * 6 and db("SELECT count(*) FROM items", file=database) == [(0,)]

            # A theme, a message for one page, and a basket.
            jo.post("/theme", theme="dark")
            first = jo.page()
            assert first["theme"] == "dark" and first["note"]
            jo.post("/basket", item="tea & <milk>")
            second = jo.page()
            assert second["note"] == "" and second["items"] == ["tea &amp; &lt;milk&gt;"]
            assert rows()[:2] == [1, 1]
            assert Browser(address).page()["items"] == []
            lasting = jo.jar[GUEST]
            (owner,), = db("SELECT owner FROM items", file=database)
            assert owner != lasting and re.fullmatch("[0-9a-f]{64}", owner)
            # A form on another site comes without the cookies. It takes nothing away.
            jar, jo.jar = jo.jar, {}
            jo.send("/basket", {"csrf": second["csrf"], "item": "x"}, 403, Origin="https://elsewhere.test", Sec_Fetch_Site="cross-site")
            assert jo.jar == {}
            jo.jar = jar

            # The session ends, and the basket is still there.
            jo.jar.pop(SESSION)
            assert jo.page()["items"] == second["items"] and jo.page()["theme"] == "light"
            jo.post("/theme", theme="dark")

            # Signing in moves the basket and the theme, in one request.
            account = {"address": f"jo{index}@example.test", "password": PASSWORD}
            jo.post("/register", **account)
            guest = dict(jo.jar)
            jo.post("/login", **account)
            page = jo.page()
            assert page["theme"] == "dark" and page["items"] == second["items"] and page["note"]
            assert jo.jar[GUEST] == lasting and account["address"] in page["text"]
            (subject,), = db("SELECT subject FROM users")
            assert db("SELECT DISTINCT owner FROM items", file=database) == [(subject,)]
            # The guest's secret is spent, whoever kept a copy of it.
            stale = Browser(address)
            stale.jar = guest
            stale.send("/", expected=403)
            assert SESSION not in stale.jar

            # A token for a program, made with the password and shown once.
            assert "never used" not in jo.send("/tokens")
            jo.post("/tokens", 403, page="/tokens", name="deploy", password="not the passphrase")
            made = jo.post("/tokens", 200, page="/tokens", name="deploy", password=PASSWORD)
            token = re.search("<code>([0-9a-f]{64})</code>", made)[1]
            listed = jo.send("/tokens")
            assert "never used" in listed and token not in listed
            (end,), = db("SELECT expires_at/1000-unixepoch() FROM tokens")
            assert 86400 * 364 < end <= 86400 * 365

            # One handler for the browser and the program.
            program = Browser(address)
            bearer = {"Authorization": "Bearer " + token, "Sec_Fetch_Site": None}
            names = json.loads(jo.send("/api/basket"))
            assert names == ["tea & <milk>"] == json.loads(program.send("/api/basket", **bearer))
            assert not program.jar and "last used at" in jo.send("/tokens")
            program.send("/api/basket", {"item": "from a script"}, 204, Origin=None, **bearer)
            proof = jo.page()["csrf"]
            jo.send("/api/basket", {"item": "from the page"}, 204, X_CSRF_Token=proof)
            assert len(json.loads(jo.send("/api/basket"))) == 3
            for headers in ({}, {"X_CSRF_Token": "0" * 64}, {"X_CSRF_Token": proof, "Origin": "https://elsewhere.test"},
                            {"X_CSRF_Token": proof, "Sec_Fetch_Site": "cross-site"}, {"X_CSRF_Token": proof, "Origin": None}):
                # `kscript/routes` refuses a change of another site before the guards.
                jo.send("/api/basket", {"item": "x"}, 403 if headers.get("Sec_Fetch_Site") == "cross-site" else 401, **headers)
            for headers in ({"Sec_Fetch_Site": "cross-site"}, bearer):
                jo.send("/api/basket", expected=401, **headers)
            program.send("/api/basket", expected=401, Authorization="Bearer " + "0" * 64)
            program.send("/api/basket", expected=401)
            assert len(json.loads(jo.send("/api/basket"))) == 3

            # A guard on a group: only for a confirmed address, with either credential.
            jo.send("/offers", expected=403)
            db("UPDATE users SET verified_at=1")
            assert account["address"] in jo.send("/offers") == program.send("/offers", **bearer)

            # The token outlives the session that made it, until somebody ends it.
            other = Browser(address)
            other.post("/login", **account)
            jo.post("/logout")
            program.send("/api/basket", **bearer)
            assert jo.page()["items"] == [] and jo.page()["theme"] == "light"
            (number,), = db("SELECT id FROM tokens")
            other.post("/tokens/end", 403, page="/tokens", id=number + 1)
            other.post("/tokens/end", page="/tokens", id=number)
            program.send("/api/basket", expected=401, **bearer)

            # The end of a guest is inside the secret, and only the provider can write it.
            (key,), = db("SELECT value FROM settings WHERE name='guest_key'")

            def secret(key, seconds):
                signed = secrets.token_bytes(16) + (int(time.time()) + seconds).to_bytes(4, "big")
                return (signed + hmac.digest(key.encode(), b"kscript.auth.guest.v1\0" + signed, "sha256")[:12]).hex()

            for value, expected in ((secret(key, 60), 200), (secret(key, -1), 403), (secret("0" * 64, 60), 403)):
                visitor = Browser(address)
                visitor.jar = {SESSION: value}
                visitor.send("/", expected=expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        library(args.cli.resolve(), args.provider.resolve(), root)
        library(args.cli.resolve(), args.provider.resolve(), root, "session-values")
        shop(args.cli.resolve(), args.provider.resolve(), root)
    print("sessions passed")
