"""Prove an installed application works with no compiler toolchain on PATH."""

import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlencode

from web import listening, send, verify


ROOT = Path(__file__).resolve().parents[1]


def exercise(cli, provider, work):
    def run(*args, denied=False):
        result = subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=40,
                                env=dict(os.environ, PATH=""))
        if denied:
            assert result.returncode, args
        else:
            assert result.returncode == 0, (args, result.stdout, result.stderr)
        return result

    for script in (ROOT / "examples/notebook").glob("*.kscript"):
        shutil.copy(script, work)
    service = work / provider.name
    shutil.copy2(provider, service)
    config = work / "kscript-services.json"
    config.write_text(json.dumps({name: str(work / f"{name}.sqlite")
                                  for name in ["database", "identity"]}), encoding="utf-8")
    config.chmod(0o600)
    manifest = work / "kscript.json"
    manifest.write_text('{"schemaVersion":1,"dependencies":{}}', encoding="utf-8")
    for lib in "service@rc auth@rc sql@rc orm@rc http@rc query@rc router@rc web@rc".split():
        run("lib", "add", "kscript/" + lib)
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    for name in ["auth", "sql", "orm"]:
        run("lib", "get")
        denied = run("lock", "main.kscript", denied=True)
        assert b"KS_GRANT" in denied.stdout + denied.stderr, denied
        spec["dependencies"]["kscript/" + name]["service"] = True
        manifest.write_text(json.dumps(spec), encoding="utf-8")
    run("lib", "get")
    run("lock", "migrate.kscript")
    run("run", "migrate.kscript", "--locked", denied=True)
    for _ in range(2):
        run("run", "migrate.kscript", "--service", service, "--locked")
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

    def request(path, status, fields=None, token=None):
        client = http.client.HTTPConnection(*address, timeout=12)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if token:
            headers["Authorization"] = "Bearer " + token
        client.request("POST" if fields is not None else "GET", path,
                       urlencode(fields) if fields is not None else None, headers)
        response = client.getresponse()
        assert response.getheader("Cache-Control") == "no-store"
        text = response.read().decode()
        client.close()
        assert response.status == status, (path, response.status, status)
        return text

    saved = "Joë's ☀ & <note> $2"
    for i, command in enumerate(([cli, "run", "main.kscript", *grants, "--locked"], [output, *grants])):
        with listening(command, work) as (_, address):
            assert json.loads(request("/health", 200)) == {"ok": True}
            request("/note", 403)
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
                request("/register", 403, fields, "bad")
                request("/note", 403, token="bad")
                request("/note", 404, token=token)
                if account == "one":
                    request("/note", 204, {"body": saved}, token)
                    assert request("/note", 200, token=token) == saved
                    previous = token
                else:
                    request("/logout", 204, {}, token)
                    request("/note", 403, token=token)
                    request("/login", 403, fields, token)

    # Keep app data while replacing only the identity store. Reusing a
    # database-local integer ID must never transfer ownership of a note.
    original = config.read_text(encoding="utf-8")
    alternate = dict(json.loads(original), identity=str(work / "new-identity.sqlite"))
    config.write_text(json.dumps(alternate), encoding="utf-8")
    with listening([output, *grants], work) as (_, address):
        newcomer = {"address": "new@example.org", "password": "Different password here"}
        request("/register", 202, newcomer)
        current = request("/login", 200, newcomer)
        request("/note", 404, token=current)
        request("/note", 403, token=previous)
    config.write_text(original, encoding="utf-8")
    with listening([output, *grants], work) as (_, address):
        assert request("/note", 200, token=previous) == saved
        request("/note", 403, token=current)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory).resolve())
    print("Notebook passed package installation, grants, migrations, VM and standalone HTTP")
