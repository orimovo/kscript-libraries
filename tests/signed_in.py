"""Exercise `user: auth.User`, `http.origin` and http://localhost on locked VM and standalone.

    python3 -B tests/signed_in.py KSCRIPT SERVICE

Loopback only, with made-up people and an SQLite file of its own.
"""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlencode

from browser_auth import configure
from failure_log import entry
from locks import holds_no_rights


ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = "auth service web query router http html middleware policy json routes component view"
SITE, STAGING = "https://shop.example", "https://staging.shop.example"
PHRASE = "fixture passphrase only"
FORM = "application/x-www-form-urlencoded"
SESSION = "__Host-kscript"


def log_lines(path, *, complete=True):
    # A worker may still be writing the last record, including a UTF-8 byte.
    data = path.read_bytes()
    if complete:
        data = data[:data.rfind(b"\n") + 1]
    return data.decode("utf-8").splitlines()


@contextmanager
def served(command, work, errors):
    """The address of a running program, and how many lines it wrote to stderr."""
    with subprocess.Popen(command, cwd=work, stdout=errors, stderr=errors) as server:
        def lines(*, complete=True):
            return log_lines(Path(errors.name), complete=complete)
        try:
            end = time.monotonic() + 20
            while not (port := [m[1] for line in lines() if (m := re.fullmatch(r"LISTENING 127\.0\.0\.1:(\d+)", line))]):
                assert server.poll() is None and time.monotonic() < end, lines()
                time.sleep(0.02)
            yield ("127.0.0.1", int(port[0])), lines
        finally:
            server.kill()


