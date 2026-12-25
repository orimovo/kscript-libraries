"""Make the sign-in pages with `kscript make auth`, and use them like a person.

    python3 -B tests/make_auth.py KSCRIPT SERVICE

Every kind of pages runs on the locked VM and as a built program. Loopback
only, with made-up people and an SQLite file of its own.
"""

import argparse
from html.parser import HTMLParser
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlencode, urljoin, urlsplit

from authenticator import Device
import newer
from passkeys import POLICY, PASSWORD, SITE, Provider, running
from signed_in import LINK, Client, released, served


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import catalog

SUFFIX = ".exe" if os.name == "nt" else ""
OTHER = "another fixture passphrase"


class Forms(HTMLParser):
    """The forms of a page by their action, with the fields a browser would send."""

    def __init__(self, page):
        super().__init__()
        self.forms, self.form, self.alerts = [], None, 0
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.alerts += attrs.get("role") == "alert"
        if tag == "form":
            self.form = {"action": attrs["action"], "method": attrs.get("method", "get"), "fields": {}, "options": None}
            self.forms.append(self.form)
        elif tag == "input" and self.form is not None:
            if "data-passkey" in attrs:
                self.form["options"] = attrs["value"]
            elif "name" in attrs and "disabled" not in attrs:
                self.form["fields"][attrs["name"]] = attrs.get("value") or ""

    def handle_endtag(self, tag):
        if tag == "form":
            self.form = None


class Person(Client):
    """A browser that opens pages, fills their forms in and follows redirects."""

    def __init__(self, address, site=SITE):
        super().__init__(address, site)

    def fetch(self, path, method="GET", body=None, **headers):
        sent = {"Host": self.host, "Sec-Fetch-Site": "same-origin", "Accept": "text/html"}
        if method == "POST":
            sent |= {"Origin": self.site, "Content-Type": "application/x-www-form-urlencoded"}
        sent |= {name.replace("_", "-"): value for name, value in headers.items()}
        if self.jar:
            sent["Cookie"] = "; ".join(f"{name}={value}" for name, value in self.jar.items())
        client = http.client.HTTPConnection(*self.address, timeout=20)
        client.request(method, path, body, sent)
        reply = client.getresponse()
        self.text, self.status, self.headers = reply.read().decode(), reply.status, reply.headers
        client.close()
        self.cookies = reply.headers.get_all("Set-Cookie", [])
        self.keep()
        self.jar = {name: value for name, value in self.jar.items() if value}
        self.path = path
        if self.status == 303:
            return self.fetch(reply.headers["Location"])
        self.page = Forms(self.text)
        return self

    def open(self, path, expected=200, **headers):
        self.fetch(path, **headers)
        assert self.status == expected, (path, self.status, self.text[:400])
        return self

    def form(self, action, index=0):
        found = [form for form in self.page.forms if form["action"] == action]
        assert found, (action, self.path, self.text)
        return found[index]

    def send_form(self, action, expected=200, index=0, **fields):
        """Fills in the form of the page that is open, and sends it."""
        form = self.form(action, index)
        self.fetch(action, form["method"].upper(), urlencode(form["fields"] | fields))
        assert self.status == expected, (action, self.status, self.text[:400])
        return self

    def is_out(self):
        """The session ended somewhere else. The page says so once."""
        self.open("/account", 403)
        return not self.jar and not self.page.forms and self.open("/account").path == "/sign-in"

    def has(self, *actions):
        return set(actions) <= {form["action"] for form in self.page.forms}


