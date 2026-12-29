"""Exercise passkeys on locked VM and standalone, with a device made of Python.

    python3 -B tests/passkeys.py KSCRIPT SERVICE [--browser]

Loopback only, with made-up people and an SQLite file of its own. --browser
also uses Chromium and its test device. It needs what browser_auth.py needs
for the same flag.
"""

import argparse
from contextlib import closing, contextmanager
from html import unescape
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import urlencode

from authenticator import Device, RSA
from browser_auth import configure, tls_front
from signed_in import Client, released, served


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/passkeys"
LIBRARIES = "auth service web query router http html middleware policy json routes component view"
HOST = "shop.example"
SITE = "https://" + HOST
PASSWORD = "fixture passphrase only"
POLICY = "default-src 'none'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
HIDDEN = """
interface Card { pincode: hidden string }
fn given(name: string): string => name == "name" ? "sesame"->hide() : name
fn facts(name: string): map {
    let card: Card = {pincode: "sesame"}
    return match name {
        "plain" => {plan: "free", pincode: card.pincode},
        "null" => {plan: null},
        "list" => {plan: [card.pincode]},
        "struct" => {plan: card},
        _ => {}
    }
}
"""
SUFFIX = ".exe" if os.name == "nt" else ""


def project(cli, work):
    """The example, locked and built. Gives the commands of the VM and the program."""
    shutil.copytree(EXAMPLE, work)
    (work / "public").mkdir()
    shutil.copy(ROOT / "libraries/kscript-auth/client/passkey.js", work / "public")
    deps = {}
    for lib in LIBRARIES.split():
        shutil.copytree(ROOT / "libraries" / ("kscript-" + lib), work / ("kscript-" + lib))
        deps["kscript/" + lib] = {"path": "kscript-" + lib}
    for lib, grant in (("auth", "service"), ("routes", "listen")):
        deps["kscript/" + lib][grant] = True
    (work / "kscript.json").write_text(json.dumps({
        "schemaVersion": 1, "dependencies": deps, "environments": {"local": {}},
        "http": {"origin": SITE, "referrerPolicy": ["same-origin"], "contentSecurityPolicy": [POLICY]}}), encoding="utf-8")
    exe = work / ("program" + SUFFIX)
    for args in (["lock", "main.kscript"], ["lock", "main.kscript", "--env", "local"], ["build", "main.kscript", "--out", exe, "--locked"]):
        result = subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=120)
        assert result.returncode == 0, result.stdout + result.stderr
    return [cli, "serve", "main.kscript", "--port", "0"], [exe, "--serve", "--listen", "127.0.0.1:0"]


class Page(Client):
    """A browser with the forms of the example."""

    def __init__(self, address, site=SITE):
        super().__init__(address, site)

    def open(self, path="/", expected=200):
        self.text = self.send(path, expected)
        self.keep()
        self.jar = {name: value for name, value in self.jar.items() if value}
        return self.text

    def options(self, action, path="/"):
        """What the script of the page would hand to the browser."""
        return unescape(re.search(f'action="{action}">\\s*<input type="hidden" data-passkey value="([^"]*)"', self.open(path))[1])

    def post(self, action, expected=200, path="/", **fields):
        proof = re.search(r'name="csrf" value="([a-f0-9]{64})"', self.open(path))[1]
        said = self.send(action, expected, "POST", urlencode({"csrf": proof, **fields}))
        self.keep()
        self.jar = {name: value for name, value in self.jar.items() if value}
        return said

    def sign_up(self, device, address, expected=200, **fields):
        answer = device.create(self.options("/sign-up"))
        self.post("/sign-up", expected, address=address, answer=answer, **fields)
        return self

    def sign_in(self, device, expected=200):
        self.post("/sign-in", expected, answer=device.get(self.options("/sign-in")))
        return self

    def names(self):
        return [unescape(name) for name in re.findall(r"<strong>([^<]*)</strong>", self.open())]


