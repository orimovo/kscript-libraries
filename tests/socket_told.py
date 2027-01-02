"""Run with python3 -B tests/socket_told.py /path/to/kscript. Loopback only.

A case of `kscript test` is told why a socket takes nothing: the site refused it,
or it is closed. The second needs a KScript that answers so."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
SITE = """import "kscript/socket" as socket

let event = socket.receive()
if event.kind == "http" {
    let request = socket.upgrade(event)
    if request != null and request.path == "/open" {
        let id = socket.accept()
    } else {
        let refused = socket.refuse(401)
    }
}
"""
CASES = """import "kscript/test" as test

fn said(socket: test.Socket): string {
    try { test.send(socket, "late") } catch err { return err.message }
    return "sent"
}

fn testRefused() {
    let at = test.server("site.kscript")
    let chat = test.socket("/shut")
    test.equal(chat.status, 401)
    test.equal(said(chat), "The site refused the socket with status 401")
}

fn testClosed() {
    let at = test.server("site.kscript")
    let chat = test.socket("/open")
    test.equal(said(chat), "sent")
    test.close(chat)
    test.equal(said(chat), "The socket is closed. Nothing was sent")
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=lambda value: str(Path(value).resolve()))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        app = root / "app"
        for name in ("kscript-test", "kscript-socket"):
            shutil.copytree(LIBRARIES / name, app / name)
        manifest = {"schemaVersion": 1, "dependencies": {
            "kscript/test": {"path": "kscript-test"},
            "kscript/socket": {"path": "kscript-socket"}}}
        (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        (app / "site.kscript").write_text(SITE, encoding="utf-8", newline="\n")
        (app / "told.test.kscript").write_text(CASES, encoding="utf-8", newline="\n")
        env = dict(os.environ, KSCRIPT_HOME=str(root / "config"))

        def run(*words):
            done = subprocess.run([args.kscript, *words], cwd=app, env=env, capture_output=True, timeout=120)
            assert done.returncode == 0, (words, done.stdout.decode(), done.stderr.decode())
            return done.stdout

        run("lock", "site.kscript", "--env", "dev")
        result = json.loads(run("test", "told.test.kscript", "--listen", "127.0.0.1:0", "--json"))["result"]
        assert result["passed"] == 2 and result["failed"] == 0, result
    print("a case is told why a socket takes nothing")


if __name__ == "__main__":
    main()