class Project:
    """An empty folder, or one with what a person had."""

    def __init__(self, cli, work, manifest=None, **files):
        self.cli, self.work = cli, work
        work.mkdir()
        self.write("kscript.json", json.dumps(manifest or {"schemaVersion": 1}))
        for name, text in files.items():
            self.write(name + ".kscript", text)

    def write(self, name, text):
        (self.work / name).write_text(text, encoding="utf-8")

    def tool(self, *args, code=None, cwd=None, env=None):
        result = subprocess.run([self.cli, *args], cwd=cwd or self.work, env={**os.environ, **(env or {})}, capture_output=True, timeout=180)
        told = json.loads(result.stdout) if result.stdout else {}
        if code is None:
            assert result.returncode == 0, (args, result.stdout, result.stderr)
            return told.get("result")
        assert result.returncode and told["diagnostics"][0]["code"] == code, (args, told)
        return told["diagnostics"][0]

    def files(self):
        return {p.relative_to(self.work).as_posix(): None if p.is_dir() else os.readlink(p) if p.is_symlink() else p.read_bytes()
                for p in self.work.rglob("*")}

    def manifest(self):
        return json.loads((self.work / "kscript.json").read_text(encoding="utf-8"))


def ready(cli, work, *flags):
    """The pages in a new project, tested, locked and built for a site."""
    project = Project(cli, work)
    planned = project.tool("make", "auth", *flags, "--dry-run")
    assert set(project.files()) == {"kscript.json"} and planned["dryRun"]
    # Without a yes it adds no package and gives no right.
    project.tool("make", "auth", *flags, code="KS_MAKE")
    assert set(project.files()) == {"kscript.json"}
    made = project.tool("make", "auth", *flags, "--add")
    assert planned | {"dryRun": False} == made and made["connect"] is None and not made["change"]
    assert set(made["files"]) <= set(project.files())
    text = "".join((work / name).read_text(encoding="utf-8") for name in made["files"])
    assert "make:" not in text and ("/api/me" in text) == ("--api" in flags)
    # A page holds no code that decides about a session.
    assert not re.search(r"\bdigest\(|sha256|Sec-Fetch|headers->|\bcookies?->", text)
    # The person says which rights a run has, and nothing else asks for one.
    manifest = project.manifest()
    rights = {(name, key) for name, dep in manifest["dependencies"].items() for key in dep if key not in ("path", "pin")}
    assert rights == {("kscript/auth", "service"), ("kscript/routes", "listen")}
    assert project.tool("test")["failed"] == 0
    project.write("kscript.json", json.dumps(manifest | {"http": manifest["http"] | {"origin": SITE}}))
    exe = work / ("program" + SUFFIX)
    for args in (["lib", "get"], ["lock", "main.kscript"], ["lock", "main.kscript", "--env", "local"], ["build", "main.kscript", "--out", exe, "--locked"]):
        project.tool(*args)
    (work / "public").mkdir(exist_ok=True)
    return project, ([cli, "serve", "main.kscript", "--port", "0"], [exe, "--serve", "--listen", "127.0.0.1:0"])


def link(message, key="link"):
    """The path of a mailed link."""
    parts = urlsplit(message[key])
    return parts.path + "?" + parts.query


def sign_up(address, name, password=PASSWORD):
    person = Person(address).open("/sign-up")
    person.send_form("/sign-up", address=name, name="Jo <b>", password=password)
    return person


def sign_in(address, name, password=PASSWORD):
    person = Person(address).open("/sign-in")
    person.send_form("/sign-in", address=name, password=password)
    assert person.path == "/account" and name in person.text
    return person


def refused_page(person, action, secret, expected=422, **fields):
    """The form comes back with what was typed, a reason, and no password."""
    person.send_form(action, expected, **fields)
    assert person.has(action) and person.page.alerts and secret not in person.text, (person.path, person.text)
    shown = person.form(action)["fields"]
    assert shown["csrf"] and all(shown[name] == "" for name in shown if name in ("password", "current"))
    return shown