class Provider:
    def __init__(self, provider, root, **settings):
        self.root = root
        root.mkdir(mode=0o700)
        self.outbox = root / "outbox"
        self.outbox.mkdir(mode=0o700)
        self.settings = {"identity": str(root / "identity.sqlite"), "recoveryOutbox": str(self.outbox),
                         "accountMail": {"site": SITE, "from": "site@example.test"}, "passkeys": {"name": "Shop"}, **settings}
        self.exe = configure(provider, root / "service", {name: value for name, value in self.settings.items() if value is not None})

    def sql(self, query):
        with closing(sqlite3.connect(self.root / "identity.sqlite", timeout=10)) as connection:
            rows = connection.execute(query).fetchall()
            connection.commit()
            return rows

    def mails(self, kind):
        found = []
        for file in sorted(self.outbox.glob(f"ks-{kind}-*.json")):
            found.append(json.loads(file.read_text(encoding="utf-8")))
            file.unlink()
        return found


@contextmanager
def running(command, work, provider, errors):
    grants = ["--service", provider.exe, "--workers", "2", "--public", work / "public", *(["--locked"] if command[1] == "serve" else [])]
    with errors.open("w+b") as out, served([*command, *grants], work, out) as (address, lines):
        try:
            yield address, lines
        except AssertionError:
            time.sleep(0.5)
            print(*lines()[-5:], sep="\n")
            raise


def without_a_password(address, provider):
    phone, laptop = Device(SITE), Device(SITE, RSA)
    jo = Page(address).sign_up(phone, "jo@example.test", name="Jo")
    assert '<h1 id="address">jo@example.test</h1>' in jo.open() and jo.names() == ["Passkey"]
    # The page may use its own script and nothing else.
    assert "public, " not in jo.send("/static/passkey.js") and jo.send("/static/passkey.js").startswith("// kscript/auth")
    Page(address).sign_in(phone)
    # Without the script the field is empty, and nobody is in.
    guest = Page(address)
    guest.post("/sign-in", 403, answer="")
    guest.post("/sign-in", 413, answer="x" * 8193)
    assert "Create an account" in guest.open()

    # An answer works once, in the browser that asked, for what it asked.
    answer = phone.get(guest.options("/sign-in"))
    Page(address).post("/sign-in", 403, answer=answer)
    guest.post("/sign-in", answer=answer)
    replay = Page(address)
    replay.jar = dict(guest.jar)
    replay.post("/logout")
    replay.post("/sign-in", 403, answer=answer)
    # The wrong site, and somebody else's key.
    evil = Device("https://evil.example")
    evil.pair, evil.id, evil.handle = phone.pair, phone.id, phone.handle
    Page(address).sign_in(evil, 403)
    fake = Device(SITE)
    fake.id, fake.handle = phone.id, phone.handle
    Page(address).sign_in(fake, 403)
    # An address has one account. The answer is the one of any refusal.
    Page(address).sign_up(Device(SITE), "JO@example.test", 403)

    # A second one, of the RSA kind.
    jo.post("/ask-verify")
    (message,) = provider.mails("verify")
    code = message["code"]
    jo.post("/verify-address", path="/verify-address?code=" + code, code=code)
    jo.post("/passkeys", answer=laptop.create(jo.options("/passkeys")), name="Läptop <b>")
    assert jo.names() == ["Passkey", "Läptop <b>"]
    (notice,) = provider.mails("passkey-added")
    assert notice["address"] == "jo@example.test" and "code" not in notice and "link" not in notice
    first, second = re.findall(r'<li id="passkey-(\d+)">', jo.open())
    jo.post("/passkeys/rename", id=second, name="Laptop")
    jo.post("/passkeys/rename", 403, id=second, name="a\u202eb")
    jo.post("/passkeys/rename", 422, id=second, name="a" * 41)
    assert jo.names() == ["Passkey", "Laptop"]
    Page(address).sign_in(laptop)
    mallory = Page(address).sign_up(Device(SITE), "mallory@example.test")
    for wrong, status in ((first, 403), ("99999", 403), ("0", 422), ("-1", 422), ("", 422)):
        mallory.post("/passkeys/remove", status, id=wrong)
    jo.post("/passkeys/remove", id=first)
    jo.post("/passkeys/remove", 403, id=second)
    assert jo.names() == ["Laptop"], jo.text
    assert len(provider.mails("passkey-removed")) == 1
    Page(address).sign_in(phone, 403)

    # Ten minutes later a stolen cookie changes nothing. The passkey does.
    provider.sql("UPDATE browsers SET passkey_at=passkey_at-601")
    assert "Show my passkey" in jo.open()
    options = jo.options("/confirm")
    csrf = re.search(r'name="csrf" value="([a-f0-9]{64})"', jo.text)[1]
    for path, fields in (("/passkeys/rename", {"id": second, "name": "x"}), ("/passkeys/remove", {"id": second}), ("/delete", {})):
        jo.send(path, 403, "POST", urlencode({"csrf": csrf, **fields}))
    old = dict(jo.jar)
    jo.post("/confirm", answer=laptop.get(options))
    assert jo.jar != old and jo.names() == ["Laptop"]
    return jo, laptop


