"""Run with python3 -B tests/http_requests.py /path/to/kscript. Loopback only.

Checks what a handler reads of a request and keeps with a browser: the way back,
the name of the route, the address, the query, cookies, tags of answers that a
browser may keep, form sizes and a client that holds its body back.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile

from http_answers import ask
from web import SOURCE, listening


FIXTURE = Path(__file__).resolve().parent / "fixtures/routes/requests.test.kscript"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def back(address):
    for referer, wanted in (
        ("http://localhost/listed?page=2", "/listed?page=2"), ("https://localhost/listed", "/listed"),
        ("https://evil.example/listed", "/"), ("http://localhost.evil.example/listed", "/"),
        ("http://localhost//evil.example", "/"), ("http://localhost/a/../b", "/"), ("", "/"),
    ):
        answer = ask(address, "/like", "POST", {"Referer": referer} if referer else {})
        assert (answer.status, answer.get("location")) == (303, wanted), (referer, answer)


def read(address):
    for path, body in (
        ("/named/7", b"namedPage /named/:id"), ("/unnamed", b"- /unnamed"), ("/group/named", b"groupPage /group/named"),
        ("/address?a=1&b=%20", b"/address?a=1&b=%20 http://localhost/address?a=1&b=%20"),
        ("/address", b"/address http://localhost/address"),
        ("/listed?draft&page=2", b"2 []"), ("/listed?page=3&", b"3 [no]"), ("/listed?&&draft=x", b"1 [x]"),
    ):
        answer = ask(address, path)
        assert (answer.status, answer.body) == (200, body), (path, answer)


def cookies(address):
    answer = ask(address, "/keep")
    lines = [value for name, value in answer.fields if name == "set-cookie"]
    assert lines == [
        "visit=a%20b%3B%C3%A9%2520; Path=/; Secure; SameSite=Strict; HttpOnly",
        "plain=a-b.c; Path=/; Max-Age=60; Secure; SameSite=Strict; HttpOnly",
        "embed=1; Path=/widget; Secure; SameSite=None; HttpOnly",
    ], lines
    for sent, seen in (("visit=a%20b%3B%C3%A9%2520", "a b;é%20"), ("visit=100%", "100%"), ("visit=%zz", "%zz"),
                       ("visit=%C3", "%C3"), ("visit=a; visit=b", "-"), ("other=1", "-"),
                       # A line break, NUL or escape never comes out of a cookie.
                       ("visit=a%0D%0AX-Y%3A%201", "a%0D%0AX-Y%3A%201"), ("visit=a%00b", "a%00b"), ("visit=%1B%5B2J", "%1B%5B2J")):
        answer = ask(address, "/kept", headers={"Cookie": sent})
        assert answer.body.decode() == seen, (sent, answer)


def tags(address):
    first = ask(address, "/fresh")
    tag = first.get("etag")
    assert (first.status, first.body) == (200, b"the same") and tag and len(tag) == 34, first
    for sent in (tag, "W/" + tag, '"other", ' + tag):
        again = ask(address, "/fresh", headers={"If-None-Match": sent})
        assert (again.status, again.body, again.get("etag")) == (304, b"", tag), again
        assert again.get("cache-control") == "private, no-cache", again
    for method, path, headers in (("GET", "/fresh", {"If-None-Match": '"other"'}), ("POST", "/fresh", {"If-None-Match": tag})):
        answer = ask(address, path, method, headers)
        assert (answer.status, answer.body) == (200, b"the same"), answer
    head = ask(address, "/fresh", "HEAD")
    assert (head.status, head.get("etag"), head.body) == (200, tag, b""), head
    # An answer that no browser keeps has no tag, and is sent whole.
    for path in ("/", "/changing"):
        answer = ask(address, path, headers={"If-None-Match": "*"})
        assert (answer.status, answer.get("etag"), answer.get("server")) == (200, None, "books"), answer


def forms(address, most):
    def status(length, kind):
        if kind == "plain":
            return ask(address, "/notes", "POST", FORM, b"text=" + b"a" * (length - 5)).status
        body = (b'--x\r\nContent-Disposition: form-data; name="text"\r\n\r\n' + b"a" * (length - 4) + b"\r\n--x--\r\n")
        return ask(address, "/notes", "POST", {"Content-Type": "multipart/form-data; boundary=x"}, body).status

    for kind in ("plain", "parts"):
        assert status(most, kind) == 200, (kind, most)
        assert status(most + 1, kind) == 413, (kind, most)


def held_back(address):
    def exchange(expect, body=b"text=held"):
        with socket.create_connection(address, timeout=10) as client:
            client.sendall(b"POST /notes HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nContent-Type: application/x-www-form-urlencoded\r\n"
                           b"Content-Length: %d\r\nExpect: %s\r\n\r\n" % (len(body), expect))
            got = b""
            if expect.lower() == b"100-continue":
                word = b"HTTP/1.1 100 Continue\r\n\r\n"
                while len(got) < len(word):
                    got += client.recv(len(word) - len(got))
                assert got == word, got
                got = b""
                client.sendall(body)
            while chunk := client.recv(65536):
                got += chunk
            return got

    for expect in (b"100-continue", b"100-Continue"):
        answer = exchange(expect)
        assert answer.startswith(b"HTTP/1.1 200") and answer.endswith(b"\r\n\r\n4"), answer
    assert exchange(b"nothing").startswith(b"HTTP/1.1 417")


def chunks(address):
    def exchange(more, body):
        with socket.create_connection(address, timeout=10) as client:
            client.sendall(b"POST /notes HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nContent-Type: application/x-www-form-urlencoded\r\n"
                           b"Transfer-Encoding: chunked\r\n" + more + b"\r\n" + body)
            got = b""
            while chunk := client.recv(65536):
                got += chunk
            return got

    answer = exchange(b"", b"5\r\ntext=\r\n4\r\nheld\r\n0\r\n\r\n")
    assert answer.startswith(b"HTTP/1.1 200") and answer.endswith(b"\r\n\r\n4"), answer
    for more, body, status in ((b"Content-Length: 5\r\n", b"", b"400"), (b"", b"5;x=1\r\ntext=\r\n0\r\n\r\n", b"400"),
                               (b"", b"fffffff\r\n", b"413")):
        answer = exchange(more, body)
        assert answer.startswith(b"HTTP/1.1 " + status), (more, body, answer)


def run(kscript, root):
    app = root / "app"
    deps = {}
    for slug in ("routes", "http", "middleware", "policy", "router", "web", "query", "component", "view", "html"):
        shutil.copytree(SOURCE / ("kscript-" + slug), app / ("kscript-" + slug))
        deps["kscript/" + slug] = {"path": "kscript-" + slug}
    deps["kscript/routes"]["listen"] = True
    entry = app / "main.test.kscript"
    shutil.copyfile(FIXTURE, entry)
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def cli(action, *args, error=None):
        flags = [] if action == "lock" else ["--locked"]
        result = subprocess.run([kscript, action, entry.name, *args, *flags], cwd=app, capture_output=True, timeout=180)
        assert (result.returncode == 0) == (error is None), result
        document = json.loads(result.stdout)
        if error:
            assert document["diagnostics"][0]["code"] == error, document

    def manifest(**more):
        policy = {"cacheControl": ["private, no-cache"], "headers": {"Server": "books"}, **more}
        (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps, "http": policy}), encoding="utf-8")

    manifest()
    cli("lock")
    cli("check")
    exe = root / ("site.exe" if os.name == "nt" else "site")
    cli("build", "--out", exe)
    for name, command, cwd in (("the VM", [kscript, "serve", entry.name, "--port", "0", "--locked"], app),
                               ("a standalone program", [exe, "--serve", "--listen", "127.0.0.1:0"], root)):
        with listening(command, cwd) as (server, address):
            back(address)
            read(address)
            cookies(address)
            tags(address)
            forms(address, 8192)
            held_back(address)
            chunks(address)
            assert server.poll() is None
        print(f"Verified requests on {name}", flush=True)

    manifest(formLimit="32KB")
    cli("lock")
    with listening([kscript, "serve", entry.name, "--port", "0", "--locked"], app) as (_, address):
        forms(address, 32768)
    for wrong in ({"formLimit": "1B"}, {"formLimit": "8MB"}, {"formLimit": 1}):
        manifest(**wrong)
        cli("lock", error="KS_MANIFEST")
    print("Verified the form limit of kscript.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as temporary:
        run(str(parser.parse_args().kscript.resolve()), Path(temporary).resolve())
