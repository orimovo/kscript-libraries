"""Check the optional client of kscript/component, on the locked VM and standalone.

Run with python3 -B tests/component_client.py /path/to/kscript /path/to/kscript-services.
Every HTTP check runs without a browser. Add --browser for the Chromium cases in
component_client.js, with scripts on, off and blocked. They need Node with
Playwright on its module path. CHROMIUM_EXECUTABLE_PATH selects a browser.
"""

import argparse
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
from urllib.parse import urlencode

import newer
from reactive import configure
from web import listening
from webstack import FORM, ROOT, SUFFIX, counter_model, run


PACKAGE = ROOT / "libraries/kscript-component"
CLIENT = PACKAGE / "client/component.js"
POLICY = ("default-src 'none'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
          "form-action 'self'; base-uri 'none'")


def programs(cli, root):
    app = root / "app"
    (app / "public").mkdir(parents=True)
    shutil.copyfile(CLIENT, app / "public/component.js")
    deps = {}
    for name in "html http view web middleware component router query sql service".split():
        shutil.copytree(ROOT / f"libraries/kscript-{name}", app / f"kscript-{name}")
        deps["kscript/" + name] = {"path": "kscript-" + name}
    counter_model(app, deps)
    deps["kscript/sql"]["service"] = deps["example/counters"]["service"] = True
    shutil.copyfile(PACKAGE / "examples/enhanced-counters.kscript", app / "main.kscript")
    spec = dict(schemaVersion=1, dependencies=deps, http=dict(contentSecurityPolicy=[POLICY]))
    (app / "kscript.json").write_text(json.dumps(spec), encoding="utf-8")
    probe = app / "probe.test.kscript"
    # A region is read from a path on this site, and answers only these statuses.
    for call in ['component.region("a", 1, "//evil.invalid", content)', 'component.region("a", 1, "https://evil.invalid", content)',
                 'component.region("a", 1, "/x\\\\y", content)', 'component.region("a.b", 1, "/x", content)',
                 'component.partial(content, 200 + 303 - 200)', 'component.partial(content, 503)']:
        probe.write_text('import "kscript/component" as component\nimport "kscript/view" as view\n'
                         f'let content = view.inline("x")\necho {call}\n', encoding="utf-8")
        run([cli, "run", probe.name], app, "KS_THROW")
    probe.unlink()
    run([cli, "lock", "main.kscript"], app)
    run([cli, "check", "main.kscript", "--locked"], app)
    exe = root / ("counters" + SUFFIX)
    run([cli, "build", "main.kscript", "--out", exe, "--locked"], app)
    yield [cli, "run", "main.kscript"], app, ["--locked"]
    yield [exe], root, []