def lost(address, provider, jo, laptop):
    """The only passkey is gone. A mailbox alone does not open the account at once."""
    thief = Page(address)
    # The page asks for the address, and says the same for everybody.
    for name in ("nobody@example.test", "mallory@example.test"):
        thief.post("/ask-lost", path="/recover-account", address=name)
    assert provider.mails("recover") == []
    # Mallory never confirmed the address, so the mail has the link that needs no wait.
    assert [mail["address"] for mail in provider.mails("sign-in")] == ["mallory@example.test"]
    thief.post("/ask-lost", path="/recover-account", address="jo@example.test")
    (message,) = provider.mails("recover")
    links = [message[name].removeprefix(SITE) for name in ("link", "stop")]
    code, stop = (link.split("=")[1] for link in links)
    assert all(message[name] in message["text"] for name in ("link", "stop")) and "24 hours" in message["text"]
    assert "Come back" in thief.open(links[0])
    Page(address).open(links[0], 403)
    # Jo reads the mail elsewhere and says no.
    reader = Page(address)
    reader.post("/stop-recovery", path=links[1], code=stop)
    thief.open(links[0], 403)
    day = "UPDATE passkey_recoveries SET created_at=created_at-86400,opens_at=opens_at-86400,expires_at=expires_at-86400"
    # Nobody else can ask at once. Jo read the mail, so Jo can, and waits a day.
    for other in (thief, Page(address)):
        other.post("/ask-lost", path="/recover-account", address="jo@example.test")
    assert provider.mails("recover") == []
    mine = reader
    mine.post("/ask-lost", path="/recover-account", address="Jo@Example.test")
    (message,) = provider.mails("recover")
    link, code = message["link"].removeprefix(SITE), message["code"]
    provider.sql(day)
    thief.open(links[0], 403)
    new = Device(SITE)
    answer = new.create(mine.options("/recover-account", link))
    mine.post("/recover-account", path=link, code=code, answer=answer)
    assert len(provider.mails("passkey-recovered")) == 1
    # Everybody who was signed in is out.
    jo.open("/", 403)
    assert "Create an account" in jo.open()
    assert Page(address).sign_in(new).names() == ["Laptop", "Passkey"]
    owner = Page(address).sign_in(laptop)
    owner.post("/delete")
    Page(address).sign_in(new, 403)


