"""Test script-free components on the locked VM and standalone. Add --browser for Playwright.

Counters built at run time and a declared component run the same requests.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from html import escape
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
from urllib.parse import urlencode

import newer
from web import listening
from webstack import FORM, ROOT, SCHEMA, SUFFIX, counter_model, run, seed


POLICY = "default-src 'none'; frame-src 'self'; frame-ancestors 'self'; form-action 'self'; base-uri 'none'"


def programs(cli, root, example):
    app = root / "app"
    app.mkdir()
    deps = {}
    for name in "html http view web middleware component router query sql service".split():
        package = "kscript-" + name
        shutil.copytree(ROOT / "libraries" / package, app / package)
        deps["kscript/" + name] = {"path": package}
    counter_model(app, deps)
    shutil.copyfile(app / "kscript-component/examples" / example, app / "main.kscript")
    manifest = app / "kscript.json"
    def write():
        manifest.write_text(json.dumps(dict(schemaVersion=1, dependencies=deps)), encoding="utf-8")

    write()
    run([cli, "lock", "main.kscript"], app, "KS_GRANT")
    deps["kscript/sql"]["service"] = True
    write()
    run([cli, "lock", "main.kscript"], app, "KS_GRANT")
    deps["example/counters"]["service"] = True
    write()
    probe = app / "probe.test.kscript"
    bad_prefixes = ["//evil.invalid", "https://evil.invalid", "/../path", "/live/", "/x%2Fy", "/live?x", "/x#y"]
    bad_frames = ['"bad.id", "title"', '"id", " "'] + [f'"id", "title", "{base}"' for base in bad_prefixes]
    for args in bad_frames:
        probe.write_text(f'import "kscript/component" as component\necho component.frame({args})\n', encoding="utf-8")
        run([cli, "run", probe.name], app, "KS_THROW")
    probe.write_text('''import "kscript/component" as component
let frame = component.frame("x", '"><script>bad</script>', "/ui/items")
assert(frame->contains('title="&quot;&gt;&lt;script&gt;bad&lt;/script&gt;"'))
assert(frame->contains('src="/ui/items/x"') and not frame->contains("<script>"))
''', encoding="utf-8")
    run([cli, "run", probe.name], app)
    probe.write_text('import "kscript/component" as component\nlet invalid: component.Revision = -1\n', encoding="utf-8")
    run([cli, "lock", probe.name], app, "KS_REFINEMENT")
    run([cli, "lock", "main.kscript"], app)
    run([cli, "check", "main.kscript", "--locked"], app)
    exe = root / ("counters" + SUFFIX)
    run([cli, "build", "main.kscript", "--out", exe, "--locked"], app)
    for command, cwd, flags in [([cli, "run", "main.kscript"], app, ["--locked"]), ([exe], root, [])]:
        run([*command, *flags], cwd, "KS_GRANT")
        yield command, cwd, flags


def configure(provider, root):
    root.mkdir(mode=0o700)
    service = root / ("kscript-services" + SUFFIX)
    shutil.copy2(provider, service)
    db = root / "state.sqlite"
    config = root / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"database": str(db)}), encoding="utf-8")
    # Let the provider initialize its private database before seeding the fixture.
    subprocess.run([service], input=b"", timeout=8, check=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        for statement in SCHEMA:
            conn.execute(statement)
        sessions = seed(conn, 3, {"left", "right"})
    return service, sessions


def exercise(address, sessions, database, declared):
    """`declared` posts the action's own name with the instance and revision in `_scope`."""
    (cookie, token, tokens), (other, _, _) = sessions[:2]
    left, right = "/live/left", "/live/right"

    def request(path, body=None, status=200, session=cookie, site="same-origin", media=FORM):
        headers = {"Cookie": session, "Content-Type": media, "Sec-Fetch-Site": site}
        with closing(http.client.HTTPConnection(*address, timeout=8)) as client:
            client.request("POST" if body is not None else "GET", path, body=body, headers=headers)
            reply = client.getresponse()
            # A typed view also writes `{` as an entity.
            page = reply.read().decode("utf-8").replace("&#123;", "{")
            assert reply.status in (status if isinstance(status, tuple) else (status,)), (path, reply.status, status)
            assert reply.getheader("Cache-Control") == "no-store"
            assert not session or session not in page
            assert token not in page
            assert "<script" not in page and "<style" not in page
            if reply.status in [200, 409] or reply.getheader("Content-Type") == "text/html; charset=utf-8":
                assert reply.getheader("Content-Security-Policy") == POLICY
                assert reply.getheader("Content-Type") == "text/html; charset=utf-8"
                if path == "/":
                    assert all(token not in page for token in tokens.values())
                else:
                    key = path.rsplit("/", 1)[1]
                    sibling = "left" if key == "right" else "right"
                    assert f'<section id="live-{key}">' in page
                    assert f'live-{sibling}' not in page and tokens[sibling] not in page
                    assert '<form method="post"' in page and "<iframe" not in page
                    assert ('role="alert"' in page) == (reply.status in [409, 422])
            else:
                assert all(token not in page for token in tokens.values())
            return reply.status, page

    def shows(key, action, revision):
        return f'name="_scope" value="{key}.{revision}"' if declared else f'value="{key}.{action}.{revision}"'

    request("/", session="", status=403)
    request(left, session="session=unknown", status=403)
    request("/live/unknown", status=403)
    _, page = request("/")
    assert page.count('<iframe ') == 2 and page.count('sandbox="allow-forms allow-same-origin"') == 2
    for key in tokens:
        assert f'name="live-{key}"' in page and f'src="/live/{key}"' in page and f'href="/live/{key}"' in page
        _, instance = request("/live/" + key)
        assert shows(key, "increment", 0) in instance and f'value="{tokens[key]}"' in instance

    def form(action, key="left", **fields):
        sent = dict(_action=action)
        if declared:
            instance, name, *rest = action.split(".", 2)
            sent = dict(_action=name, _scope=".".join([instance, *rest]))
        return urlencode(dict(sent, _token=tokens[key], **fields))

    first = form("left.increment.0")
    request(left, first, 403, other)
    request(left, first, 403, session="")
    request(left, first, 403, session=cookie + "; " + other)
    request(left, first.replace(tokens["left"], token), 403)
    request(left, first, 403, site="cross-site")
    request(left, first, 415, media="text/plain")
    request(left, form("left.increment.0", "right"), 403)
    request(right, form("left.increment.0", "right"), 403)
    request(left, "_action=left.increment.0", 403)
    for bad in ["left.increment", "left.increment.", "left.increment.00", "left.increment.-1",
                "left.increment.0.0", "left.reset.0", "left.increment.9223372036854775808", "left.increment." + "9" * 32]:
        request(left, form(bad), 403)
    request(left, first + "&_token=bad", 400)
    request(left, first + "&%5Faction=right.increment.0", 400)
    request(left, first + "&count=9", 422)
    assert 'aria-invalid="true"' in request(left, form("left.rename.0", label=" "), 422)[1]
    request(left, form("left.increment.1"), 409)
    assert "Tea — Count is 0" in request(left)[1]

    # Two workers may both read revision 0. Only one write may commit.
    with ThreadPoolExecutor(max_workers=2) as workers:
        replies = list(workers.map(lambda _: request(left, first, (200, 409)), range(2)))
    assert sorted(status for status, _ in replies) == [200, 409]
    for _, page in [*replies, request(left, first, 409)]:
        assert "Tea — Count is 1" in page and shows("left", "increment", 1) in page
    label = """雪 "><script>bad()</script> & ' {{>controls}}"""
    safe = escape(label).replace("&#x27;", "&#39;")
    _, changed = request(left, form("left.rename.1", label=label))
    assert safe + " — Count is 1" in changed and shows("left", "increment", 2) in changed
    assert safe in request(left)[1]
    assert "Coffee — Count is 6" in request(right, form("right.increment.0", "right"))[1]
    assert "Tea — Count is 0" in request(left, session=other)[1]
    assert "Coffee — Count is 5" in request(right, session=other)[1]
    request(left, first, 403, session=other)

    with closing(sqlite3.connect(database, isolation_level=None)) as db:
        db.execute("CREATE UNIQUE INDEX distinct_labels ON counters(owner, label)")
        request(left, form("left.rename.2", label="Coffee"), 503)
        db.execute("UPDATE counters SET editable=0 WHERE owner=1 AND id='left'")
        request(left, form("left.rename.2", label="changed"), 403)
        assert "Rename" not in request(left)[1]
        assert db.execute("SELECT label, revision FROM counters WHERE owner=1 AND id='left'").fetchone() == (label, 2)
        db.execute("UPDATE counters SET revision=9223372036854775807 WHERE owner=1 AND id='right'")
        maximum = "right.increment.9223372036854775807"
        _, conflict = request(right, form(maximum, "right"), 409)
        assert shows("right", "increment", 9223372036854775807) in conflict and "Coffee — Count is 6" in conflict
        db.execute("DELETE FROM sessions WHERE owner=1")
        request(left, form("left.increment.2"), 403)
        request("/", status=403)
        assert "Tea — Count is 0" in request(left, session=other)[1]


