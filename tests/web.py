"""Run with python3 -B tests/web.py /path/to/kscript. Uses loopback only."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile


SOURCE = Path(__file__).resolve().parents[1] / "libraries"
NAME = """Joë ☀ & "'</h1><script>bad()</script> {name} ```"""
PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Welcome</title>
</head>
<body>
<main>
<article class="hello-card">
  <h1>Hello, Joë ☀ &amp; &quot;&#39;&lt;/h1&gt;&lt;script&gt;bad()&lt;/script&gt; {name} ```!</h1>
</article>
</main>
</body>
</html>""".encode()
GET = b"GET / HTTP/1.1\r\n"
HOST = b"Host: localhost\r\n"
OK = GET + HOST + b"\r\n"
CASES = [
    (OK, 200),
    (GET + b"hOsT: 127.0.0.1:8000\r\nAccept: */*\r\nContent-Length: 0\r\n\r\n", 200),
    (b"GET /missing HTTP/1.1\r\n" + HOST + b"\r\n", 404),
    (b"POST / HTTP/1.1\r\n" + HOST + b"\r\n", 405),
    (b"bad request\r\n\r\n", 400),
    (b"GET / HTTP/2\r\n" + HOST + b"\r\n", 400),
    (b"GET  / HTTP/1.1\r\n" + HOST + b"\r\n", 400),
    (GET + b"\r\n", 400),
    (GET + b"Host: \r\n\r\n", 400),
    (GET + b"Host: localhost:abc\r\n\r\n", 400),
    (GET + HOST + b"HOST: localhost\r\n\r\n", 400),
    (GET + HOST + b"bad header: val\r\n\r\n", 400),
    (GET + HOST + b"X-Invalid: line\nbreak\r\n\r\n", 400),
    (GET + HOST + b"Content-Length: 7\r\n\r\n", 400),
    (GET + HOST + b"Transfer-Encoding: chunked\r\n\r\n", 400),
]


def exchange(command, cwd, cases, error=None):
    """Wait for the actual listener, then verify the bytes up to EOF."""
    with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as server:
        try:
            line = server.stderr.readline().strip()
            match = re.fullmatch(rb"LISTENING 127\.0\.0\.1:(\d+)", line)
            assert match, (line, server.communicate(timeout=8))
            for request, status in cases:
                with socket.create_connection(("127.0.0.1", int(match[1])), timeout=8) as client:
                    client.sendall(request)
                    client.shutdown(socket.SHUT_WR)
                    if error:
                        # A denied request must produce zero bytes. Windows can
                        # reset the socket when a process exits with an error.
                        try:
                            first = client.recv(1)
                        except ConnectionResetError:
                            if os.name != "nt":
                                raise
                        else:
                            assert not first, first
                        continue
                    with client.makefile("rb") as response:
                        data = response.read()
                head, separator, body = data.partition(b"\r\n\r\n")
                lines = head.split(b"\r\n")
                assert separator and lines[0].startswith(f"HTTP/1.1 {status} ".encode()), data
                assert b"Connection: close" in lines, head
                assert b"Content-Type: text/html; charset=utf-8" in lines, head
                assert b"Content-Security-Policy: default-src 'none'" in lines, head
                assert (b"Allow: GET" in lines) == (status == 405), head
                assert body == (PAGE if status == 200 else lines[0][9:]), data
            out, err = server.communicate(timeout=8)
            if error:
                assert server.returncode and error.encode() in out + err, (out, err)
            else:
                assert server.returncode == 0 and not err, (out, err)
        finally:
            if server.poll() is None:
                server.kill()


def check(kscript, root):
    app = shutil.copytree(SOURCE, root / "app", ignore=shutil.ignore_patterns("kscript.libs.lock"))
    data = root / "data"
    data.mkdir()
    (data / "name.txt").write_text(NAME, encoding="utf-8")
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def cli(*args, error=None):
        p = subprocess.run([kscript, *args], cwd=app, capture_output=True, timeout=120)
        assert (p.returncode == 0) == (error is None), (args, p.stdout, p.stderr)
        doc = json.loads(p.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, doc
        else:
            return doc["result"]

    # Exercise the committed lock before regenerating anything.
    cli("check", "web.kscript", "--locked")
    for label in ("io", "html", "http", "web"):
        result = cli("lib", "get", f"--omit={label}")
        packages = ["html", "http", "io"] if label == "web" else [label]
        assert result["omitted"] == ["kscript/" + name for name in packages], result
        cli("check", "web.kscript", "--locked", error="KS_IMPORT")
    cli("lib", "get")
    card = app / "_components/hello-card.kscript"
    original = card.read_bytes()
    card.write_bytes(original + b"\n")
    cli("check", "web.kscript", "--locked", error="KS_LOCK_DRIFT")
    card.write_bytes(original)

    exe = root / ("web.exe" if os.name == "nt" else "web")
    cli("build", "web.kscript", "--out", exe, "--locked")
    cli("run", "web.kscript", "--locked", error="KS_GRANT")
    cli("run", "web.kscript", "--listen", "0.0.0.0:0", "--locked", error="KS_GRANT")
    listener = ["--listen", "127.0.0.1:0"]
    vm = [kscript, "run", "web.kscript"]
    for command, cwd, flags in ((vm, app, ["--locked"]), ([exe], root, [])):
        server = [*command, *listener]
        exchange([*server, *flags], cwd, [(OK, None)], error="KS_GRANT")
        granted = [*server, "--read", data, *flags]
        for case in CASES:
            exchange(granted, cwd, [case])
        exchange(granted, cwd, [(GET, None)], error="KS_STREAM")
        exchange(granted, cwd, [(GET + b"Host: \xff\r\n\r\n", None)], error="KS_UTF8")

    # The entry owns the request count. The imported graph must stay locked.
    entry = app / "web.kscript"
    entry.write_bytes(entry.read_bytes().replace(b"serve(1)", b"serve(3)"))
    exchange([*vm, *listener, "--read", data, "--locked"], app, [CASES[0], CASES[4], CASES[1]])

    def probe(source, *args, error=None):
        (app / "probe.kscript").write_text(source, encoding="utf-8")
        cli("lock", "probe.kscript")
        return cli("run", "probe.kscript", *args, "--locked", error=error)

    render = 'import "kscript/html" as html\necho html.render'
    output = probe(render + "('<p>{a} {b} {a}</p>', {a: '{b}', b: '<b>'})")
    assert output["output"] == "<p>{b} &lt;b&gt; {b}</p>", output
    for invalid in [
        '<span class="{a}">text</span>', '<span title="> {a}">text</span>',
        '<{a}>', '<script>{a}</script>', '<style>{a}</style>', '<!-- {a} -->',
        '{missing}', '{a + b}', '{a', 'a}', '{{a}}',
    ]:
        probe(render + f"('{invalid}', {{a: 'x'}})", error="KS_ASSERT")
    for script, code in [
        ('import "./_components/hello-card.kscript" as card\necho card.render(42)', "KS_TYPE"),
        ('echo hostRead("name.txt")', "KS_CALL"),
    ]:
        (app / "probe.kscript").write_text(script, encoding="utf-8")
        cli("lock", "probe.kscript", error=code)

    io = 'import "kscript/io" as io\n'
    copy = io + 'assert(io.writeText("copy.txt", io.readText("name.txt")))'
    probe(copy, "--read", data, error="KS_GRANT")
    assert not (data / "copy.txt").exists()
    probe(copy, "--read", data, "--write", data)
    assert (data / "copy.txt").read_bytes() == NAME.encode()
    probe(copy, "--read", data, "--write", data, error="KS_EXISTS")
    probe(io + 'echo io.readText("../app/web.kscript")', "--read", data, error="KS_GRANT")
    print(f"Passed {len(CASES)} HTTP cases on both VM and standalone plus grants, locks and components")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