def taken(address, provider):
    """A stranger used the address of Bo. The mailbox decides, and the stranger is out."""
    device, spare = Device(SITE), Device(SITE)
    stranger = Page(address).sign_up(device, "bo@example.test")
    stranger.post("/passkeys", answer=spare.create(stranger.options("/passkeys")), name="Spare")
    provider.mails("passkey-added")
    bo = Page(address)
    said = bo.post("/ask-lost", path="/recover-account", address="bo@example.test")
    assert Page(address).post("/ask-lost", path="/recover-account", address="nobody@example.test") == said != ""
    (message,) = provider.mails("sign-in")
    link, code = message["link"].removeprefix(SITE), message["code"]
    # Another browser gets nowhere, and opening the link does nothing yet.
    Page(address).post("/sign-in/mail", 403, path=link, code=code)
    bo.open(link)
    assert stranger.names() == ["Passkey", "Spare"]
    bo.post("/sign-in/mail", path=link, code=code)
    assert "bo@example.test" in bo.open() and bo.names() == []
    bo.post("/sign-in/mail", 403, path=link, code=code)
    stranger.open("/", 403)
    for gone in (device, spare):
        Page(address).sign_in(gone, 403)
    mine = Device(SITE)
    bo.post("/passkeys", answer=mine.create(bo.options("/passkeys")))
    # From here on the address is confirmed, and no mail takes the passkey away.
    Page(address).post("/ask-lost", path="/recover-account", address="bo@example.test")
    assert provider.mails("sign-in") == [] and len(provider.mails("recover")) == 1
    Page(address).sign_in(mine).post("/delete")


def with_a_password(address):
    al = Page(address)
    al.post("/register", address="al@example.test", password=PASSWORD)
    al.post("/login", address="al@example.test", password=PASSWORD)
    phone = Device(SITE)
    al.post("/passkeys", 403, answer=phone.create(al.options("/passkeys")), password="wrong")
    al.post("/passkeys", answer=phone.create(al.options("/passkeys")), password=PASSWORD, name="Phone")
    al = Page(address).sign_in(phone)
    assert 'name="password"' not in al.open()
    al.post("/passkeys/remove", id=re.search(r'<li id="passkey-(\d+)">', al.text)[1])
    assert al.names() == []


def wrong_settings(cli, provider, root, work):
    """The error names the setting to change, and a page never opens by accident."""
    shutil.copy(Path(__file__).with_suffix(".kscript"), work / "told.kscript")
    subprocess.run([cli, "lock", "told.kscript"], cwd=work, check=True, capture_output=True, timeout=60)
    exe = work / ("told" + SUFFIX)
    subprocess.run([cli, "build", "told.kscript", "--out", exe, "--locked"], cwd=work, check=True, capture_output=True, timeout=120)
    both = ("http.origin", "passkeys.site")
    for index, (settings, shop, number) in enumerate((
            ({}, ("options",), both),
            ({"passkeys": None}, ("kscript-services.json",), ("kscript-services.json",)),
            ({"passkeys": {"site": "https://other.example"}, "accountMail": None}, both, both),
            ({"passkeys": {"site": "http://localhost"}, "accountMail": None}, both, ("http://localhost",)))):
        place = Provider(provider, root / f"wrong-{index}", **settings)
        for command in ([cli, "run", "told.kscript", "--service", place.exe, "--locked"], [exe, "--service", place.exe]):
            result = subprocess.run(command, cwd=work, check=True, capture_output=True, timeout=60)
            lines = (json.loads(result.stdout)["result"]["output"] if command[0] == cli else result.stdout.decode()).splitlines()
            for line, names in zip(lines, (shop, number), strict=True):
                assert all(name in line for name in names), (settings, line)
                assert not re.search(r"[a-f0-9]{64}", line)