def with_passwords(address, provider, api):
    # Nobody is signed in, so the account is not there.
    assert Person(address).open("/account").path == "/sign-in"
    jo = Person(address).open("/sign-up")
    shown = refused_page(jo, "/sign-up", "brief-1", address="jo@example.test", name='Jo "<b>', password="brief-1")
    assert shown["address"] == "jo@example.test" and shown["name"] == 'Jo "<b>' and "<b>" not in jo.text
    refused_page(jo, "/sign-up", PASSWORD, address="not an address", password=PASSWORD)
    # The page that came back works, with the proof that it holds.
    jo.send_form("/sign-up", address="jo@example.test", name="Jo <b>", password=PASSWORD)
    first = jo.text
    assert sign_up(address, "JO@example.test", OTHER).text == first
    assert len(provider.sql("SELECT 1 FROM users")) == 1

    guest = Person(address).open("/sign-in")
    for name, password in (("jo@example.test", OTHER), ("nobody@example.test", PASSWORD), ("jo@example.test", "x" * 1025), ("jo@example.test", "")):
        refused_page(guest, "/sign-in", password or "\0", address=name, password=password)
    told = [guest.open("/sign-in").send_form("/sign-in", 422, address=name, password=OTHER).text for name in ("jo@example.test", "nobody@example.test")]
    plain = [re.sub(r"[a-f0-9]{64}|(jo|nobody)@example.test", "", text) for text in told]
    assert plain[0] == plain[1]
    jo = sign_in(address, "jo@example.test")
    assert "<b>" not in jo.text and jo.has("/account/verify", "/sign-out")
    # A signed-in person has no use for these.
    assert all(jo.open(path).path == "/account" for path in ("/sign-in", "/sign-up"))
    assert not jo.open("/forgot-password").page.forms

    # A form without the proof, with a wrong one, and from another site.
    jo.open("/account")
    for field, more in ({"csrf": ""}, {}), ({"csrf": "0" * 64}, {}), ({}, {"Origin": "https://evil.example"}):
        body = urlencode(jo.form("/sign-out")["fields"] | field)
        jo.fetch("/sign-out", "POST", body, **more)
        # Such a form signs nobody out, not even by a cookie in its answer.
        assert jo.status == 403 and jo.cookies == [] and not jo.page.forms
        assert jo.open("/account").path == "/account"

    # The address.
    jo.send_form("/account/verify")
    (message,) = provider.mails("verify")
    mailed = Person(address)
    mailed.jar = dict(jo.jar)
    # A link of a web mail finds the person signed in. Opening it confirms nothing.
    mailed.open(link(message), **LINK)
    assert mailed.form("/verify-address")["method"] == "post"
    assert jo.open("/account", **LINK).has("/account/verify", "/sign-out") and not jo.cookies
    # Somebody whose cookie stayed at home gets a button first, and no other cookie.
    away = Person(address).open(link(message), **LINK)
    assert away.form("/verify-address")["method"] == "get" and not away.cookies
    away.jar = dict(jo.jar)
    away.open("/verify-address?" + urlencode(away.form("/verify-address")["fields"]))
    assert away.form("/verify-address")["method"] == "post"
    mailed.send_form("/verify-address")
    assert mailed.path == "/account" and not mailed.has("/account/verify")
    jo.open(link(message)).send_form("/verify-address", 403)
    stranger = Person(address).open(link(message))
    assert not stranger.page.forms

    # The password.
    jo.open("/account/password")
    refused_page(jo, "/account/password", OTHER, current=OTHER, password=OTHER)
    refused_page(jo, "/account/password", PASSWORD, current=PASSWORD, password="brief-1")
    jo.send_form("/account/password", current=PASSWORD, password=OTHER)
    assert jo.open("/account").path == "/sign-in"
    sign_in(address, "jo@example.test", OTHER)

    # A forgotten one. The same words for an address that nobody has.
    told = []
    for name in ("jo@example.test", "nobody@example.test"):
        told.append(Person(address).open("/forgot-password").send_form("/forgot-password", address=name).text)
    assert told[0] == told[1]
    (message,) = mails(provider)
    # The link stays good when somebody is signed in, and the page says to sign out.
    assert not sign_in(address, "jo@example.test", OTHER).open(link(message)).page.forms
    reader = Person(address).open(link(message))
    code = reader.form("/reset-password")["fields"]["code"]
    assert code and refused_page(reader, "/reset-password", "brief-1", password="brief-1")["code"] == code
    reader.send_form("/reset-password", password=PASSWORD)
    refused_page(Person(address).open(link(message)), "/reset-password", OTHER, password=OTHER)
    Person(address).open("/sign-in").send_form("/sign-in", 422, address="jo@example.test", password=OTHER)
    jo, al = sign_in(address, "jo@example.test"), sign_in(address, "jo@example.test")

    # Out, here and everywhere.
    jo.send_form("/sign-out")
    assert jo.path == "/sign-in" and al.open("/account").path == "/account"
    jo = sign_in(address, "jo@example.test")
    jo.send_form("/sign-out", index=1)
    assert al.is_out()

    if api:
        tokens(address)
    jo = sign_in(address, "jo@example.test").open("/account/delete")
    refused_page(jo, "/account/delete", OTHER, password=OTHER)
    jo.send_form("/account/delete", password=PASSWORD)
    assert provider.sql("SELECT 1 FROM users") == []
    assert jo.open("/account").path == "/sign-in"


