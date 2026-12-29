"""Run with python3 -B tests/localized.py /path/to/kscript. Uses loopback only."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from locks import committed
from web import listening, send, verify


ROOT = Path(__file__).resolve().parents[1]
HTML = b"text/html; charset=utf-8"


def page(language, greeting):
    return f'''<!doctype html><html lang="{language}"><head><meta charset="utf-8"><title>KScript</title></head>
<body><main><h1>{greeting}</h1></main></body>
</html>'''.encode()


def exercise(command, cwd):
    with listening(command, cwd) as (server, address):
        def request(target, headers=b""):
            return send(address, target + b" HTTP/1.1\r\nHost: localhost\r\n" + headers + b"\r\n")

        verify(request(b"GET /"), 200, page("en", "Hello, Ada!"), HTML)
        verify(request(b"GET /fr"), 200, page("fr", "Bienvenue, Ada !"), HTML)
        name = b"""X-Name: Jo & "'<script> {greeting}\r\n"""
        escaped = "Bienvenue, Jo &amp; &quot;&#39;&lt;script&gt; {greeting} !"
        verify(request(b"GET /fr?q=1", name), 200, page("fr", escaped), HTML)
        verify(request(b"HEAD /fr"), 200, page("fr", "Bienvenue, Ada !"), HTML, head_only=True)
        verify(request(b"POST /fr"), 405, allow=b"GET, HEAD")
        verify(request(b"GET /fr//missing"), 400)
        verify(request(b"GET /fr/missing"), 404)
        verify(request(b"GET /es"), 404)
        assert server.poll() is None


def check(kscript, root):
    app = shutil.copytree(ROOT / "examples" / "localized", root / "app")
    for name in ("kscript-html", "kscript-http", "kscript-i18n", "kscript-router"):
        shutil.copytree(ROOT / "libraries" / name, app / name)
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")
    committed(kscript, app, "lock", "main.kscript")
    exe = root / ("localized.exe" if os.name == "nt" else "localized")
    for action in (["check", "main.kscript"], ["build", "main.kscript", "--out", exe]):
        proc = subprocess.run([kscript, *action, "--locked"], cwd=app, capture_output=True, timeout=120)
        assert proc.returncode == 0, proc
    vm = [kscript, "run", "main.kscript"]
    # A built site started with no right says how to start it, and does not start.
    for command, cwd, said in (([*vm, "--locked"], app, (b"KS_GRANT",)), ([exe], root, (b"Start it with --serve", b"KS_GRANT"))):
        denied = subprocess.run(command, cwd=cwd, capture_output=True, timeout=10)
        assert denied.returncode and any(words in denied.stdout + denied.stderr for words in said), denied
    exercise([kscript, "serve", "--port", "0", "--locked"], app)
    exercise([exe, "--serve", "--listen", "127.0.0.1:0"], root)
    print("Localized pages, escaping, routing errors and listener grants passed on locked VM and standalone")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