def kept_secret(cli, provider, root, work):
    """A hidden value never gets into the account, wherever it stands."""
    main = (work / "main.kscript").read_text(encoding="utf-8")
    plain = 'input->get("name", ""))?.setCookie'
    assert main.count(plain) == 1
    (work / "secret.kscript").write_text(main.replace(plain, 'given(input.name), facts: facts(input.name))?.setCookie') + HIDDEN, encoding="utf-8")
    exe = work / ("secret" + SUFFIX)
    for args in (["lock", "secret.kscript"], ["build", "secret.kscript", "--out", exe, "--locked"]):
        result = subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=120)
        assert result.returncode == 0, result.stdout + result.stderr
    for index, command in enumerate(([cli, "serve", "secret.kscript", "--port", "0"], [exe, "--serve", "--listen", "127.0.0.1:0"])):
        place = Provider(provider, root / f"secret-{index}")
        with running(command, work, place, root / "errors") as (address, lines):
            # Only texts are facts, so a list or a map makes no account.
            for name, status in (("plain", 200), ("null", 403), ("list", 403), ("struct", 403), ("name", 500), ("none", 200)):
                guest = Page(address)
                answer = Device(SITE).create(guest.options("/sign-up"))
                guest.post("/sign-up", status, address=f"{name}@example.test", answer=answer, name=name)
            told = "\n".join(lines())
        held = dict(place.sql("SELECT address, facts FROM users"))
        assert {key: json.loads(value) for key, value in held.items()} == {"plain@example.test": {"plan": "free"}, "none@example.test": {}}
        # The write-ahead log first: what SQLite takes out of it is then in the database, which is read after.
        for path in [*sorted(place.root.glob("identity*"), reverse=True), *place.outbox.iterdir()]:
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                # The log and its index go when the last connection closes.
                assert path.name.endswith(("-wal", "-shm")), path
                continue
            assert b"sesame" not in data and b"pincode" not in data, path
        assert "sesame" not in told and "pincode" not in told


def on_this_computer(cli, provider, root, work, chromium):
    """`kscript serve --env local --service local`, with nothing to set up."""
    cli = released(cli, provider, root / "bin")
    manifest = work / "kscript.json"
    kept = manifest.read_text(encoding="utf-8")
    command = [cli, "serve", "main.kscript", "--env", "local", "--port", "0", "--service", "local", "--public", work / "public"]
    with (root / "errors").open("w+b") as errors, served(command, work, errors) as (address, lines):
        site = f"http://localhost:{address[1]}"
        phone = Device(site)
        jo = Page(address, site).sign_up(phone, "jo@example.test")
        assert jo.names() == ["Passkey"]
        Page(address, site).sign_in(phone)
        other = Device("http://localhost:1.evil.example")
        other.pair, other.id, other.handle = phone.pair, phone.id, phone.handle
        Page(address, site).sign_in(other, 403)
        # A passkey needs a name, so the number of this computer gets a hint.
        Page(address, f"http://127.0.0.1:{address[1]}").send("/", 500)
        if chromium:
            in_chromium(site, "localhost")
    assert manifest.read_text(encoding="utf-8") == kept


def in_chromium(origin, host, port=None):
    config = dict(origin=origin, host=host, port=port, password=PASSWORD)
    subprocess.run(["node", ROOT / "tests/passkeys_browser.js"], input=json.dumps(config).encode(), timeout=120, check=True)


def main(cli, provider, root, chromium):
    commands = project(cli, root / "site")
    for index, command in enumerate(commands):
        place = Provider(provider, root / f"provider-{index}")
        with running(command, root / "site", place, root / "errors") as (address, lines):
            jo, laptop = without_a_password(address, place)
            lost(address, place, jo, laptop)
            taken(address, place)
            with_a_password(address)
            if chromium:
                folder = root / f"tls-{index}"
                folder.mkdir()
                with tls_front(HOST, address, folder) as port:
                    in_chromium(SITE, HOST, port)
            # The provider names the check that failed, and nothing else.
            told = [line for line in lines() if "LISTENING" not in line]
            assert not re.search(r"[A-Za-z0-9_-]{40}|@example", "\n".join(told)), told
    wrong_settings(cli, provider, root, root / "site")
    kept_secret(cli, provider, root, root / "site")
    if os.name != "nt":
        on_this_computer(cli, provider, root, root / "site", chromium)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        main(args.cli.resolve(), args.provider.resolve(), Path(directory).resolve(), args.browser)
    print("passkeys passed")