def mails(provider):
    """The mails that are there, whatever their kind is called."""
    found = []
    for file in sorted(provider.outbox.glob("ks-*.json")):
        found.append(json.loads(file.read_text(encoding="utf-8")))
        file.unlink()
    return found


def call(address, path, body=None, token=None, method=None):
    """A program without a browser."""
    client = http.client.HTTPConnection(*address, timeout=20)
    headers = {"Host": SITE.split("//")[1]}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body)
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    client.request(method or ("GET" if body is None else "POST"), path, body, headers)
    reply = client.getresponse()
    text = reply.read().decode()
    client.close()
    return reply.status, text


def tokens(address):
    good = {"address": "jo@example.test", "password": PASSWORD, "name": "Laptop <b>"}
    for change, status in (({"password": OTHER}, 403), ({"address": "nobody@example.test"}, 403), ({"password": None}, 422),
                           ({"password": [PASSWORD]}, 422), ({"password": {"password": PASSWORD}}, 422), ({"password": ""}, 422),
                           ({"address": "x"}, 422), ({"name": "x" * 65}, 422), ({"name": "x" * 100000}, 422)):
        found, text = call(address, "/api/tokens", good | change)
        assert found == status and PASSWORD not in text and OTHER not in text, (change, found, text[:300])
    status, text = call(address, "/api/tokens", good)
    made = json.loads(text)
    assert status == 200 and set(made) == {"token", "expiresAt"}, text
    status, text = call(address, "/api/me", token=made["token"])
    assert status == 200 and json.loads(text) == {"address": "jo@example.test", "name": "Jo <b>"}
    for wrong in (None, "", "0" * 64, made["token"][:-1]):
        assert call(address, "/api/me", token=wrong)[0] == 401
    jo = sign_in(address, "jo@example.test").open("/account/tokens")
    assert made["token"] not in jo.text and "<b>" not in jo.text
    refused_page(jo, "/account/revoke-token", "\0", id="99999999")
    jo.send_form("/account/revoke-token")
    assert jo.path == "/account/tokens" and not jo.has("/account/revoke-token")
    assert call(address, "/api/me", token=made["token"])[0] == 401


def answer(person, action, device, index=0):
    """What public/passkey.js puts in the form."""
    options = person.form(action, index)["options"]
    return device.create(options) if "create" in json.loads(options) else device.get(options)


