"""The one-import bundle kscript/website: what it offers, installs and serves.

Run with python3 -B tests/website.py /path/to/kscript. Uses loopback only.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from local_packages import drop_range
from locks import holds_no_rights
from web import HOST, listening, send, verify

ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = ROOT / "libraries"
sys.path.insert(0, str(ROOT / "tools"))
from catalog import CATALOG, build  # noqa: E402

BUNDLE = "kscript/website"
# kscript/web is called app, because most people name the whole import web.
MEMBERS = {name: f"kscript/{name}" for name in ("component", "html", "http", "routes", "view")} | {"app": "kscript/web"}
INSTALLED = {*MEMBERS.values(), *(f"kscript/{name}" for name in ("middleware", "policy", "query", "router"))}
LINE = re.compile(r'export import "([^"]+)" as (\w+)')
# Uses each member once: words written bare, types, functions and constants.
SOURCE = '''import "kscript/website" as web

component Badge {
    text: string
    action clear() => {text: ""}
    ```html
    <b>{text}</b><button on:click={clear}>Clear</button>
    ```
}
view Home(name: string, policy: string) {
    ```html
    <h1 title="{policy}">Hello, {name}!</h1>{Badge(text: "new <1>")}
    ```
}
fn home(request: web.http.Request): web.view.Html => Home("world", web.http.livePolicy)
fn health(): web.app.Response => web.routes.json('{"ok":true}')
fn plain(): web.app.Response => web.routes.html(web.html.escape("<b>"), web.http.created)

routes {
    get("/", home)->name(home)
    get("/health", health)->name(health)
    get("/plain", plain)->name(plain)
}
'''


def manifest(name):
    return json.loads((LIBRARIES / name.replace("/", "-") / "kscript.json").read_text(encoding="utf-8"))


def check_contents():
    """The bundle is a list of libraries and nothing else."""
    data = manifest(BUNDLE)
    assert "-" not in data["version"], "lib add without a selector takes stable versions only"
    lines = (LIBRARIES / "kscript-website/src/index.kscript").read_text(encoding="utf-8").splitlines()
    members = {}
    for doc, line in zip(lines[::2], lines[1::2], strict=True):
        assert doc.startswith("/// "), doc
        target, name = LINE.fullmatch(line).groups()
        assert name not in members, line
        members[name] = target
    assert members == MEMBERS, members
    assert data["dependencies"] == {target: {"shared": True} for target in members.values()}, data
    closure, pending = set(), list(members.values())
    while pending:
        name = pending.pop()
        if name not in closure:
            closure.add(name)
            pending.extend(manifest(name).get("dependencies", {}))
    assert closure == INSTALLED, closure


def catalogue(root):
    """Every package, whichever release it waits for. The compiler of the tests has what they need."""
    libraries = root / "tree/libraries"
    for name in ("libraries", "providers"):
        shutil.copytree(ROOT / name, root / "tree" / name)
    for path in libraries.glob("kscript-*/kscript.json"):
        drop_range(path)
    editor = root / "kscript-ide.vsix"
    identity = dict(publisher="orimovo", name="kscript-ide", version=manifest("kscript/ide")["version"])
    with ZipFile(editor, "w") as archive:
        archive.writestr("extension/package.json", json.dumps(identity))
    build(editor, root / "catalogue", libraries=libraries)
    return root / "catalogue" / CATALOG


def check_project(kscript, root):
    def cli(*args, error=None, cwd=root):
        proc = subprocess.run([kscript, *args], cwd=cwd, env=env, capture_output=True, timeout=120)
        reply = json.loads(proc.stdout)
        assert (proc.returncode == 0) == (error is None), (args, reply)
        if error:
            assert reply["diagnostics"][0]["code"] == error, (args, reply)
            return reply["diagnostics"][0]
        return reply["result"]

    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"))
    env.pop("KSCRIPT_ENV", None)
    env["KSCRIPT_CATALOG"] = str(catalogue(root))
    app = root / "app"
    app.mkdir()
    added = cli("lib", "add", BUNDLE, "--json", cwd=app)
    assert {p["package"] for p in added["installed"]} == INSTALLED | {BUNDLE}, added
    assert added_members(added) == MEMBERS, added
    # One library needs one permission, and nothing was granted.
    assert [(n["package"], n["needs"]) for n in added["needs"]] == [("kscript/routes", ["listen"])], added
    path = app / "kscript.json"
    project = json.loads(path.read_text(encoding="utf-8"))
    assert all(set(d) == {"path", "pin"} for d in project["dependencies"].values()), project

    entry = app / "main.kscript"
    entry.write_text(SOURCE, encoding="utf-8")
    denied = cli("lock", entry.name, error="KS_GRANT", cwd=app)
    assert denied["package"] == "kscript/routes" and denied["needs"] == ["listen"], denied
    # The right belongs to the library that listens. The bundle cannot take it.
    project["dependencies"][BUNDLE]["listen"] = True
    path.write_text(json.dumps(project), encoding="utf-8")
    cli("lib", "get", cwd=app)
    assert cli("lock", entry.name, error="KS_GRANT", cwd=app)["package"] == "kscript/routes"
    del project["dependencies"][BUNDLE]["listen"]
    project["dependencies"]["kscript/routes"]["listen"] = True
    path.write_text(json.dumps(project), encoding="utf-8")
    cli("lib", "get", cwd=app)
    files = cli("lock", entry.name, cwd=app)["files"]
    cli("check", entry.name, "--locked", cwd=app)
    bundle = files["libraries/kscript-website/src/index.kscript"]
    if holds_no_rights(app):
        assert bundle["name"] == BUNDLE, bundle
    else:
        assert bundle["exports"] == added_members(added)

    binary = app / "site.exe"
    cli("build", entry.name, "--out", binary.name, "--locked", cwd=app)
    get = b"GET %s HTTP/1.1\r\n" + HOST + b"\r\n"
    for command in ([kscript, "serve", entry.name, "--port", "0", "--locked"], [binary, "--serve", "--listen", "127.0.0.1:0"]):
        with listening(command, app) as (_, address):
            page = send(address, get % b"/")
            assert page.startswith(b"HTTP/1.1 200 "), page
            for part in (b">Hello, world!</h1>", b"\r\nContent-Security-Policy: default-src 'none'; script-src 'self'; ", b"<b>new &lt;1&gt;</b>", b'value="clear"'):
                assert part in page, (part, page)
            verify(send(address, get % b"/health"), 200, b'{"ok":true}', mime=b"application/json")
            plain = send(address, get % b"/plain")
            assert plain.startswith(b"HTTP/1.1 201 ") and plain.endswith(b"&lt;b&gt;"), plain
    print(f"Served a page with one import of {BUNDLE} on the VM and standalone")


def added_members(added):
    return {m["member"]: m["package"] for m in added["members"]}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    kscript = parser.parse_args().kscript.resolve(strict=True)
    check_contents()
    with tempfile.TemporaryDirectory() as folder:
        check_project(kscript, Path(folder).resolve())