class Project:
    def __init__(self, cli, work, settings):
        self.cli, self.work = cli, work
        work.mkdir()
        deps = {}
        for lib in LIBRARIES.split():
            shutil.copytree(ROOT / "libraries" / ("kscript-" + lib), work / ("kscript-" + lib))
            deps["kscript/" + lib] = {"path": "kscript-" + lib}
        deps["kscript/auth"]["service"] = deps["kscript/routes"]["listen"] = True
        shutil.copy(Path(__file__).with_suffix(".kscript"), work / "main.kscript")
        self.manifest = {"schemaVersion": 1, "dependencies": deps, **settings}
        self.save()

    def save(self):
        (self.work / "kscript.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def lock(self):
        for env in (None, *self.manifest["environments"]):
            self.tool("lock", "main.kscript", *(["--env", env] if env else []))

    def tool(self, *args, code=None):
        result = subprocess.run([self.cli, *args], cwd=self.work, capture_output=True, timeout=120)
        if code is None:
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            assert result.returncode and json.loads(result.stdout)["diagnostics"][0]["code"] == code, result.stdout
        return result

    def vm(self, env=None):
        return [self.cli, "run", "main.kscript", *(["--env", env] if env else [])]

    def built(self, env=None):
        exe = self.work / f"program-{env}"
        self.tool("build", "main.kscript", "--out", exe, "--locked", *(["--env", env] if env else []))
        return [exe]

    def built_for_production(self):
        """The program, or None where the compiler refuses the build already: a
        site with accounts and no address, KS_ORIGIN. Any other failure fails."""
        exe = self.work / "program-None"
        result = subprocess.run([self.cli, "build", "main.kscript", "--out", exe, "--locked"],
                                cwd=self.work, capture_output=True, timeout=120)
        if result.returncode == 0:
            return [exe]
        codes = {found["code"] for found in json.loads(result.stdout)["diagnostics"]}
        assert codes == {"KS_ORIGIN"} and not exe.exists(), result.stdout + result.stderr
        return None


def unechoed(answer):
    """The host of a request is compared and never copied into an answer. The
    whole name is looked for: a random token can spell a part of it."""
    at = answer.find("evil.example")
    assert at < 0, answer[max(0, at - 40):at + len("evil.example") + 40]


class Client:
    """A cookie jar and the headers of one page of `site`."""

    def __init__(self, address, site, host=None):
        self.address, self.site, self.jar = address, site, {}
        self.host = host or site.split("//")[1]

    def send(self, path, expected=200, method="GET", body=None, **headers):
        sent = {"Host": self.host, "Sec-Fetch-Site": "same-origin"}
        if method not in ("GET", "HEAD"):
            sent["Origin"] = self.site
        if self.jar:
            sent["Cookie"] = "; ".join(f"{name}={value}" for name, value in self.jar.items())
        if body is not None:
            sent["Content-Type"] = FORM
        sent.update({name.replace("_", "-"): value for name, value in headers.items()})
        client = http.client.HTTPConnection(*self.address, timeout=20)
        client.request(method, path, body, {k: v for k, v in sent.items() if v is not None})
        reply = client.getresponse()
        text = reply.read().decode()
        client.close()
        assert reply.status == expected, (path, expected, reply.status, headers, text[:200])
        self.cookies = reply.headers.get_all("Set-Cookie", [])
        unechoed(text + str(reply.headers))
        return text

    def keep(self):
        for line in self.cookies:
            name, value = line.split(";")[0].split("=", 1)
            self.jar[name] = value

    def sign_in(self, address):
        view = json.loads(self.send("/"))
        assert view["state"] == "guest"
        self.keep()
        self.send("/sign-in", method="POST", body=urlencode({"address": address, "password": PHRASE}), X_CSRF_Token=view["csrf"])
        self.keep()
        self.csrf = json.loads(self.send("/"))["csrf"]
        return self


def multipart(*fields):
    lines = "".join(f'--xx\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n' for name, value in fields)
    return {"body": lines + "--xx--\r\n", "Content_Type": "multipart/form-data; boundary=xx"}


LINK = {"Sec_Fetch_Site": "cross-site", "Sec_Fetch_Mode": "navigate", "Sec_Fetch_Dest": "document"}
# What a browser says of everything else that another site can start, and of nothing at all.
NO_LINK = [
    *({"Sec_Fetch_Dest": dest} for dest in ("iframe", "frame", "fencedframe", "embed", "object", "empty", "script", "image", "style", "worker",
                                            "serviceworker", "video", "", "document, document", "documents", None)),
    *({"Sec_Fetch_Mode": mode} for mode in ("no-cors", "cors", "same-origin", "nested-navigate", "websocket", "", "navigate, navigate", None)),
    *({"Sec_Fetch_Site": where} for where in ("cross-origin", "", "cross-site, same-origin", "same-origin, cross-site")),
    {"Sec_Purpose": "prefetch"}, {"Sec_Purpose": "prefetch;prerender"}, {"Purpose": "prefetch"}, {"X_Purpose": "preview"}, {"X_Moz": "prefetch"},
    {"Origin": "https://evil.example"}, {"Origin": "null"}, {"Host": "evil.example"}, {"Host": "localhost"},
]


def rows(database):
    """All that the provider keeps, without the time of the last visit."""
    with sqlite3.connect(database, timeout=10) as store:
        return [store.execute(sql).fetchall() for sql in (
            "SELECT digest,user_id,expires_at,sid FROM browsers ORDER BY digest", "SELECT * FROM session_values ORDER BY key",
            "SELECT id,name,address,updated_at,verified_at FROM users ORDER BY id", "SELECT id,digest FROM tokens ORDER BY id", "SELECT * FROM codes")]


def twice(person, name, values):
    """The status of a visit to /me behind a link, with one header sent twice."""
    client = http.client.HTTPConnection(*person.address, timeout=20)
    client.putrequest("GET", "/me", skip_host=True)
    sent = {"Host": person.host, "Cookie": f"{SESSION}={person.jar[SESSION]}"} | {key.replace("_", "-"): value for key, value in LINK.items()}
    for key, value in [*((key, value) for key, value in sent.items() if key != name), *((name, value) for value in values)]:
        client.putheader(key, value)
    client.endheaders()
    status = client.getresponse().status
    client.close()
    return status


def behind_a_link(address, site, jo, database):
    """A link on another site opens a page for a signed-in person, and nothing changes by it."""
    assert jo.send("/keep", method="POST", X_CSRF_Token=jo.csrf) == "true"
    before = rows(database)
    for where in ("cross-site", "same-site"):
        link = LINK | {"Sec_Fetch_Site": where}
        assert jo.send("/me", **link) == "Hello Jo" and jo.send("/member", **link) == "member"
        page = json.loads(jo.send("/account", **link))
        assert page == {"state": "authenticated", "who": "authenticated", "name": "Jo", "proof": True, "cookie": False, "link": True, "tokens": ["Laptop"] * len(before[3]), "passkeys": 0,
                        "needed": "password", "theme": "dark", "said": "none", "there": [True, False, False], "all": ["theme"]}, page
        # The visit is good for no change, not even with the proof of the page.
        assert not any(json.loads(jo.send("/touch?" + jo.csrf, **link))) and not jo.cookies
        for method in ("POST", "DELETE", "PUT", "PATCH"):
            # `kscript/routes` refuses it before the guards.
            expected = 403 if method in ("POST", "DELETE") else 405
            for origin in (None, "https://evil.example", "null", site):
                jo.send("/me", expected, method=method, body=urlencode({"name": "Eve", "csrf": jo.csrf}), **link | {"Origin": origin})
        jo.send("/me", 401, method="HEAD", **link)
        jo.send("/visitor", 403, **link)
    nobody = {"state": "invalid", "who": "invalid", "name": "", "proof": False, "cookie": False, "tokens": [], "passkeys": 0, "needed": "signIn",
              "theme": "none", "said": "none", "there": [False] * 3, "all": [], "link": None}
    for wrong in NO_LINK:
        sent = LINK | wrong
        jo.send("/me", 401, **sent)
        jo.send("/member", 403, **sent)
        page = json.loads(jo.send("/account", **sent))
        assert page | {"link": None} == nobody and not jo.cookies, (wrong, page)
    # The same header twice, in either order. Whoever adds one must not turn a frame into a page.
    for name, other in (("Sec-Fetch-Dest", "iframe"), ("Sec-Fetch-Mode", "no-cors"), ("Sec-Fetch-Site", "same-origin")):
        good = LINK[name.replace("-", "_")]
        for pair in ((good, other), (other, good)):
            assert twice(jo, name, pair) in (400, 401), (name, pair)
    # Somebody who is not signed in is a stranger as before. No answer carries a cookie:
    # a Strict one stays at home, and a new session would take its place.
    visitor = Client(address, site)
    proof = json.loads(visitor.send("/"))["csrf"]
    visitor.keep()
    visitor.send("/keep", method="POST", X_CSRF_Token=proof)
    assert json.loads(visitor.send("/account"))["theme"] == "dark"
    before = rows(database)
    seen = [{}, dict(visitor.jar), {SESSION: "0" * 64}, {SESSION: "x"}]
    for jar in seen:
        visitor.jar = jar
        page = json.loads(visitor.send("/account", **LINK))
        # An address without a session is a guest to `identify`, on every request.
        assert page | {"link": None, "who": None} == nobody | {"who": None} and page["who"] == ("invalid" if jar else "guest"), page
        assert json.loads(visitor.send("/", **LINK))["state"] == "invalid" and not visitor.cookies
        visitor.send("/me", 401, **LINK)
        visitor.send("/member", 403, **LINK)
        visitor.send("/visitor", 403, **LINK)
    assert rows(database) == before
    # The message is still there for the page after this one.
    page = json.loads(jo.send("/account"))
    assert page["said"] == "hello" and page["theme"] == "dark" and not page["link"]


def on_the_site(address, site, token, database):
    """A person on the configured address, and everybody who pretends."""
    jo = Client(address, site).sign_in("jo@example.test")
    assert set(jo.jar) == {SESSION} and all("; Secure" in line for line in jo.cookies)
    seen = json.loads(jo.send("/seen"))
    assert seen == {"site": site, "cookies": [SESSION]}
    assert len(jo.cookies) == 2 and all("; Secure" in line for line in jo.cookies)

    assert jo.send("/me") == "Hello Jo" and jo.send("/member") == "member"
    jo.send("/me", method="HEAD")
    for fetch in ("none", None):
        jo.send("/me", Sec_Fetch_Site=fetch)
    for wrong in ({"Sec_Fetch_Site": "cross-site"}, {"Sec_Fetch_Site": "same-site"}, {"Origin": "https://evil.example"}):
        jo.send("/me", 401, **wrong)
        jo.send("/member", 403, **wrong)

    # A write: the proof in one field, in the header, or in both when they agree.
    proof, other = jo.csrf, "0" * 64
    sound = urlencode({"name": "Al", "csrf": proof})
    for method in ("POST", "DELETE"):
        assert jo.send("/me", method=method, body=sound).endswith("is now Al")
    jo.send("/me", method="POST", body=sound, X_CSRF_Token=proof)
    jo.send("/me", method="POST", body="name=Al", X_CSRF_Token=proof)
    jo.send("/me", method="POST", body='{"name":"Al"}', Content_Type="application/json", X_CSRF_Token=proof)
    jo.send("/me", method="POST", **multipart(("name", "Al"), ("csrf", proof)))
    for body in ("name=Al", f"name=Al&csrf={other}", f"name=Al&csrf=&csrf={proof}", f"{sound}&csrf={proof}", f"name=Al&csrf={proof[:63]}",
                 f"name=Al&csrf={proof.upper()}", f"name=Al&CSRF={proof}", f"name=Al&%63srf={proof}", f"{sound}{'&a=1' * 1001}"):
        jo.send("/me", 401, method="POST", body=body)
    jo.send("/me", 401, method="POST", body=sound, X_CSRF_Token=other)
    jo.send("/me", 401, method="POST", body=sound, Content_Type="text/plain")
    jo.send("/me", 401, method="POST", **multipart(("name", "Al"), ("csrf", proof), ("csrf", proof)))
    for wrong in ({"Origin": None}, {"Origin": "null"}, {"Origin": "https://evil.example"}, {"Origin": site + ":443"},
                  {"Origin": site.replace("https", "http")}, {"Sec_Fetch_Site": "cross-site"}, {"Sec_Fetch_Site": "none"}):
        # `kscript/routes` refuses a change of another site before the guards.
        refused = 403 if wrong.get("Sec_Fetch_Site") == "cross-site" else 401
        jo.send("/me", refused, method="POST", body=sound, **wrong)

    # Another name of the same program is not the site, whatever a proxy adds.
    host = site.split("//")[1]
    for wrong in ("evil.example", "localhost", "127.0.0.1", host + ":443", host.upper(), "x." + host, host + ".evil.example"):
        for headers in ({"Host": wrong}, {"Host": wrong, "X_Forwarded_Host": host, "X_Forwarded_Proto": "https"}):
            jo.send("/me", 401, **headers)
            jo.send("/me", 401, method="POST", body=sound, **headers)
            jo.send("/member", 403, **headers)
            jo.send("/visitor", 403, **headers)
            assert json.loads(jo.send("/seen", **headers))["site"] == ""
            assert json.loads(jo.send("/", **headers))["state"] == "invalid" and not jo.cookies
    jo.send("/me", 400, Host=host + ".")
    # The other way round the header changes nothing.
    assert json.loads(jo.send("/seen", X_Forwarded_Host="evil.example"))["site"] == site

    # Both credentials at once are nobody. A token alone works on any name.
    bearer = {"Authorization": "Bearer " + token}
    jo.send("/me", 401, **bearer)
    jo.send("/me", 401, method="POST", body=sound, **bearer)
    program = Client(address, site, host="10.0.0.1")
    program.send("/me", Sec_Fetch_Site=None, **bearer)
    program.send("/me", method="POST", body="name=Al", Origin=None, Sec_Fetch_Site=None, **bearer)
    program.send("/me", 401)
    program.send("/me", 401, method="POST", body="name=Al")
    program.send("/me", 401, Authorization="Bearer " + other)
    behind_a_link(address, site, jo, database)
    # A token beside the cookie is refused behind a link too, and a token alone works as ever.
    jo.send("/me", 401, Authorization="Bearer " + token, **LINK)
    program.send("/me", Authorization="Bearer " + token, **LINK)
    return jo


def on_localhost(address):
    """http://localhost, 127.0.0.1 and [::1] while a person develops."""
    port = address[1]
    for number, name in enumerate(("localhost", "127.0.0.1", "[::1]")):
        site = f"http://{name}:{port}"
        jo = Client(address, site).sign_in(f"local{number}@example.test")
        mark = f"local-{port}-"
        assert set(jo.jar) == {mark + "kscript"}
        assert json.loads(jo.send("/seen"))["site"] == site
        assert [line.split("=")[0] for line in jo.cookies] == ["theme", mark + "mine"]
        assert not any("Secure" in line for line in jo.cookies) and all("; HttpOnly" in line for line in jo.cookies)
        assert jo.send("/me") == "Hello Jo" and jo.send("/member") == "member"
        jo.send("/me", method="POST", body=urlencode({"name": "Al", "csrf": jo.csrf}))
        jo.send("/me", 401, method="POST", body="name=Al")
        jo.send("/me", 401, method="POST", body=urlencode({"name": "Al", "csrf": jo.csrf}), Origin=f"http://{name}:1")
        # Another port of this computer is another site, and its link opens a page too.
        assert jo.send("/me", **LINK | {"Sec_Fetch_Site": "same-site"}) == "Hello Jo"
        for wrong in ({"Sec_Fetch_Dest": "iframe"}, {"Host": f"evil.example:{port}"}, {"Via": "1.1 x"}):
            jo.send("/me", 401, **LINK | wrong)

        # The program sees one name. Another port, or the public name, is dropped.
        value = jo.jar[mark + "kscript"]
        def names(cookie):
            return json.loads(jo.send("/seen", Cookie=cookie))["cookies"]
        assert names(f"theme=a; {mark}kscript={value}") == ["theme", SESSION]
        for wrong in (f"{SESSION}={value}", f"__host-kscript={value}", f"local-1-kscript={value}", f"local-{port}1-kscript={value}"):
            assert names(wrong) == [""] and names("theme=a; " + wrong) == ["theme"]
            jo.send("/me", 401, Cookie=wrong)
        jo.send("/me", 401, Cookie=f"{mark}kscript={value}; {mark}kscript={value}")

        # Somebody else is in between, or another name was asked for.
        for headers in ({"X_Forwarded_For": "127.0.0.1"}, {"Forwarded": "for=127.0.0.1"}, {"Via": "1.1 x"}, {"X_Real_IP": "127.0.0.1"},
                        {"X_Forwarded_Host": f"localhost:{port}"}, {"X_Forwarded_Proto": "http"}):
            jo.send("/me", 401, **headers)
            assert json.loads(jo.send("/seen", **headers))["site"] in ("", "none")
        for wrong in ("localhost.evil.example", "evil.example", "LOCALHOST", "127.0.0.2", "127.1", "0.0.0.0"):
            jo.send("/me", 401, Host=f"{wrong}:{port}")
        for wrong in ("localhost.", "[::2]", "[::1", "[::1]x", "[::1]:", "[::1]:x"):
            jo.send("/me", 400, Host=wrong)
        for headers in ({"Origin": "http://evil.example"}, {"Sec_Fetch_Site": "cross-site"}):
            jo.send("/me", 401, **headers)
    # Without a port in the address the browser used port 80.
    bare = Client(address, "http://localhost").sign_in("bare@example.test")
    assert set(bare.jar) == {"local-80-kscript"}


def without_a_site(address, logged):
    """No origin and not on localhost: nobody signs in, and nobody fills the log."""
    port = address[1]
    before = len(logged())
    for host in (f"localhost:{port}", f"127.0.0.1:{port}", "shop.example"):
        for site in ("http://" + host, "https://" + host):
            stranger = Client(address, site)
            stranger.send("/", 500)
            # The worker sends the response before writing the error. A second
            # worker can answer /seen before the first worker logs the 500.
            deadline = time.monotonic() + 5
            while not (added := logged()[before:]):
                assert time.monotonic() < deadline, "Missing log for GET / 500"
                time.sleep(0.01)
            assert len(added) == 1, "Unexpected extra request log"
            failure = entry(added[0])
            assert (failure["method"], failure["route"]) == ("GET", "/")
            assert (failure["status"], failure["error"]) == (500, "AuthService")
            before += 1
            assert json.loads(stranger.send("/seen"))["site"] == "none"
            assert all("; Secure" in line for line in stranger.cookies)
            for name in (SESSION, f"local-{port}-kscript"):
                stranger.jar = {name: "a" * 64}
                for _ in range(5):
                    stranger.send("/me", 401)
                    stranger.send("/me", 401, method="POST", body="name=Al&csrf=" + "b" * 64)
                assert len(logged(complete=False)) == before, "Unexpected log during denied requests"


def an_echo_is_caught():
    """`send` fails on a page or a header that repeats the address, and not on
    a token that only spells a part of it."""
    class Echo(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            body = b'<a href="https://evil.example/">' if self.path == "/page" else b"token=Qevil-7_x"
            self.send_response(200)
            if self.path == "/header":
                self.send_header("Location", "//x.evil.example")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = Client(server.server_address, SITE)
    client.send("/token")
    for path in ("/page", "/header"):
        try:
            client.send(path)
        except AssertionError as caught:
            assert "evil.example" in str(caught), caught
        else:
            raise AssertionError(f"the echo of {path} passed")
    server.shutdown()
    server.server_close()


def main(cli, provider, root):
    an_echo_is_caught()
    database = root / "identity.sqlite"
    service = configure(provider, root / "provider", {"identity": str(database)})
    grants = ["--service", service, "--listen", "127.0.0.1:0", "--serve", "--workers", "2"]
    token = json.loads(subprocess.run([cli, "run", "token.kscript", "--service", service], cwd=tokens(cli, root),
                                      check=True, capture_output=True, timeout=60).stdout)["result"]["output"]

    def serve(command, project, check):
        with (root / "errors").open("w+b") as errors:
            with served([*command, *grants, *(["--locked"] if command[0] == cli else [])], project.work, errors) as (address, lines):
                check(address, lines)

    environments = {name: {} for name in ("local", "dev", "ci", "prod")}
    environments["staging"] = {"origin": STAGING}
    shop = Project(cli, root / "shop", {"http": {"origin": SITE}, "environments": environments})
    shop.lock()
    lock = (shop.work / "kscript.lock").read_text(encoding="utf-8")
    # A lock of the new form holds the digest of kscript.json and not what it names.
    if not holds_no_rights(shop.work):
        assert SITE in lock and STAGING in lock
    for command, site in ((shop.vm(), SITE), (shop.built(), SITE), (shop.vm("staging"), STAGING), (shop.built("staging"), STAGING),
                          (shop.built("local"), SITE)):
        serve(command, shop, lambda address, _: on_the_site(address, site, token, database))
    # The public address and localhost together, for a look before a release.
    serve(shop.vm("local"), shop, lambda address, _: on_localhost(address))

    # A changed address is a changed right.
    shop.manifest["http"]["origin"] = "https://other.example"
    shop.save()
    shop.tool("check", "main.kscript", "--locked", code="KS_LOCK_DRIFT")

    # A compiler from before `http.sessionCookie` refuses the key.
    if b"http.sessionCookie needs" in Path(cli).read_bytes():
        named = Project(cli, root / "named", {"http": {"origin": SITE, "sessionCookie": ["shop"]}, "environments": environments})
        named.lock()
        for command in (named.vm(), named.built()):
            serve(command, named, lambda address, _: under_another_name(address, command))

    plain = Project(cli, root / "plain", {"environments": environments})
    plain.lock()
    for env in ("local", "dev"):
        serve(plain.vm(env), plain, lambda address, _: on_localhost(address))
    by_mail(cli, provider, root, plain)
    if os.name != "nt":
        by_itself(cli, provider, root, plain)
    # Never in a build, and in no other environment. A compiler that refuses the
    # production build says it earlier; one that builds it must refuse at run time.
    production = plain.built_for_production()
    for command in (plain.vm(), plain.vm("ci"), plain.vm("prod"), production, plain.built("local"), plain.built("dev")):
        if command is not None:
            serve(command, plain, without_a_site)


def under_another_name(address, command):
    """`http.sessionCookie` names the cookie that signs in, and only that one counts."""
    kim = Client(address, SITE).sign_in(f"kim{len(str(command[0]))}@example.test")
    assert set(kim.jar) == {"__Host-shop"}, kim.jar
    assert kim.send("/me") == "Hello Jo"
    value = kim.jar["__Host-shop"]
    other = Client(address, SITE)
    for name in (SESSION, "__Host-Shop", "shop"):
        other.jar = {name: value}
        other.send("/me", 401)
    # A second cookie under the usual name is one more of no meaning.
    kim.jar[SESSION] = "0" * 64
    assert kim.send("/me") == "Hello Jo"


def by_mail(cli, provider, root, project):
    """Sign up and sign in with a link on localhost, without a key and without a mail service."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    outbox = root / "outbox"
    outbox.mkdir(mode=0o700)
    mail = {"from": "site@example.test"}
    settings = {"identity": str(root / "mailed.sqlite"), "recoveryOutbox": str(outbox)}

    def started(site, servers=None, **more):
        service = configure(provider, root / "mailed", {**settings, **(servers or {}), "accountMail": {**mail, "site": site, **more}})
        return subprocess.run([cli, "run", "token.kscript", "--service", service], cwd=root / "tokens",
                              capture_output=True, timeout=60).returncode == 0

    for wrong in ("http://localhost.example", "http://evil.example", "http://localhost:0", "http://localhost:080", "http://localhost:8000/",
                  "http://a@localhost", "http://LOCALHOST", "http://[::1", "http://127.0.0.2", "http://localhost:99999", "HTTP://localhost"):
        assert not started(wrong), wrong
    # A mail service would send this link to somebody's other computer.
    servers = {"mail": {"default": "shop", "from": {"email": "shop@example.test"},
                        "mailers": {"shop": {"transport": "sendgrid", "key": "none", "origin": "http://127.0.0.1:1"}}}}
    assert started("https://shop.example", servers, mailer="shop")
    assert not started("http://localhost", servers, mailer="shop")
    site = f"http://localhost:{port}"
    service = configure(provider, root / "mailed", {**settings, "accountMail": {**mail, "site": site}})
    with (root / "errors").open("w+b") as errors, served(
            [*project.vm("local"), "--service", service, "--listen", f"127.0.0.1:{port}", "--serve", "--locked"], project.work, errors) as (address, _):
        jo = Client(address, site).sign_in("jo@example.test")
        jo = Client(address, site)
        view = json.loads(jo.send("/"))
        jo.keep()
        assert jo.send("/ask", method="POST", body="address=jo%40example.test", X_CSRF_Token=view["csrf"]) == "true"
        (message,) = [json.loads(file.read_text(encoding="utf-8")) for file in outbox.glob("ks-sign-in-*.json")]
        assert message["address"] == "jo@example.test" and message["link"].startswith(site + "/sign-in?code=")
        assert message["link"] in message["text"] and "http://" not in message["subject"]
        jo.send("/me", 401)
        jo.send("/redeem", method="POST", body="code=" + message["link"].split("=")[1], X_CSRF_Token=view["csrf"])
        jo.keep()
        assert jo.send("/me") == "Hello Jo"


def released(cli, provider, folder):
    """A kscript with a library release beside it that lists this provider."""
    folder.mkdir(mode=0o700)
    suffix = provider.suffix
    shutil.copy2(provider, folder / f"kscript-services{suffix}")
    catalogue = b'{"schemaVersion":1,"files":{}}'
    (folder / "kscript-libraries-v1.json").write_bytes(catalogue)
    system = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}[platform.system()]
    cpu = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}[platform.machine().lower()]
    digests = {"kscript-libraries-v1.json": sha256(catalogue).hexdigest(), f"kscript-services-{system}-{cpu}{suffix}": sha256(provider.read_bytes()).hexdigest()}
    (folder / "kscript-registry-v1.json").write_text(json.dumps({
        "schemaVersion": 1, "registry": "orimovo/kscript-libraries", "channel": "prerelease", "tag": "catalog/1.1", "sha256": digests}), encoding="utf-8")
    return Path(shutil.copy2(cli, folder / cli.name))


def by_itself(cli, provider, root, project):
    """`kscript serve --env local --service local`: accounts without a file to write, a key or a mail service."""
    import pty
    cli = released(cli, provider, root / "bin")
    command = [cli, "serve", "main.kscript", "--env", "local", "--port", "0", "--service", "local"]
    made = project.work / ".kscript/services"

    def ask(address, name):
        site = f"http://localhost:{address[1]}"
        jo = Client(address, site)
        view = json.loads(jo.send("/"))
        if view["state"] == "guest":
            jo.keep()
        form = urlencode({"address": name})
        assert jo.send("/ask", method="POST", body=form, X_CSRF_Token=view["csrf"]) == "true"
        return jo, view

    # On a terminal, every mail is shown once and then gone.
    outer, inner = pty.openpty()
    with (root / "shown").open("wb") as out, subprocess.Popen(command, cwd=project.work, stdout=out, stderr=inner) as server:
        os.close(inner)
        os.set_blocking(outer, False)
        text = b""

        def seen(pattern):
            nonlocal text
            end = time.monotonic() + 20
            while not (found := re.search(pattern, text.decode())):
                assert time.monotonic() < end and server.poll() is None, text
                try:
                    text += os.read(outer, 65536)
                except BlockingIOError:
                    time.sleep(0.02)
            return found

        try:
            address = ("127.0.0.1", int(seen(r"LISTENING 127\.0\.0\.1:(\d+)\r\n")[1]))
            # A person opens the address that is shown, and the link leads to the same one.
            assert int(seen(r"http://localhost:(\d+)/\r\n")[1]) == address[1]
            Client(address, f"http://localhost:{address[1]}").sign_in("jo@example.test")
            jo, view = ask(address, "jo@example.test")
            link = seen(r"jo@example\.test[^\r]*\r\n +http://localhost:(\d+)/sign-in\?code=(\S+)\r\n")
            assert int(link[1]) == address[1]
            jo.send("/me", 401)
            jo.send("/redeem", method="POST", body="code=" + link[2], X_CSRF_Token=view["csrf"])
            jo.keep()
            assert jo.send("/me") == "Hello Jo"
            assert not list((made / "outbox").iterdir()) and text.decode().count(link[2]) == 1
            assert (made / "outbox").stat().st_mode & 0o777 == 0o700 and (made / "identity.sqlite").stat().st_mode & 0o777 == 0o600
        finally:
            server.kill()
            os.close(outer)
    # In a file, a link would stay for whoever reads the log.
    with (root / "logged").open("w+b") as errors, served(command, project.work, errors) as (address, _):
        ask(address, "jo@example.test")
        time.sleep(1)
        (message,) = [json.loads(file.read_text(encoding="utf-8")) for file in (made / "outbox").glob("ks-sign-in-*.json")]
        errors.seek(0)
        written = errors.read().decode()
        assert message["code"] not in written and "jo@" not in written
    # The accounts are for this computer, for development, and never part of a program.
    for words, env in ((["serve", "main.kscript", "--listen-public", "0.0.0.0:0"], {}), (["serve", "main.kscript"], {"KSCRIPT_ENV": "prod"}),
                       (["build", "main.kscript", "--out", "x"], {})):
        result = subprocess.run([cli, *words, "--service", "local"], cwd=project.work, env=os.environ | env, capture_output=True, timeout=60)
        assert json.loads(result.stdout)["diagnostics"][0]["code"] == "KS_LOCAL_SERVICE", result


def tokens(cli, root):
    """A person with a bearer token."""
    work = root / "tokens"
    work.mkdir()
    for lib in ("auth", "service", "http"):
        shutil.copytree(ROOT / "libraries" / ("kscript-" + lib), work / ("kscript-" + lib))
    deps = {f"kscript/{lib}": {"path": "kscript-" + lib} for lib in ("auth", "service", "http")}
    deps["kscript/auth"]["service"] = True
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    (work / "token.kscript").write_text(f'''import "kscript/auth" as auth
auth.register("bot@example.test", "{PHRASE}", "Bot")
echo auth.login("bot@example.test", "{PHRASE}")?.token ?? ""
''', encoding="utf-8")
    subprocess.run([cli, "lock", "token.kscript"], cwd=work, check=True, capture_output=True, timeout=60)
    return work


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        main(args.cli.resolve(), args.provider.resolve(), Path(directory).resolve())
    print("signed_in passed")