def with_passkeys(address, provider, api):
    assert Person(address).open("/account").path == "/sign-in"
    script = Person(address).open("/static/passkey.js")
    assert script.text == (ROOT / "libraries/kscript-auth/client/passkey.js").read_text(encoding="utf-8")
    phone, laptop = Device(SITE), Device(SITE)
    jo = Person(address).open("/sign-up")
    assert jo.headers["Content-Security-Policy"] == POLICY and not any("password" in form["fields"] for form in jo.page.forms)
    shown = refused_page(jo, "/sign-up", "\0", address="jo", name="Jo", answer="")
    assert shown["address"] == "jo" and jo.form("/sign-up")["options"]
    # The page that came back asks for a passkey too.
    jo.send_form("/sign-up", address="jo@example.test", name="Jo <b>", answer=answer(jo, "/sign-up", phone))
    assert jo.path == "/account" and "jo@example.test" in jo.text and "<b>" not in jo.text
    taken = Person(address).open("/sign-up")
    refused_page(taken, "/sign-up", "\0", address="JO@example.test", answer=answer(taken, "/sign-up", Device(SITE)))
    guest = Person(address).open("/sign-in")
    refused_page(guest, "/sign-in", "\0", answer="")
    refused_page(guest, "/sign-in", "\0", 413, answer="x" * 8193)
    guest.send_form("/sign-in", answer=answer(guest, "/sign-in", phone))
    assert guest.path == "/account"

    # Passkeys of the account.
    refused_page(jo, "/account/remove-passkey", "\0")
    jo.send_form("/account/add-passkey", name="Laptop", answer=answer(jo, "/account/add-passkey", laptop))
    jo.send_form("/account/rename-passkey", 422, index=1, name="")
    jo.open("/account").send_form("/account/rename-passkey", index=1, name="Old <i>")
    assert jo.form("/account/rename-passkey", 1)["fields"]["name"] == "Old <i>" and "<i>" not in jo.text
    jo.send_form("/account/remove-passkey", index=0)
    assert len([form for form in jo.page.forms if form["action"] == "/account/remove-passkey"]) == 1
    Person(address).open("/sign-in").send_form("/sign-in", 422, answer="{}")
    gone = Person(address).open("/sign-in")
    gone.send_form("/sign-in", 422, answer=answer(gone, "/sign-in", phone))
    provider.mails("passkey-added"), provider.mails("passkey-removed")

    jo.send_form("/account/verify")
    (message,) = provider.mails("verify")
    jo.open(link(message)).send_form("/verify-address")
    assert jo.path == "/account" and not jo.has("/account/verify")

    # Ten minutes later a stolen cookie changes nothing, and the passkey does.
    changes = ("/account/add-passkey", "/account/rename-passkey", "/account/remove-passkey", "/account/delete")
    old = {action: dict(jo.form(action)["fields"]) for action in changes}
    provider.sql("UPDATE browsers SET passkey_at=passkey_at-601, signed_at=signed_at-601") if signed_at(provider) else provider.sql("UPDATE browsers SET passkey_at=passkey_at-601")
    jo.open("/account")
    assert not any(jo.has(action) for action in changes)
    for action, fields in old.items():
        jo.fetch(action, "POST", urlencode(fields | {"name": "Mine", "answer": ""}))
        assert jo.status == 422, action
    if api:
        jo.open("/account/tokens")
        assert not jo.has("/account/make-token")
    jo.open("/account").send_form("/account/confirm", answer=answer(jo, "/account/confirm", laptop))
    assert jo.path == "/account" and jo.has(*changes)

    if api:
        jo.open("/account/tokens")
        jo.send_form("/account/make-token", 422, name="")
        jo.send_form("/account/make-token", name="Laptop <b>")
        token = re.search(r"<code>([^<]+)</code>", jo.text)[1]
        assert "<b>" not in jo.text and token not in jo.open("/account/tokens").text
        assert json.loads(call(address, "/api/me", token=token)[1])["address"] == "jo@example.test"
        assert call(address, "/api/tokens", {"address": "jo@example.test", "password": PASSWORD})[0] == 404
        jo.send_form("/account/revoke-token")
        assert call(address, "/api/me", token=token)[0] == 401

    recovery(address, provider, jo, laptop)
    taken_address(address, provider)


def signed_at(provider):
    return any(row[1] == "signed_at" for row in provider.sql("PRAGMA table_info(browsers)"))


