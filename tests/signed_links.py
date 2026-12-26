"""Run with python3 -B tests/signed_links.py /path/to/kscript /path/to/kscript-services. Loopback only.

A signed link opens its page, and a changed, unsigned or old one does not.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from http_answers import ask
from web import SOURCE, listening


APP = """import "kscript/crypto" as crypto
import "kscript/http" as http
import "kscript/routes" as routes

fn key(): string => "a key of this test, long enough to sign"
fn linked(request: http.Request): bool => crypto.validLink(request->target(), key())
fn file(id: int): string => "file {id}"
fn link(): string => crypto.signLink(routes.url(fileShow, id: 7), key())
fn asked(): string => crypto.signLink(routes.url(fileShow, id: 7, title: "a b"), key(), expires: 1h)
fn brief(): string => crypto.signLink("/files/7", key(), expires: 1s)
fn report(): string => "report"
fn doc(name: string): string => name
fn unasked(): string => crypto.signLink("/docs/may", key())
fn held(): string => crypto.signLink("/report?readonly=true", key())
fn signs(kind: int): string => crypto.signLink(["/files/7", "//evil.test/a", "/\\\\evil.test/a", "/\\t/evil.test", "/\\n/evil.test", "https://evil.test/a"][kind], key())

routes {
    get("/files/:id", file)->use(linked)->name(fileShow)
    get("/link", link)
    get("/asked", asked)
    get("/brief", brief)
    get("/report", report)->use(linked)
    get("/docs/:name", doc)->use(linked)
    get("/unasked", unasked)
    get("/held", held)
    get("/signs/:kind", signs)
}
"""


def run(kscript, provider, root):
    app = root / "app"
    deps = {}
    for slug in ("routes", "http", "middleware", "policy", "router", "web", "query", "component", "view", "html",
                 "crypto", "service"):
        shutil.copytree(SOURCE / ("kscript-" + slug), app / ("kscript-" + slug))
        deps["kscript/" + slug] = {"path": "kscript-" + slug}
    deps["kscript/routes"]["listen"] = True
    deps["kscript/crypto"]["service"] = True
    deps["kscript/service"]["service"] = True
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    (app / "main.kscript").write_text(APP, encoding="utf-8")
    private = root / "private"
    private.mkdir(mode=0o700)
    service = Path(shutil.copy2(provider, private / ("kscript-services" + Path(provider).suffix)))
    config = private / "kscript-services.json"
    config.write_text('{"crypto": true}', encoding="utf-8")
    config.chmod(0o600)
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")
    for action in ("lock", "check"):
        flags = [] if action == "lock" else ["--locked"]
        done = subprocess.run([kscript, action, "main.kscript", *flags], cwd=app, capture_output=True, timeout=180)
        assert done.returncode == 0, done

    serve = [kscript, "serve", "main.kscript", "--port", "0", "--service", str(service), "--locked"]
    with listening(serve, app) as (server, address):
        def status(path):
            return ask(address, path).status

        def signed(path):
            answer = ask(address, path)
            assert answer.status == 200, answer
            return answer.body.decode()

        link = signed("/link")
        assert link.startswith("/files/7?signature="), link
        assert ask(address, link).body == b"file 7"
        asked = signed("/asked")
        assert asked.startswith("/files/7?title=a%20b&expires=") and status(asked) == 200, asked
        for changed in ("/files/7", link.replace("/7?", "/8?"), link[:-1] + ("0" if link[-1] != "0" else "1"),
                        link + "&page=2", asked.replace("a%20b", "a%20c"), asked.replace("expires=", "expires=9"),
                        "/files/7?signature=", link.replace("signature=", "other=")):
            assert status(changed) == 403, changed
        # The separator before the signature is not signed, so only the one that
        # `signLink` writes counts.
        unasked, held = signed("/unasked"), signed("/held")
        assert status(unasked) == 200 and status(held) == 200, (unasked, held)
        for changed in (unasked.replace("?signature=", "&signature="), held.replace("&signature=", "?signature="),
                        asked.replace("&signature=", "?signature=")):
            assert status(changed) == 403, changed
        # Another site is not a path of this one.
        assert status("/signs/0") == 200
        for kind in range(1, 6):
            assert status(f"/signs/{kind}") == 500, kind
        brief = signed("/brief")
        assert status(brief) == 200, brief
        time.sleep(2.1)
        assert status(brief) == 403, brief
        assert server.poll() is None
    print("Verified signed links", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    given = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        run(str(given.kscript.resolve()), given.provider.resolve(), Path(temporary).resolve())
