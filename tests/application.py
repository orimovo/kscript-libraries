"""Prove an installed application works with no compiler toolchain on PATH."""

from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import urlencode

import newer
from web import listening, send, verify


ROOT = Path(__file__).resolve().parents[1]


def exercise(cli, provider, root):
    work = root / "notebook"

    def run(*args, denied=False, executable=cli, cwd=work):
        result = subprocess.run([executable, *args], cwd=cwd, capture_output=True, timeout=40,
                                env=dict(os.environ, PATH=""))
        if denied:
            assert result.returncode, args
        else:
            assert result.returncode == 0, (args, result.stdout, result.stderr)
        return result

    run("make", "app", work, cwd=root)
    run("check", "main.kscript", "--locked")
    run("test")
    for script in (ROOT / "examples/notebook").glob("*.kscript"):
        shutil.copy(script, work)
    service = root / provider.name
    shutil.copy2(provider, service)
    config = root / "kscript-services.json"
    paths = {name: str(root / f"{name}.sqlite") for name in ("database", "identity")}
    config.write_text(json.dumps(paths), encoding="utf-8")
    config.chmod(0o600)
    manifest = work / "kscript.json"
    for lib in "service@rc http@rc auth@rc sql@rc orm@rc migration@rc database@rc query@rc router@rc web@rc middleware@rc policy@rc json@rc routes@rc html view@rc component@rc".split():
        run("lib", "add", "kscript/" + lib)
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    # routes receives requests itself, so the application delegates listen to it
    # the same way examples/route-groups does.
    spec["dependencies"]["kscript/routes"]["listen"] = True
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    # Only the migrations use kscript/database.
    for name, entry in [("auth", "main"), ("sql", "main"), ("orm", "main"), ("database", "migrate")]:
        run("lib", "get")
        denied = run("lock", entry + ".kscript", denied=True)
        assert b"KS_GRANT" in denied.stdout + denied.stderr, denied
        spec["dependencies"]["kscript/" + name]["service"] = True
        manifest.write_text(json.dumps(spec), encoding="utf-8")
    run("lib", "get")

    def migration(name, version, standalone):
        file = name + ".kscript"
        run("lock", file)
        if standalone:
            exe = work / (name + (".exe" if os.name == "nt" else ""))
            run("build", file, "--out", exe, "--locked")
            flags = []
        else:
            exe = cli
            flags = ["--locked"]
        command = [] if standalone else ["run", file]
        denied = run(*command, *flags, executable=exe, denied=True)
        assert b"KS_GRANT" in denied.stdout + denied.stderr
        for _ in range(2 if version else 1):
            actual = run(*command, "--service", service, *flags, executable=exe).stdout
            output = actual.decode().strip() if standalone else json.loads(actual)["result"]["output"]
            assert output == str(version)
        with closing(sqlite3.connect(paths["database"])) as db:
            assert db.execute("SELECT count(*) FROM sqlite_schema WHERE name='notes'").fetchone() == (version,)

    for standalone in (False, True):
        migration("migrate", 1, standalone)
        migration("rollback", 0, standalone)
    migration("migrate", 1, False)
    run("lock", "main.kscript")
    details = json.loads(run("tree", "main.kscript", "--why", "kscript/auth", "--locked").stdout)["result"]
    assert details["serviceDelegated"] and not details["effectiveGrants"]
    assert len(details["contractSha256"]["types.kscript"]) == 64
    part = work / "libraries/kscript-web/src/types.kscript"
    original = part.read_bytes()
    part.write_bytes(original + b"\n")
    run("check", "main.kscript", "--locked", denied=True)
    part.write_bytes(original)
    output = work / ("notes.exe" if os.name == "nt" else "notes")
    run("build", "main.kscript", "--out", output, "--locked")
    grants = ["--service", service, "--listen", "127.0.0.1:0", "--serve", "--workers", "2"]

    def request(path, status, fields=None, token=None, method=None, site=None):
        client = http.client.HTTPConnection(*address, timeout=12)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if site:
            headers["Sec-Fetch-Site"] = site
        client.request(method or ("POST" if fields is not None else "GET"), path,
                       urlencode(fields) if fields is not None else None, headers)
        response = client.getresponse()
        assert response.getheader("Cache-Control") == "no-store"
        if path.startswith("/editor") and status == 200:
            assert response.getheader("Content-Type") == "text/html; charset=utf-8"
        text = response.read().decode()
        client.close()
        assert response.status == status, (path, response.status, status)
        return text

    saved = 'Joë\'s ☀ & <note> "><script>alert(1)</script> {body} $2'
    escaped = 'Joë&#39;s ☀ &amp; &lt;note&gt; &quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt; &#123;body} $2'

    def editor(token):
        page = request("/editor", 200, token=token)
        assert token not in page and '<script>' not in page and escaped in page
        sealed = re.findall(r'name="_seal" value="([^"]+)"', page)
        assert len(set(sealed)) == 1
        return {"_seal": sealed[0], "_call": "save", "body": "updated"}

    press = "/editor?_live=editor-1"

    def crud(fields, token):
        request("/note", 404, {"body": "absent"}, token, "PUT")
        request("/note", 404, token=token, method="DELETE")
        request("/note", 422, {"body": " "}, token)
        request("/note", 422, {"owner": "other", "body": "ignored"}, token)
        request("/note", 204, {"body": "first"}, token)
        request("/note", 409, {"body": "duplicate"}, token)
        assert request("/note", 200, token=token) == "first"
        request("/note", 204, {"body": saved}, token, "PUT")
        edit = editor(token)
        second = request("/login", 200, fields)
        assert editor(second)["_seal"] != edit["_seal"]
        for denied in [None, "bad"]:
            for path in ("/note", "/editor"):
                assert not request(path, 403, token=denied, method="HEAD")
                assert request(path, 403, token=denied) == "403 Forbidden"
            request("/logout", 403, {}, denied)
            request("/note", 403, {"body": "create"}, denied)
            request("/note", 403, {"body": "change"}, denied, "PUT")
            request("/note", 403, token=denied, method="DELETE")
            request(press, 403, edit, denied)
        request(press, 409, {"_call": "save", "body": "missing"}, token)
        request(press, 409, dict(edit, _seal="1.1.e30.0"), token)
        request(press, 403, dict(edit, _call="delete"), token)
        request(press, 409, edit, second)
        request(press, 403, edit, token, site="cross-site")
        # No form of the page sends a field twice.
        request(press, 403, [*edit.items(), ("body", "two")], token)
        request(press, 422, dict(edit, body=""), token)
        request(press, 403, dict(edit, owner="other"), token)
        request("/editor", 405, edit, token)
        request("/note", 400, [("body", "one"), ("body", "two")], token, "PUT")
        request("/note", 422, {"body": "ignored", "owner": "other"}, token, "PUT")
        request("/note", 400, {"owner": "other"}, token, "DELETE")
        assert request("/note", 200, token=token) == saved
        assert "Saved" in request(press, 200, edit, token, site="same-origin")
        assert request("/note", 200, token=second) == "updated"
        request("/note", 204, token=token, method="DELETE")
        request("/note", 404, token=second)
        request(press, 404, edit, token)
        request("/note", 204, {"body": saved}, token)
        request("/logout", 204, {}, second)
        request("/note", 403, token=second, method="DELETE")
        assert request("/note", 200, token=token) == saved
        return edit

    for i, command in enumerate(([cli, "run", "main.kscript", *grants, "--locked"], [output, *grants])):
        with listening(command, work) as (_, address):
            assert json.loads(request("/health", 200)) == {"ok": True}
            request("/note", 403)
            request("/note", 405, method="PATCH")
            request("/missing", 404)
            # Neither an empty credential nor a duplicate field is a guest.
            for headers, status in [
                (b"Authorization: \r\n", 403),
                (b"Authorization: Bearer bad\r\nauthorization: Bearer bad\r\n", 400),
            ]:
                verify(send(address, b"POST /login HTTP/1.1\r\nHost: localhost\r\n" + headers + b"\r\n"), status)
            if i:
                assert request("/note", 200, token=previous) == saved
                request("/logout", 204, {}, previous)
                request("/note", 403, token=previous)
            for account in ["one", "two"]:
                fields = {"address": f"{account}{i}@example.org", "password": "A long unique passphrase!"}
                request("/register", 202, fields)
                request("/login", 403, dict(fields, password="An incorrect passphrase"))
                token = request("/login", 200, fields)
                assert token
                request("/login", 403, fields, token)
                request("/register", 403, fields, token)
                request("/register", 403, fields, "bad")
                request("/note", 403, token="bad")
                request("/note", 404, token=token)
                if account == "one":
                    edit = crud(fields, token)
                    previous = token
                else:
                    request("/note", 204, {"body": "second"}, token)
                    request(press, 409, edit, token)
                    assert request("/note", 200, token=token) == "second"
                    request("/note", 204, token=token, method="DELETE")
                    assert request("/note", 200, token=previous) == saved
                    request("/logout", 204, {}, token)
                    request("/note", 403, token=token)
                    request("/login", 403, fields, token)

    # Keep app data while replacing only the identity store. Reusing a
    # database-local integer ID must never transfer ownership of a note.
    original = config.read_text(encoding="utf-8")
    alternate = dict(json.loads(original), identity=str(root / "new-identity.sqlite"))
    config.write_text(json.dumps(alternate), encoding="utf-8")
    for i, command in enumerate(([cli, "run", "main.kscript", *grants, "--locked"], [output, *grants])):
        with listening(command, work) as (_, address):
            newcomer = {"address": "one0@example.org", "password": "Different password here"}
            if not i:
                request("/register", 202, newcomer)
            current = request("/login", 200, newcomer)
            request("/note", 404, token=current)
            request("/note", 404, {"body": "replace"}, current, "PUT")
            request("/note", 404, token=current, method="DELETE")
            request("/note", 403, token=previous)
            request("/note", 403, token=previous, method="DELETE")
            request("/note", 204, {"body": "new account"}, current)
            request(press, 409, edit, current)
            request("/note", 204, token=current, method="DELETE")
    config.write_text(original, encoding="utf-8")
    with listening([output, *grants], work) as (_, address):
        assert request("/note", 200, token=previous) == saved
        request("/note", 403, token=current)
    with closing(sqlite3.connect(paths["database"])) as db:
        assert db.execute("SELECT body FROM notes").fetchall() == [(saved,), (saved,)]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    if not newer.understands(Path(sys.argv[1]).resolve()):
        raise SystemExit
    with tempfile.TemporaryDirectory() as directory:
        catalogue = Path(directory) / "catalogue.json"
        newer.catalogue(catalogue)
        os.environ["KSCRIPT_CATALOG"] = str(catalogue)
        exercise(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory).resolve())
    print("Notebook passed locked VM and standalone CRUD, form CSRF, escaping, isolation and rollback")