def recovery(address, provider, jo, laptop):
    """The passkey is gone. The mailbox opens the account after a day."""
    ago = "UPDATE passkey_recoveries SET created_at=created_at-86400,opens_at=opens_at-86400,expires_at=expires_at-86400"
    asked = [Person(address).open("/recover-account") for _ in range(2)]
    refused_page(asked[0], "/lost-passkey", "\0", address="x")
    told = [person.send_form("/lost-passkey", address=name).text for person, name in zip(asked, ("nobody@example.test", "jo@example.test"))]
    assert told[0] == told[1]
    (message,) = provider.mails("recover")
    mine = asked[1].open(link(message))
    # The page counts whole hours.
    assert not mine.page.forms and re.findall(r"\d[\d.]*", re.sub(r"<[^>]*>", "", mine.text)) == ["24"], mine.text
    Person(address).open(link(message), 403)
    # The person who has the account says no.
    stop = Person(address).open(link(message, "stop"))
    stop.send_form("/stop-recovery")
    Person(address).open(link(message, "stop")).send_form("/stop-recovery", 403)
    provider.sql(ago)
    mine.open(link(message), 403)
    # Again when the first one is over, and this time nobody does.
    provider.sql(ago)
    mine = Person(address).open("/recover-account").send_form("/lost-passkey", address="jo@example.test")
    (message,) = provider.mails("recover")
    provider.sql(ago)
    new = Device(SITE)
    assert not jo.open(link(message)).page.forms and not jo.open("/recover-account").page.forms
    mine.open(link(message))
    code = mine.form("/recover-account")["fields"]["code"]
    assert refused_page(mine, "/recover-account", "\0", answer="")["code"] == code
    mine.send_form("/recover-account", answer=answer(mine, "/recover-account", new))
    assert jo.is_out()
    jo.send_form("/sign-in", answer=answer(jo, "/sign-in", new))
    jo.send_form("/account/delete")
    assert provider.sql("SELECT 1 FROM users") == []


def taken_address(address, provider):
    """A stranger signs up with an address. Whoever reads its mail gets it back."""
    device = Device(SITE)
    stranger = Person(address).open("/sign-up")
    stranger.send_form("/sign-up", address="al@example.test", name="Eve", answer=answer(stranger, "/sign-up", device))
    assert stranger.path == "/account"
    al = Person(address).open("/sign-up")
    refused_page(al, "/sign-up", "\0", address="al@example.test", answer=answer(al, "/sign-up", Device(SITE)))
    told = Person(address).open("/recover-account").send_form("/lost-passkey", address="nobody@example.test").text
    al.open("/recover-account").send_form("/lost-passkey", address="al@example.test")
    assert told == al.text
    (message,) = provider.mails("sign-in")
    # The link in another browser, and a scanner that only opens it.
    Person(address).open(link(message)).send_form("/sign-in/mail", 403)
    assert stranger.open("/account").path == "/account"
    # From a web mail: a button first, then the same page.
    al.open(link(message), **LINK)
    al.open("/sign-in?" + urlencode(al.form("/sign-in")["fields"]))
    al.send_form("/sign-in/mail")
    assert al.path == "/account" and not al.has("/account/verify") and not al.has("/account/remove-passkey")
    assert stranger.is_out()
    refused_page(stranger, "/sign-in", "\0", answer=answer(stranger, "/sign-in", device))
    mine = Device(SITE)
    al.send_form("/account/add-passkey", name="Phone", answer=answer(al, "/account/add-passkey", mine))
    provider.mails("passkey-added")
    # The address is confirmed now, so the same page mails the slow link, and the passkey stays.
    Person(address).open("/recover-account").send_form("/lost-passkey", address="al@example.test")
    assert len(provider.mails("recover")) == 1 and not provider.mails("sign-in")
    al.open("/sign-in").open("/account")
    again = Person(address).open("/sign-in")
    again.send_form("/sign-in", answer=answer(again, "/sign-in", mine))
    assert again.path == "/account"
    again.send_form("/account/delete")
    assert provider.sql("SELECT 1 FROM users") == []