def chromium(address, cookie):
    # Playwright runs in Node only. Page scripts are disabled in the browser
    # as well as by the response policy. Exercise a real subframe navigation.
    driver = r"""
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
(async () => {
    const browser = await chromium.launch({executablePath: process.env.CHROMIUM_EXECUTABLE_PATH});
    try {
        const origin = process.env.COUNTER_ORIGIN;
        const context = await browser.newContext({javaScriptEnabled: false});
        context.setDefaultTimeout(5000);
        await context.addCookies([{name: "session", value: process.env.COUNTER_SESSION, url: origin}]);
        const page = await context.newPage();
        const stale = await context.newPage();
        await page.goto(origin);
        await stale.goto(origin + "/live/left");
        const left = page.frameLocator('iframe[name="live-left"]');
        const right = page.frameLocator('iframe[name="live-right"]');
        const notes = page.getByLabel("Scratchpad");
        await notes.fill("keep this");
        await right.getByLabel("Name").fill("unsaved");
        const navigations = [];
        page.on("framenavigated", frame => navigations.push(frame.name()));
        await left.getByRole("button", {name: "Tea — Count is 0"}).click();
        await left.getByRole("button", {name: "Tea — Count is 1"}).waitFor();
        assert.deepEqual(navigations, ["live-left"]);
        assert.equal(await notes.inputValue(), "keep this");
        assert.equal(await right.getByLabel("Name").inputValue(), "unsaved");
        await right.getByRole("button", {name: "Rename"}).click();
        await right.getByRole("button", {name: "unsaved — Count is 5"}).waitFor();
        assert.deepEqual(navigations, ["live-left", "live-right"]);
        await stale.getByRole("button", {name: "Tea — Count is 0"}).click();
        await stale.getByRole("alert").waitFor();
        await stale.getByRole("button", {name: "Tea — Count is 1"}).waitFor();
        await page.getByRole("link", {name: "Open left counter"}).click();
        await page.waitForURL(origin + "/live/left");
        await page.getByRole("button", {name: "Tea — Count is 1"}).click();
        await page.getByRole("button", {name: "Tea — Count is 2"}).waitFor();
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    env = dict(os.environ, COUNTER_ORIGIN=f"http://{address[0]}:{address[1]}",
               COUNTER_SESSION=cookie.removeprefix("session="))
    subprocess.run(["node", "-"], input=driver.encode(), env=env, timeout=45, check=True)


def main(cli, provider, root, browser):
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")
    for example, declared in [("counters.kscript", False), ("declared-counters.kscript", True)]:
        area = root / ("declared" if declared else "built")
        area.mkdir()
        serve(cli, provider, area, example, declared, browser)
    print("Scoped counters, session isolation, CSRF, stale writes and form fallback passed for both kinds of component on VM and standalone")
    if browser:
        print("Chromium clicks with JavaScript disabled passed on both backends")


def serve(cli, provider, root, example, declared, browser):
    for command, cwd, flags in programs(cli, root, example):
        service, sessions = configure(provider, root / ("vm" if flags else "standalone"))
        grants = ["--serve", "--workers", "2", "--listen", "127.0.0.1:0", "--service", service]
        with listening([*command, *grants, *flags], cwd) as (server, address):
            try:
                exercise(address, sessions, service.parent / "state.sqlite", declared)
                if browser:
                    chromium(address, sessions[2][0])
            except Exception:
                server.kill()
                print(server.communicate(timeout=8))
                raise
            assert server.poll() is None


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
