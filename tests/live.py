"""Live components: own state, calls with values, typing, fields and files.

Run with python3 -B tests/live.py /path/to/kscript. The same requests go to the
locked VM and to a standalone program. Add --browser for tests/live_browser.js
with scripts on, off, refused by a strict policy and missing. Use --browser-only
when the package suite already runs the HTTP and policy tests. Both need Node with
Playwright on its module path. BROWSERS picks from chromium, firefox and webkit.
Each selected browser runs at the same time against its own server.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import html
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from live_client import small, written
from live_parts import parts
from web import check_uploads, listening
from webstack import FORM, ROOT, SUFFIX, run

PACKAGE = ROOT / "libraries/kscript-component"
POLICY = re.search(r'const livePolicy: string = "([^"]+)"', (ROOT / "libraries/kscript-http/src/index.kscript").read_text(encoding="utf-8"))[1]
STRICT = "default-src 'none'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
CACHE = "public, max-age=31536000, immutable"
PNG = b"\x89PNG\r\n\x1a\n"
SECRET = "a key for this test and nothing else"


def project(root, name, **policy):
    app = root / name
    shutil.copytree(ROOT / "tests/fixtures/live", app)
    deps = {}
    for package in "component html http io middleware policy query router routes view web".split():
        shutil.copytree(ROOT / f"libraries/kscript-{package}", app / f"kscript-{package}")
        deps["kscript/" + package] = {"path": "kscript-" + package}
    deps["kscript/routes"]["listen"] = True
    deps["acme/pages"] = {"path": "acme"}
    # Nothing here names the policy of a live page.
    spec = dict(schemaVersion=1, main="main.kscript", dependencies=deps, http=dict(cacheControl=[CACHE], **policy))
    (app / "kscript.json").write_text(json.dumps(spec), encoding="utf-8")
    return app


class Site:
    def __init__(self, address):
        self.address = address

    def ask(self, path, body=None, method=None, **headers):
        headers = {name.replace("_", "-"): value for name, value in headers.items()}
        if isinstance(body, (dict, list)):
            body = urlencode(body, doseq=True)
            headers.setdefault("Content-Type", FORM)
        if body is not None:
            headers.setdefault("Sec-Fetch-Site", "same-origin")
        headers = {name: value for name, value in headers.items() if value is not None}
        with closing(http.client.HTTPConnection(*self.address, timeout=20)) as client:
            client.request(method or ("GET" if body is None else "POST"), path, body, headers)
            reply = client.getresponse()
            return reply.status, reply.headers, reply.read().decode()

    def press(self, page, name, call="", fields=(), path="/", **headers):
        """Press as the browser does, from the seals in `page`."""
        body = [("_seal", seal(page, name)), ("_call", call), *(fields.items() if isinstance(fields, dict) else fields)]
        body += [(f"_seal.{other}", seal(page, other)) for other in ids(page) if other != name]
        joined = path + ("&" if "?" in path else "?") + "_live=" + name
        return self.ask(joined, body, **headers)


def ids(page):
    return re.findall(r'<section id="live-[^"]+" data-live="([^"]+)"', page)


def seal(page, name):
    return re.search(rf'id="live-{name}-f".*?name="_seal" value="([^"]*)"', page)[1]


def calls(page):
    return [html.unescape(call) for call in re.findall(r'name="_call" value="([^"]+)"', page)]


def counts(page):
    return re.findall(r"Count is (\d+)", page)


def shown(page, name):
    found = re.search(rf'<(\w+) id="{name}"[^>]*>(.*?)</\1>', page, re.S)
    assert found, f'no element "{name}" in: {page[:600]!r}'
    return html.unescape(found[2])


def refused(page):
    """The inputs that carry a message, as a screen reader finds them."""
    found = []
    for tag in re.findall(r"<(?:input|select|textarea)[^>]*aria-invalid[^>]*>", page):
        described = re.search(r'aria-describedby="([^"]+)"', tag)[1]
        assert re.search(rf'<span id="{described}"[^>]*>[^<]+</span>', page), tag
        found.append(re.search(r' name="([^"]+)"', tag)[1])
    return found


def holds(page, name, value):
    """Whether an input of this name holds the value, in whatever order its attributes are written."""
    return any(f' value="{value}"' in tag for tag in re.findall(rf'<input[^>]*\sname="{name}"[^>]*>', page))


def own_state(site):
    status, headers, page = site.ask("/")
    assert status == 200 and headers["Content-Security-Policy"] == POLICY
    assert ids(page) == ["counter-1", "counter-2"] and counts(page) == ["0", "5"]
    assert page.count("<script") == 1 and not re.search(r"<script[^>]*>[^<]|\son\w+=|<style", page, re.IGNORECASE)
    for count in ("1", "2", "3"):
        status, _, page = site.press(page, "counter-1", "add")
        assert status == 200 and counts(page) == [count, "5"]
    # A press tells who asks, and the status that its component chose.
    assert site.ask("/")[1]["X-Told"] == "200 127.0.0.1"
    assert site.press(page, "counter-1", "add")[1]["X-Told"] == "200 127.0.0.1"
    assert site.press(page, "counter-1", "remove")[1]["X-Told"] == "403 127.0.0.1"
    # A script gets the components alone, each as it was.
    status, _, parts = site.press(page, "counter-2", "add", X_KScript_Component="1")
    assert status == 200 and counts(parts) == ["3", "6"] and "<h1" not in parts and "<script" not in parts
    # The client is one file whose address names its contents.
    path = re.search(r'src="(/_live/[^"]+)"', page)[1]
    status, headers, text = site.ask(path)
    assert status == 200 and headers["Content-Type"].startswith("text/javascript") and headers["Cache-Control"] == CACHE
    source = small((PACKAGE / "client/component.js").read_text(encoding="utf-8"))
    more = re.search(r'import\("(/_live/more\.[0-9a-f]{16}\.js)"\)', text)[1]
    assert text == source.replace("MORE", more)
    assert site.ask(more)[2] == small((PACKAGE / "client/more.js").read_text(encoding="utf-8"))
    assert site.ask("/_live/component.0.js")[0] == 404 and site.ask("/text")[2] == "plain"
    return page


def seals(site):
    page = own_state(site)
    good = seal(page, "counter-1")
    version, time, payload, mac = good.split(".")

    def answer(sent, status, path="/", name="counter-1", **headers):
        got, _, again = site.ask(f"{path}?_live={name}", {"_seal": sent, "_call": "add"}, **headers)
        assert got == status, (sent, headers, got)
        assert not again or "Count is 4" not in again
        return again

    for bad in ("", "x", good[:-1] + ("0" if good[-1] != "0" else "1"), f"2.{time}.{payload}.{mac}", f"{version}.{int(time) + 1}.{payload}.{mac}",
                f"{version}.{time}.eyJjb3VudCI6OTl9.{mac}", f"{version}.{int(time) - 50000}.{payload}.{mac}", good + "." + mac):
        # The answer is a fresh page, from which the next press works.
        fresh = answer(bad, 409)
        assert counts(site.press(fresh, "counter-1", "add")[2])[0] == "1"
    answer(good, 409, name="counter-2")
    # Another visitor, and another page.
    for cookie in ("__Host-session", "__Host-kscript", "__Host-guest", "sid", "auth_token", "visit", "__Host-visit"):
        theirs = {"Cookie": f"a=b; {cookie}=somebody"}
        named = seal(site.press(page, "counter-1", "add", **theirs)[2], "counter-1")
        assert site.ask("/?_live=counter-1", {"_seal": named, "_call": "add"}, **theirs)[0] == 200
        for other in ({}, {"Cookie": f"{cookie}=mallory"}, {"Authorization": "Bearer somebody"}):
            answer(named, 409, **other)
    # A page of nobody goes on when it brought the session cookie itself, but
    # only from a page of this site.
    anonymous = {"_seal": good, "_call": "add"}
    assert site.ask("/?_live=counter-1", anonymous, Cookie="session=new")[0] == 200
    answer(good, 409, Cookie="session=new", Sec_Fetch_Site=None)
    # The same key and the same component on another site.
    answer(good, 409, Host="elsewhere.test")
    answer(good, 409, path="/members", X_Person="Ada")
    # Another site cannot press, whatever it knows.
    answer(good, 403, Sec_Fetch_Site="cross-site")
    answer(good, 403, Sec_Fetch_Site="same-site")
    answer(good, 403, Sec_Fetch_Site=None, Origin="https://elsewhere.test")
    answer(good, 403, Sec_Fetch_Site=None, Origin="null")
    # The guard of the page is the guard of the press.
    answer(good, 403, path="/members")
    answer(good, 409, name="nobody-1")
    assert site.ask("/text?_live=counter-1", {"_seal": good, "_call": "add"})[2] == "plain"
    assert site.ask("/nowhere?_live=counter-1", {"_seal": good, "_call": "add"})[0] == 404
    for call in ("remove", "add {}", "add ", "Add", 'add {"count":7}', "@patch:add", "view"):
        status, _, again = site.press(page, "counter-1", call)
        assert status == 403 and counts(again) == ["3", "5"], call
    status, _, again = site.press(page, "counter-1", "add", {"count": "9"})
    assert status == 403 and counts(again) == ["3", "5"]


def records(site):
    """A press reaches the record that the person saw, or nothing."""
    page = site.ask("/records?ids=1-2-3")[2]

    # A seal holds neither "~" nor "%", so it cannot hold the code by chance.
    assert "47~11" not in page

    names = ids(page)
    assert len(set(names)) == 3 and all(re.fullmatch("record-[0-9a-f]{12}", name) for name in names)

    def press(call, status, page=page, name=names[0], ids="1-2-3", likes=0, code="47~11"):
        got, _, answer = site.press(page, name, call, path=f"/records?ids={ids}&likes={likes}&code={code}")
        assert got == status, (call, ids, got)
        return answer

    assert "erased 1" in press("erase", 200)
    # What no action reads may change in between.
    assert "erased 1" in press("erase", 200, likes=5)
    # The ID names it, so it is the same one in another place, and gone when
    # its record is.
    moved = press("erase", 200, ids="7-1-2-3")
    assert re.findall(r"erased \d", moved) == ["erased 1"] and ids(moved)[1] == names[0]
    assert "erased" not in press("erase", 409, ids="2-3")
    # One record twice is two components.
    twice = ids(site.ask("/records?ids=1-1")[2])
    assert twice == [names[0], names[0] + "-2"]
    # A hidden value is signed too, and nobody can read it in the page.
    assert "Inside" not in press("unlock", 409, code="47~12")
    inside = press("unlock", 200)
    assert state(inside, names[0]) == {"open": True} and inside.count("47~11") == inside.count("&amp;code=47~11")
    assert re.findall(r"Inside \d", inside) == ["Inside 1"]
    for name in names[:2]:
        assert "Inside" not in press("erase", 409 if name == names[0] else 200, page=inside, name=name, ids="4-2-3")
    assert json.loads(site.ask("/moved")[2]) == json.loads(site.ask("/moved?whole")[2]) == {}
    assert json.loads(site.ask("/moved?same")[2]) == {"open": True}


def posted(site):
    """A form that no page of this site sends is refused, never a fault."""
    mark = "mark" * 4
    kind = f"multipart/form-data; boundary={mark}"

    def send(at, name, call, parts):
        page = site.ask(at)[2]
        body = b""
        for key, value, file in [("_seal", seal(page, name), None), ("_call", call, None), *parts]:
            body += f'--{mark}\r\nContent-Disposition: form-data; name="{key}"'.encode()
            body += b"" if file is None else f'; filename="{file}"\r\nContent-Type: image/png'.encode()
            body += b"\r\n\r\n" + (value if isinstance(value, bytes) else value.encode()) + b"\r\n"
        return site.ask(f"{at}?_live={name}", body + f"--{mark}--\r\n".encode(), Content_Type=kind)

    for parts in ([("caption", PNG, "a.png")], [("caption", "one", None), ("caption", "two", None)]):
        assert send("/photos", "photos-1", "add", parts)[0] == 403
    # The page cannot hold it, which it says beside the input.
    status, _, page = send("/search", "search-1", "", [("_set.query", "x" * 20_000, None)])
    assert status == 422 and state(page, "search-1") == {} and 'aria-invalid="true"' in page
    for body in ("a=1&" * 2_000, "a=1&" * 200_000, "&" * 900_000):
        assert site.ask("/?_live=counter-1", body, Content_Type=FORM)[0] == 400
    # Only the answer to a press leaves the page out.
    assert "<h1>" in site.ask("/", X_KScript_Component="1")[2]


def renewed(cli, root):
    """The same key and a new version of the site, with other types."""
    app = project(root, "renewed")
    source = (app / "main.kscript").read_text(encoding="utf-8")
    pages = []
    os.environ["KSCRIPT_SECRET"] = SECRET
    try:
        for sort in ("newest, name", "oldest, name"):
            text = source.replace("enum Sort { newest, name }", f"enum Sort {{ {sort} }}").replace("Sort.newest", "Sort." + sort.split(",")[0])
            (app / "main.kscript").write_text(text.replace('"newest"', f'"{sort.split(",")[0]}"'), encoding="utf-8")
            run([cli, "lock", "main.kscript"], app)
            with listening([cli, "serve", "main.kscript", "--port", "0", "--locked"], app) as (_, address):
                site = Site(address)
                if not pages:
                    page = site.ask("/search", Host="site.test")[2]
                    status, _, page = site.press(page, "search-1", "draw", {"_set.sort": "newest"}, path="/search", Host="site.test")
                    assert status == 200 and state(page, "search-1") == {"sort": "newest"}
                    pages.append(page)
                    continue
                # The page starts again, and the next press works.
                status, _, page = site.press(pages[0], "search-1", "draw", path="/search", Host="site.test")
                assert status == 409 and state(page, "search-1") == {} and shown(page, "sort") == "oldest false"
                assert site.press(page, "search-1", "draw", path="/search", Host="site.test")[0] == 200
    finally:
        del os.environ["KSCRIPT_SECRET"]


def values(site):
    ada = {"X_Person": "Ada"}
    page = site.ask("/basket", **ada)[2]
    first = calls(page)[0]
    assert json.loads(first.removeprefix("remove ")) == {"id": 1, "name": 'Apple & "pear"'}
    status, _, page = site.press(page, "basket-1", first, path="/basket", **ada)
    assert status == 200 and shown(page, "last") == 'Apple & "pear" of Ada'
    # The page passes the owner in, so it never travels. Only changes do.
    assert set(state(page, "basket-1")) == {"gone", "last"}
    # A value that no button holds, a button that is off and one of somebody else.
    for call, who in ((first, ada), (calls(page)[0].replace("2", "9"), ada), ('remove {"id":99,"name":"everything"}', {})):
        assert site.press(page if who else site.ask("/basket")[2], "basket-1", call, path="/basket", **who)[0] == 403
    assert site.press(site.ask("/basket")[2], "basket-1", "restore", path="/basket")[0] == 403
    # An action reads the owner, so a page of Ada is no page of Bo.
    assert site.press(page, "basket-1", "restore", path="/basket")[0] == 409
    status, _, page = site.press(page, "basket-1", "restore", path="/basket", **ada)
    assert status == 200 and state(page, "basket-1")["gone"] == []


def state(page, name):
    import base64
    payload = seal(page, name).split(".")[2]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def typing(site):
    status, _, page = site.ask("/search?query=che")
    assert shown(page, "count") == "1 found" and 'value="che"' in page
    where = dict(path="/search?query=che")
    sent = {"_set": "query sort exact", "_set.query": "br", "_set.sort": "name"}
    status, _, page = site.press(page, "search-1", "", sent, **where)
    assert status == 200 and shown(page, "count") == "1 found" and shown(page, "sort") == "name false"
    status, _, page = site.press(page, "search-1", "draw", {**sent, "_set.exact": "on"}, **where)
    assert status == 200 and shown(page, "count") == "0 found" and shown(page, "sort") == "name true"
    # `_set` says that an empty tick box was there.
    status, _, page = site.press(page, "search-1", "", {**sent, "_set.query": ""}, **where)
    assert status == 200 and shown(page, "count") == "3 found" and shown(page, "sort") == "name false"
    for bad in ({"_set.sort": "size"}, {"_set.found": "1"}, {"query": "x"}):
        assert site.press(page, "search-1", "", bad, **where)[0] == 403, bad


GOOD = dict(title="Tea", seats="3", price="", notes="\r\none <b>\r\ntwo", size="large", tags=["a", "c"], colours="blue")


def fields(site):
    page = site.ask("/order")[2]

    def send(status, page=page, **changes):
        sent = {name: value for name, value in {**GOOD, **changes}.items() if value is not None}
        got, _, answer = site.press(page, "order-1", "add", sent, path="/order")
        assert got == status, (changes, got, refused(answer))
        return answer

    done = send(200)
    assert shown(done, "saved") == "Tea|3|null|\r\none <b>\r\ntwo|false|large|a+c|blue" and refused(done) == []
    assert holds(done, "title", "")
    many = send(200, gift="on", price="2.5", tags=None, colours=["red", "blue"])
    assert shown(many, "saved") == "Tea|3|2.5|\r\none <b>\r\ntwo|true|large||red+blue"
    # What was typed stays, each with its own message, and nothing ran.
    kept = send(422, title="T", seats="", price="x", size=None, gift="on", page=done)
    assert refused(kept) == ["title", "seats", "price", "size", "size"] and shown(kept, "saved") == shown(done, "saved")
    assert holds(kept, "title", "T") and holds(kept, "price", "x") and "one &lt;b&gt;" in kept
    assert len(re.findall(r"<(?:input|option)[^>]* (?:checked|selected)[^>]*>", kept)) == 4
    for bad in (dict(size="medium"), dict(tags="z"), dict(colours=["red", "green"]), dict(saved="x"), dict(nope="1")):
        send(403, **bad)
    refusal = send(403, title="Closed")
    assert "No more orders" not in refusal and holds(refusal, "title", "Closed")
    # Leaving a field checks that field and runs nothing.
    checked = send(200, title="T", seats="", _check="title")
    assert refused(checked) == ["title"] and shown(checked, "saved") == ""


def files(site, folder):
    page = site.ask("/photos")[2]
    assert 'enctype="multipart/form-data"' in page

    def send(data, name, sealed=None):
        mark = "mark" * 4
        texts = {"_seal": sealed or seal(page, "photos-1"), "_call": "add", "caption": "Sea"}
        body = b"".join(f'--{mark}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{text}\r\n'.encode() for key, text in texts.items())
        body += f'--{mark}\r\nContent-Disposition: form-data; name="photo"; filename="{name}"\r\nContent-Type: image/png\r\n\r\n'.encode()
        body += data + f"\r\n--{mark}--\r\n".encode()
        status, _, answer = site.ask("/photos?_live=photos-1", body, Content_Type=f"multipart/form-data; boundary={mark}")
        assert 'id="last"' in answer, f"{name}, {len(data)} bytes: status {status} without the component: {answer[:600]!r}"
        return status, shown(answer, "last"), refused(answer)

    # A small one, and one that waits in a file while the page is asked first.
    for size in (100, 2_500_000):
        assert send(PNG + bytes(size), f"p{size}.png") == (200, f"Sea image/png {size + len(PNG)} true", [])
        assert (folder / f"p{size}.png").stat().st_size == size + len(PNG)
    for data, name, status in ((b"", "", 422), (PNG + bytes(3_010_000), "over.png", 422), (PNG + bytes(3_500_000), "far.png", 413)):
        assert send(data, name) == (status, "", ["photo"]), name
    assert send(PNG + bytes(2_500_000), "old.png", sealed="1.1.e30.0")[0] == 409
    check_uploads(folder, {folder / "p100.png", folder / "p2500000.png"})


def policies(site, linked=STRICT):
    """Only a page that holds a live component lets the client run."""
    text = "default-src 'none'"
    for path, status, policy, holds in (
            ("/", 200, POLICY, True), ("/basket", 200, POLICY, True), ("/lazy", 200, POLICY, True),
            ("/pages/maybe", 200, STRICT, False), ("/pages/maybe?show=true", 200, POLICY, True),
            # The page names its own policy, and nobody names the wider one.
            ("/pages/strict", 200, text, True), ("/pages/wide", *((200, POLICY) if linked == POLICY else (500, text)), False),
            # Not found, with and without a component. A server error says nothing.
            ("/pages/lost", 404, STRICT, False), ("/pages/lostLit", 404, POLICY, True), ("/none", 404, text, False),
            ("/pages/down", 503, text, False), ("/pages/thrown", 500, text, False), ("/members", 403, text, False),
            # A component was drawn, and it is not on the page.
            ("/pages/caught", 200, STRICT, False), ("/pages/unused", 200, STRICT, False), ("/pages/quoted", 200, text, True),
            ("/pages/data", 200, text, False), ("/pages/onward", 303, text, False), ("/file", 200, text + "; sandbox", False),
            # The client alone follows links. It adds nothing by itself.
            ("/pages/linked", 200, linked, False),
            # Only what was drawn and is there counts, not an ID that looks like it.
            ("/pages/named/live-lamp-1", 200, linked, False), ("/pages/swapped/live-lamp-1", 200, STRICT, False),
            # Of another package: a page, words in a page, and a component.
            ("/pages/whole", 200, STRICT, False), ("/pages/theirs", 200, STRICT, False), ("/pages/theirs?live=true", 200, POLICY, True)):
        got, headers, page = site.ask(path)
        assert (got, headers["Content-Security-Policy"], bool(ids(page))) == (status, policy, holds), (path, got, headers["Content-Security-Policy"])
        assert site.ask(path, method="HEAD")[1]["Content-Security-Policy"] == policy, path
        # The host itself writes the 500 of a page that asks for a policy it may not have.
        assert headers["X-Content-Type-Options"] == "nosniff" and (got == 500 or headers["X-Frame-Options"] == "DENY"), path
    # A refused press is still a page with a component.
    page = site.ask("/")[2]
    assert site.press(page, "counter-1", "nope")[1]["Content-Security-Policy"] == POLICY
    # Nothing of that request counts for the next one of the same worker.
    for path, status, policy in (("/pages/maybe", 200, STRICT), ("/", 200, POLICY), ("/pages/unused", 200, STRICT),
            # An error page is like any other: only what it holds counts.
            ("/pages/lostLit", 404, POLICY), ("/pages/lost", 404, STRICT), ("/pages/lostLit", 404, POLICY), ("/pages/down", 503, text)):
        got, headers, _ = site.ask(path)
        assert (got, headers["Content-Security-Policy"]) == (status, policy), path
        if headers.get("Connection") != "close":
            assert got < 500 and headers.get("Keep-Alive") == "timeout=3", path
        # Explicit close must still work on a host supporting persistent HTTP.
        got, headers, _ = site.ask(path, Connection="close")
        assert (got, headers["Content-Security-Policy"], headers["Connection"]) == (status, policy, "close"), path
    # What a page that is not there shows of the address is text, never markup.
    for asked in ("%3Cscript%3Ealert(1)%3C/script%3E", "x%22%3E%3Cscript%3Ealert(1)%3C/script%3E"):
        status, headers, page = site.ask("/pages/missing/" + asked)
        assert (status, headers["Content-Security-Policy"], ids(page)) == (404, POLICY, ["missing-1"]), (asked, status)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page and page.count("<script") == 1, asked
    # The strict page works too.
    status, headers, page = site.press(site.ask("/pages/strict")[2], "lamp-1", "press", path="/pages/strict")
    assert status == 200 and "Lamp is true" in page and headers["Content-Security-Policy"] == text


def sent(site, folder):
    """No file that a visitor sent or named is a script for a browser, though it is saved whole."""
    source = b"window.ran = true"
    (folder / "sent.txt").write_bytes(source)
    try:
        for name in ("a.js", "a.mjs", "a.JS", "a.txt.js"):
            (folder / name).write_bytes(source)
            for path in (f"/kept/{name}", f"/renamed/{name}", f"/made/{name}"):
                status, headers, body = site.ask(path)
                assert (status, headers["Content-Type"], body) == (200, "application/octet-stream", source.decode()), path
                assert headers["X-Content-Type-Options"] == "nosniff" and headers["Content-Disposition"].startswith("attachment"), path
        for name in ("a.cjs", "a.jsx", "a.json", "a.html", "a.svg", "a.csv", "a.xml", "a", "a.js.txt", "a.webmanifest"):
            assert "javascript" not in site.ask(f"/made/{name}")[1]["Content-Type"], name
    finally:
        for name in ("sent.txt", "a.js", "a.mjs", "a.JS", "a.txt.js"):
            (folder / name).unlink(missing_ok=True)


def everywhere(cli, root):
    """One line in `http.headers` is the policy of every page, live or not. Without it each has its own."""
    line = "default-src 'none'; style-src 'self'"
    text = "default-src 'none'"
    for name, given, live, plain in (("site-line", dict(headers={"Content-Security-Policy": line}), line, line), ("no-line", {}, POLICY, STRICT)):
        app = project(root, name, **given)
        run([cli, "lock", "main.kscript"], app)
        with listening([cli, "serve", "main.kscript", "--port", "0", "--locked"], app) as (_, address):
            site = Site(address)
            for path, status, policy, holds in (
                    ("/", 200, live, True), ("/basket", 200, live, True), ("/pages/maybe?show=true", 200, live, True), ("/pages/lostLit", 404, live, True),
                    ("/pages/maybe", 200, plain, False), ("/pages/unused", 200, plain, False), ("/pages/lost", 404, plain, False), ("/pages/linked", 200, plain, False),
                    # The answer itself comes first. An error and a text have no page to widen.
                    ("/pages/strict", 200, text, True), ("/pages/down", 503, text, False), ("/pages/quoted", 200, text, True)):
                for method in ("GET", "HEAD"):
                    got, headers, page = site.ask(path, method=method)
                    assert (got, headers.get_all("Content-Security-Policy")) == (status, [policy]), (name, method, path, got, headers["Content-Security-Policy"])
                    assert method == "HEAD" or bool(ids(page)) == holds, (name, path)
            # A button still works as a form that loads the page again.
            status, headers, page = site.press(site.ask("/pages/maybe?show=true")[2], "lamp-1", "press", path="/pages/maybe?show=true")
            assert (status, headers["Content-Security-Policy"]) == (200, live) and "Lamp is true" in page, (name, status)


def chosen(cli, root):
    """No handler and no other package sends a page under the wider policy, or a script."""
    app = project(root, "chosen")
    # The package may answer a request, so only the rule itself refuses it.
    spec = json.loads((app / "kscript.json").read_text(encoding="utf-8"))
    spec["dependencies"]["acme/pages"]["listen"] = True
    (app / "kscript.json").write_text(json.dumps(spec), encoding="utf-8")
    main = app / "main.kscript"
    index = app / "acme/src/index.kscript"
    source, package = (path.read_text(encoding="utf-8") for path in (main, index))
    request = "{status: http.ok, method: http.Method.GET, path: \"/\", query: \"\", headers: {}, body: \"\"}"

    def code(own="", theirs=""):
        main.write_text('import "acme/pages" as acme\n' + source + own, encoding="utf-8")
        index.write_text(package + theirs, encoding="utf-8")
        result = subprocess.run([cli, "lock", "main.kscript"], cwd=app, capture_output=True, text=True, encoding="utf-8")
        found = json.loads(result.stdout).get("diagnostics")
        return found[0]["code"] if found else None

    assert code("fn mine(): string => http.livePolicy\n", "export fn mine(): string => http.livePolicy\n") is None
    allowed = f"(): bool => http.respond({request}, http.ok, \"x\")\n"
    assert code("fn mine" + allowed, "export fn mine" + allowed) is None
    for name, given in (("respondLive", f"({request}, http.ok, \"x\")"), ("respondScript", f"({request}, \"x\")")):
        call = f"http.{name}"
        for body in (f"(): bool => {call}{given}\n", f"() {{ let send = {call}\n send{given} }}\n", f"() => [1]->map({call})\n",
                     f"(): any => {call}\n", f"(): any => {{send: {call}}}\n", f"(): string => \"{{{call}{given}}}\"\n"):
            assert code(own="fn mine" + body) == "KS_GRANT", (name, body)
            assert code(theirs="export fn mine" + body) == "KS_GRANT", (name, body)


def browsers(command, cwd, last):
    script = Path(__file__).with_name("live_browser.js")

    def check(name):
        # Each browser creates and removes files with the same names, including sent.txt.
        with tempfile.TemporaryDirectory() as folder:
            kept = Path(folder).resolve()
            with listening([*command, "--write", kept, "--read", kept, *last], cwd) as (server, address):
                given = json.dumps(dict(origin="http://%s:%d" % address, folder=str(kept)))
                try:
                    subprocess.run(["node", script], input=given.encode(), check=True, timeout=600,
                                   env={**os.environ, "BROWSERS": name})
                except subprocess.SubprocessError:
                    print(name, "server exit code:", server.poll(), flush=True)
                    server.kill()
                    print(name, "server said:", server.stderr.read()[-20_000:].decode(errors="replace"), flush=True)
                    raise

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(check, os.environ.get("BROWSERS", "chromium").split(",")))


def main():
    options = argparse.ArgumentParser()
    options.add_argument("kscript", type=Path)
    mode = options.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true")
    mode.add_argument("--browser-only", action="store_true")
    options.add_argument("--runtime", choices=("vm", "built"))
    options = options.parse_args()
    if options.runtime and not options.browser_only:
        raise SystemExit("--runtime requires --browser-only")
    cli = options.kscript.resolve()
    assert (PACKAGE / "src/client.kscript").read_text(encoding="utf-8") == written()[0], "Run python3 -B tools/live_client.py"
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        app = project(root, "app")
        run([cli, "lock", "main.kscript"], app)
        run([cli, "check", "main.kscript", "--locked"], app)
        exe = root / ("live" + SUFFIX)
        run([cli, "build", "main.kscript", "--out", exe, "--locked"], app)
        for kind, command, cwd, last in (("vm", [cli, "serve", "main.kscript", "--port", "0"], app, ["--locked"]),
                                         ("built", [exe, "--serve", "--listen", "127.0.0.1:0"], root, [])):
            if options.browser_only:
                if options.runtime and options.runtime != kind:
                    continue
                browsers(command, cwd, last)
                print(kind, "browser tests passed")
                continue
            kept = root / ("files-" + kind)
            kept.mkdir()
            with listening([*command, "--write", kept, "--read", kept, *last], cwd) as (server, address):
                site = Site(address)
                try:
                    seals(site)
                    policies(site)
                    records(site)
                    posted(site)
                    values(site)
                    typing(site)
                    fields(site)
                    files(site, kept)
                    sent(site, kept)
                    parts(site)
                except BaseException:
                    # A 500 or a fault says why only here.
                    server.kill()
                    said = server.stderr.read().decode(errors="replace")[-4000:]
                    print(f"The {kind} server said:\n{said}", file=sys.stderr, flush=True)
                    raise
            if options.browser:
                browsers(command, cwd, last)
            print(kind, "passed")
        if options.browser_only:
            return
        renewed(cli, root)
        # With the line of the readme the client also runs on a page that has only links.
        line = project(root, "line", contentSecurityPolicy=[POLICY])
        run([cli, "lock", "main.kscript"], line)
        # One worker answers all of them, one after the other.
        with listening([cli, "serve", "main.kscript", "--port", "0", "--workers", "1", "--locked"], line) as (_, address):
            policies(Site(address), linked=POLICY)
        everywhere(cli, root)
        chosen(cli, root)
    print("live components passed")


if __name__ == "__main__":
    main()