def refusals(cli, root):
    """All or nothing. What is there stays as it is."""
    project = Project(cli, root / "taken")
    outside = root / "outside"
    outside.mkdir()
    (outside / "note").write_text("mine", encoding="utf-8")
    links = [("public", outside)] + [("libraries", outside), ("auth.test.kscript", outside / "note"), ("auth.kscript", outside / "nothing")]
    for name, target in links if os.name != "nt" else []:
        (project.work / name).symlink_to(target)
        before = project.files()
        assert project.tool("make", "auth", "--passkeys", code="KS_CREATE")["file"].endswith(name)
        assert project.files() == before and [p.name for p in outside.iterdir()] == ["note"]
        (project.work / name).unlink()
    for name in ("auth.kscript", "auth-views.kscript", "auth.test.kscript", "public/passkey.js", "libraries/kscript-view/mine"):
        path = project.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("mine", encoding="utf-8")
        before = project.files()
        for flags in ([], ["--dry-run"]):
            project.tool("make", "auth", "--passkeys", *flags, code="KS_CREATE")
            assert project.files() == before, name
        path.unlink()
    for name in ("libraries/kscript-view", "libraries", "public"):
        (project.work / name).rmdir()
    assert set(project.files()) == {"kscript.json"}
    for flags in (["--force"], ["--api", "--api"], ["Shop"]):
        project.tool("make", "auth", *flags, code="KS_USAGE")
    project.tool("make", "auth", cwd=root, code="KS_PROJECT")
    old = root / "old.json"
    data = json.loads(Path(os.environ["KSCRIPT_CATALOG"]).read_text(encoding="utf-8"))
    data["files"] = {k: v for k, v in data["files"].items() if not k.startswith("_starter/auth/")}
    old.write_text(json.dumps(data), encoding="utf-8")
    project.tool("make", "auth", env={"KSCRIPT_CATALOG": str(old)}, code="KS_CATALOG")
    # The pages do not compile with an old copy of a package, so nothing stays.
    stale = root / "stale"
    (stale / "src").mkdir(parents=True)
    (stale / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "name": "kscript/view", "version": "0.0.1", "kind": "library", "exports": {".": "src/index.kscript"}}))
    (stale / "src/index.kscript").write_text("export fn old(): int => 1\n")
    project.write("kscript.json", '{"schemaVersion": 1, "dependencies": {"kscript/view": {"path": "view"}}}\n')
    stale.rename(project.work / "view")
    before = project.files()
    result = subprocess.run([cli, "make", "auth", "--add"], cwd=project.work, capture_output=True, timeout=60)
    assert result.returncode and "kscript/view" in json.loads(result.stdout)["diagnostics"][0]["help"]
    assert project.files() == before


def with_a_project(cli, root):
    """A project keeps its own values and its program, and is told what to change."""
    project = Project(cli, root / "mine", {
        "schemaVersion": 1, "main": "site.kscript", "http": {"referrerPolicy": ["origin"], "origin": SITE},
        "environments": {"dev": {"default": True}}}, site='echo "Hello"\n')
    made = project.tool("make", "auth", "--add")
    manifest = project.manifest()
    assert made["connect"]["file"] == "site.kscript" and "main.kscript" not in project.files() and made["origin"]
    assert manifest["http"] == {"referrerPolicy": ["origin"], "origin": SITE} and len(made["change"]) == 1
    assert manifest["environments"] == {"dev": {"default": True}, "local": {}}
    # The line that it shows is the one that connects the pages.
    project.write("site.kscript", (project.work / "site.kscript").read_text() + made["connect"]["line"] + "\n")
    project.tool("lock", "site.kscript")
    # A package that is there stays the same copy. It gets the right that it needs.
    known = Project(cli, root / "known", {"schemaVersion": 1, "http": {"referrerPolicy": ["origin", "same-origin"]}}, main='echo "Hello"\n')
    known.tool("lib", "add", "kscript/auth@preview")
    before = known.manifest()["dependencies"]["kscript/auth"]
    made = known.tool("make", "auth", "--add")
    assert "kscript/auth" in made["kept"] and not made["change"] and not made["origin"]
    assert known.manifest()["dependencies"]["kscript/auth"] == before | {"service": True}