def exercise(address, session, database):
    """The client asks for one component. Nothing else about the request differs."""
    cookie, _, tokens = session

    def request(path, fields=None, status=200, asked=None, **extra):
        headers = {"Cookie": cookie, "Content-Type": FORM, "Sec-Fetch-Site": "same-origin", **extra}
        if asked:
            headers["X-KScript-Component"] = asked
        with closing(http.client.HTTPConnection(*address, timeout=8)) as client:
            client.request("GET" if fields is None else "POST", path, fields and urlencode(fields), headers)
            reply = client.getresponse()
            body = reply.read()
        assert reply.status == status, (path, asked, reply.status, status)
        return reply, body.decode("utf-8")

    def rows():
        with closing(sqlite3.connect(database)) as db:
            return db.execute("SELECT owner, id, label, count, revision FROM counters ORDER BY owner, id").fetchall()

    def regions(page):
        return re.findall(r'data-live-key="(\w+)" data-live-revision="(\d+)" data-live-url="([^"]+)"', page)

    def form(action, revision, key="left", **fields):
        return dict(_action=action, _scope=f"{key}.{revision}", _token=tokens[key], **fields)

    reply, script = request("/static/component.js")
    assert script == CLIENT.read_text(encoding="utf-8")
    assert reply.getheader("Content-Type").startswith("text/javascript")

    reply, page = request("/")
    assert reply.getheader("Content-Security-Policy") == POLICY and reply.getheader("Cache-Control") == "no-store"
    assert regions(page) == [("left", "0", "/live/left"), ("right", "0", "/live/right")]
    assert page.count("<script") == 1 and '<script type="module" src="/static/component.js"></script>' in page

    # One component is not a page. A header for another component changes nothing.
    reply, part = request("/live/left", asked="left")
    assert regions(part) == [("left", "0", "/live/left")] and "<html" not in part and "<script" not in part
    assert reply.getheader("Cache-Control") == "no-store" and "script-src" not in reply.getheader("Content-Security-Policy")
    for other in ("right", "Left", "left,right", "*"):
        request("/live/left", status=303, asked=other)

    # Every refusal is the same with and without the header, and writes nothing.
    start = rows()
    good = form("increment", 0)
    for asked in (None, "left"):
        for fields, status, extra in [
            (dict(good, _token="0" * 64), 403, {}),
            (dict(good, _token=tokens["right"]), 403, {}),
            (dict(good, _scope="right.0"), 403, {}),
            (dict(good, _action="reset"), 403, {}),
            (good, 403, {"Sec-Fetch-Site": "cross-site"}),
            (good, 403, {"Cookie": "session=unknown"}),
            (good, 415, {"Content-Type": "text/plain"}),
            (form("increment", 1), 409, {}),
            (form("rename", 0, label=" "), 422, {}),
        ]:
            request("/live/left", fields, status, asked, **extra)
    assert rows() == start

    # A page redirects after a change. The client gets the new state at once.
    reply, _ = request("/live/left", good, 303)
    assert reply.getheader("Location") == "/"
    _, part = request("/live/left", form("increment", 1), asked="left")
    assert regions(part) == [("left", "2", "/live/left")] and "Count is 2" in part
    _, part = request("/live/left", form("increment", 1), 409, "left")
    assert regions(part) == [("left", "2", "/live/left")]
    # Saved, but signed out before the reload. That is no refusal.
    owner, csrf = None, session[1]
    for asked in ("right", None):
        with closing(sqlite3.connect(database)) as db, db:
            owner, revision = db.execute("SELECT s.owner, c.revision FROM sessions s JOIN counters c ON c.owner = s.owner AND c.id = 'right' WHERE s.cookie = ?", (cookie,)).fetchone()
            db.execute("CREATE TRIGGER leave AFTER UPDATE ON counters BEGIN DELETE FROM sessions WHERE owner = NEW.owner; END")
        request("/live/right", form("increment", revision, "right"), 503, asked)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("DROP TRIGGER leave")
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (cookie, owner, csrf))
            assert db.execute("SELECT revision FROM counters WHERE owner = ? AND id = 'right'", (owner,)).fetchone() == (revision + 1,)
    _, part = request("/live/left", form("rename", 2, label=" "), 422, "left")
    assert regions(part) == [("left", "2", "/live/left")] and 'aria-invalid="true"' in part


def chromium(address, sessions, database, client):
    config = dict(origin=f"http://{address[0]}:{address[1]}", database=str(database), client=str(client),
                  sessions=[cookie.removeprefix("session=") for cookie, _, _ in sessions])
    subprocess.run(["node", ROOT / "tests/component_client.js"], input=json.dumps(config).encode(), timeout=240, check=True)


def main(cli, provider, root, browser):
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")
    for command, cwd, flags in programs(cli, root):
        service, sessions = configure(provider, root / ("vm" if flags else "standalone"))
        database = service.parent / "state.sqlite"
        grants = ["--serve", "--workers", "4", "--listen", "127.0.0.1:0", "--service", service, "--public", root / "app/public"]
        with listening([*command, *grants, *flags], cwd) as (server, address):
            try:
                exercise(address, sessions[0], database)
                if browser:
                    chromium(address, sessions[1:], database, CLIENT)
            except Exception:
                server.kill()
                print(server.communicate(timeout=8))
                raise
            assert server.poll() is None
    print("Component client: the same checks and writes with and without it, on VM and standalone")
    if browser:
        print("Chromium: loading, focus, retry and conflict passed with scripts on, off and blocked")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    if newer.live(args.kscript.resolve(strict=True)):
        raise SystemExit(0)
    with tempfile.TemporaryDirectory() as tmp:
        main(args.kscript.resolve(strict=True), args.provider.resolve(strict=True), Path(tmp).resolve(), args.browser)