def on_this_computer(cli, provider, root):
    """The commands of the README, with nothing to set up."""
    # The release for `serve` has a provider and no libraries, so the steps before it use their own.
    (root / "path").mkdir()
    shutil.copy2(cli, root / "path/kscript")
    readme = (ROOT / "libraries/kscript-auth/README.md").read_text(encoding="utf-8")
    (block,) = re.findall(r"```sh\n(kscript make app.*?)```", readme, re.S)
    *steps, serve = block.splitlines()
    # A person is asked before packages and rights are added. A script says so.
    steps = [step + " --add" if step == "kscript make auth" else step for step in steps]
    env = {**os.environ, "PATH": f"{root / 'path'}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(["sh", "-ec", "\n".join(steps)], cwd=root, env=env, capture_output=True, timeout=180)
    assert done.returncode == 0, done.stdout + done.stderr
    cli = released(cli, provider, root / "bin")
    with (root / "errors").open("w+b") as errors, served([cli, *serve.split()[1:], "--port", "0"], root / "shop", errors) as (address, lines):
        site = f"http://localhost:{address[1]}"
        jo = Person(address, site).open("/sign-up").send_form("/sign-up", address="jo@example.test", password=PASSWORD)
        jo.open("/sign-in").send_form("/sign-in", address="jo@example.test", password=PASSWORD)
        assert jo.path == "/account" and "jo@example.test" in jo.text
        assert PASSWORD not in "\n".join(lines())


def main(cli, provider, root):
    os.environ["KSCRIPT_CATALOG"] = str(root / "catalogue.json")
    os.environ.setdefault("KSCRIPT_HOME", str(root / "home"))
    refusals(cli, root)
    with_a_project(cli, root)
    for index, flags in enumerate(([], ["--api"], ["--passkeys"], ["--api", "--passkeys"])):
        project, commands = ready(cli, root / f"pages-{index}", *flags)
        walk = with_passkeys if "--passkeys" in flags else with_passwords
        for kind, command in zip(("vm", "program"), commands):
            place = Provider(provider, root / f"provider-{index}-{kind}")
            with running(command, project.work, place, root / "errors") as (address, lines):
                walk(address, place, "--api" in flags)
                told = "\n".join(lines())
            assert PASSWORD not in told and OTHER not in told
    if os.name != "nt":
        on_this_computer(cli, provider, root)


def assembled(output):
    """The catalogue under test, with the packages and the pages of this tree."""
    if "KSCRIPT_CATALOG" in os.environ:
        newer.catalogue(output)
        data = json.loads(output.read_text(encoding="utf-8"))
    else:
        data = {"schemaVersion": 1, "files": {}}
        for folder in catalog.packages(ROOT / "libraries").values():
            spec = json.loads((folder / "kscript.json").read_text(encoding="utf-8"))
            spec.pop("kscript", None)
            data["files"][f"{folder.name}/kscript.json"] = json.dumps(spec)
            for part in ["src/index.kscript", *spec.get("parts", [])]:
                data["files"][f"{folder.name}/{part}"] = (folder / part).read_bytes().decode("utf-8")
    data["files"] |= {f"_starter/auth/{name}": (ROOT / path).read_bytes().decode("utf-8") for name, path in catalog.AUTH.items()}
    output.write_text(json.dumps(data), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    if not newer.understands(args.cli.resolve()):
        raise SystemExit
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory).resolve()
        assembled(folder / "catalogue.json")
        main(args.cli.resolve(), args.provider.resolve(), folder)
    print("make_auth passed")
