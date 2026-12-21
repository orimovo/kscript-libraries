"""Run with python3 -B tests/socket_server.py /path/to/kscript. Loopback only.

Drives the `kscript/socket` adapter through a real `kscript serve` and a
standalone build with a raw WebSocket client: routing, repeated list headers,
timers, idle and strict argument checks. TLS and binary frames are not covered.
"""

import argparse
import base64
import json
from pathlib import Path
import shutil
import socket
import struct
import time
import subprocess
import tempfile

from web import listening


SOURCE = Path(__file__).resolve().parents[1] / "libraries/kscript-socket"
KEY = base64.b64encode(b"0123456789abcdef").decode()
MAIN = """import "kscript/socket" as socket

let event = socket.receive()
if event.kind == "http" {
    let request = socket.upgrade(event)
    if request == null {
        socket.refuse(404)
    } else {
        let params = socket.route(request, "/s/:mode")
        if params == null {
            socket.refuse(404)
        } else {
            let mode = params->get("mode", "")
            var idle = 0
            if mode == "idle" { idle = 300 }
            if mode == "badidle" { idle = 50 }
            if mode == "hugeidle" { idle = 3600001 }
            var name = ""
            var labels = []
            if mode == "named" { name = "user" }
            if mode == "name" { name = request.headers->get("x-name", "") }
            if mode == "label" { labels = [request.headers->get("x-name", "")] }
            let id = socket.accept(maxMessage: 1000, idle: idle, name: name, labels: labels)
            if id != null and mode == "openfail" {
                let list = [1]
                let broken = list[5]
            }
            if id != null and mode == "timers" {
                socket.timer(id, "once", 200)
                socket.repeat(id, "beat", 300)
                socket.timer(id, "gone", 250)
                socket.cancelTimer(id, "gone")
            }
            if id != null and mode == "headers" {
                let cookie = request.headers->get("cookie", "")
                let connection = request.headers->get("connection", "")
                let forwarded = request.headers->get("x-forwarded-for", "")
                socket.send(id, "{cookie}|{connection}|{forwarded}")
            }
        }
    }
} else if event.kind == "message" {
    let id = event.socket
    if event.data == "stop" {
        socket.cancelTimer(id, "beat")
        socket.send(id, "stopped")
    } else if event.data == "strict" {
        let results = [
            socket.timer(id, "bad key", 200),
            socket.timer(id, "", 200),
            socket.timer(id, "k", 99),
            socket.timer(id, "k", 86400001),
            socket.repeat(id, "k", 0),
            socket.repeat(id, "k", 200, 99),
            socket.idle(id, 50),
            socket.idle(id, 86400001),
            socket.cancelTimer(id, "bad key"),
            socket.cancelTimer(id, "never")
        ]
        socket.send(id, "{results}")
    } else if event.data == "short" {
        socket.send(id, "{socket.idle(id, 300)}")
    } else if event.data == "echo" {
        socket.send(id, "echo")
    } else if event.data == "five" {
        socket.timer(id, "a", 5000)
        socket.timer(id, "b", 5000)
        socket.timer(id, "c", 5000)
        socket.timer(id, "d", 5000)
        socket.send(id, "four")
        socket.timer(id, "e", 5000)
        socket.send(id, "five")
    } else if event.data == "many" {
        let first = socket.timer(id, "a", 5000) and socket.timer(id, "b", 5000)
        let more = socket.timer(id, "c", 5000) and socket.timer(id, "d", 5000)
        socket.send(id, "{first and more}")
    }
} else if event.kind == "timer" {
    socket.send(event.socket, "timer:{event.key}")
}
"""


def handshake(address, path, extra="", upgrade="websocket", connection="Upgrade"):
    stream = socket.create_connection(address, timeout=8)
    stream.sendall((f"GET {path} HTTP/1.1\r\nHost: a.test\r\nUpgrade: {upgrade}\r\nConnection: {connection}\r\n"
                    f"Sec-WebSocket-Key: {KEY}\r\nSec-WebSocket-Version: 13\r\n{extra}\r\n").encode("utf-8"))
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        chunk = stream.recv(1)
        assert chunk, head
        head += chunk
    return stream, int(head.split()[1])


def write(stream, text):
    payload = text.encode()
    assert len(payload) < 126
    mask = b"\x01\x02\x03\x04"
    stream.sendall(bytes([0x81, 0x80 | len(payload)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))


def frame(stream):
    start = stream.recv(2)
    assert len(start) == 2, "connection closed"
    size = start[1] & 0x7F
    if size == 126:
        size = struct.unpack(">H", stream.recv(2))[0]
    payload = b""
    while len(payload) < size:
        payload += stream.recv(size - len(payload))
    return start[0] & 0x0F, payload


def text(stream):
    opcode, payload = frame(stream)
    assert opcode == 1, (opcode, payload)
    return payload.decode()


def closed(stream):
    opcode, payload = frame(stream)
    assert opcode == 8, (opcode, payload)
    return struct.unpack(">H", payload[:2])[0]


def check(address):
    # The host is the authority on the upgrade: smuggling shapes stay refused.
    for connection, upgrade, expected in [("keep-alive, Upgrade", "websocket", 101), ("Up, grade", "websocket", 400),
                                          ("xupgrade", "websocket", 400), ("Upgrade", "websocket, h2c", 400)]:
        stream, status = handshake(address, "/s/open", connection=connection, upgrade=upgrade)
        assert status == expected, (connection, upgrade, status)
        stream.close()
    # A name taken by an open socket is a 409.
    first, status = handshake(address, "/s/named")
    assert status == 101
    assert handshake(address, "/s/named")[1] == 409
    first.close()
    # A bad name or label is refused with 400, not an empty reply.
    for bad in ["x" * 300, "a%00b", "caf\u00e9", "a b"]:
        assert handshake(address, "/s/name", f"X-Name: {bad}\r\n")[1] == 400, bad
        assert handshake(address, "/s/label", f"X-Name: {bad}\r\n")[1] == 400, bad
    assert handshake(address, "/s/name", "X-Name: room-1\r\n")[1] == 101
    # An idle above what any operator may set is a 500.
    assert handshake(address, "/s/hugeidle")[1] == 500
    # A failed open closes with 1011 and delivers nothing.
    stream, status = handshake(address, "/s/openfail")
    assert status == 101
    assert closed(stream) == 1011
    stream.close()
    # Header count is bounded before any header is parsed: a thousand names are
    # refused fast, and a few are served. Before the bound, thousands took seconds.
    few = "".join(f"X-H{i}: v\r\n" for i in range(40))
    stream, status = handshake(address, "/s/open", few)
    assert status == 101
    stream.close()
    for count in (80, 5000):
        many = "".join(f"X-{i}: v\r\n" for i in range(count))
        started = time.monotonic()
        assert handshake(address, "/s/open", many)[1] == 404, count
        assert time.monotonic() - started < 3, count
    # Unicode spaces are data: only space and tab are trimmed, as the host does.
    stream, status = handshake(address, "/s/headers", "Cookie: \u00a0a=1\u2003\r\n")
    assert status == 101
    assert text(stream).startswith("\u00a0a=1\u2003|")
    stream.close()
    assert handshake(address, "/s/open", "Origin: \u00a0https://a.test\r\n")[1] == 403
    # A fifth timer key is the host's to refuse and ends that event.
    stream, status = handshake(address, "/s/open")
    assert status == 101
    write(stream, "five")
    assert text(stream) == "four"
    stream.settimeout(1.5)
    try:
        extra = text(stream)
    except (TimeoutError, socket.timeout, AssertionError):
        extra = None
    assert extra != "five", extra
    stream.close()
    # Routing and refusals.
    assert handshake(address, "/other")[1] == 404
    # A repeated list header is joined in order, as a proxy adds it.
    stream, status = handshake(address, "/s/headers", "Connection: keep-alive\r\nCookie: a=1\r\nCookie: b=2\r\n"
                               "X-Forwarded-For: 1.1.1.1\r\nX-Forwarded-For: 2.2.2.2\r\n")
    assert status == 101
    assert text(stream) == "a=1; b=2|Upgrade, keep-alive|1.1.1.1, 2.2.2.2"
    stream.close()
    # Any other repeat is refused, never resolved by picking one.
    assert handshake(address, "/s/headers", "Authorization: a\r\nAuthorization: b\r\n")[1] == 404
    assert handshake(address, "/s/headers", "Origin: https://a.test\r\n")[1] == 403
    # An idle option outside the host's range is refused, not passed on.
    assert handshake(address, "/s/badidle")[1] == 500
    # Strict arguments set nothing and reach no host call.
    stream, status = handshake(address, "/s/open")
    assert status == 101
    write(stream, "strict")
    assert text(stream) == "[false, false, false, false, false, false, false, false, false, false]"
    write(stream, "many")
    assert text(stream) == "true"
    stream.close()
    # Timers: one-shot, repeating, cancelled and stopped.
    stream, status = handshake(address, "/s/timers")
    assert status == 101
    seen = []
    while seen.count("timer:beat") < 2:
        seen.append(text(stream))
    write(stream, "stop")
    while True:
        message = text(stream)
        if message == "stopped":
            break
        seen.append(message)
    assert seen.count("timer:once") == 1 and "timer:gone" not in seen, seen
    assert set(seen) <= {"timer:once", "timer:beat"}, seen
    stream.close()
    # An app may shorten the idle limit for one socket.
    stream, status = handshake(address, "/s/idle")
    assert status == 101
    assert closed(stream) == 1008
    stream.close()
    stream, status = handshake(address, "/s/open")
    write(stream, "short")
    assert text(stream) == "true"
    assert closed(stream) == 1008
    stream.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript")
    args = parser.parse_args()
    kscript = str(Path(args.kscript).resolve())
    with tempfile.TemporaryDirectory() as temp:
        app = Path(temp).resolve() / "app"
        app.mkdir()
        shutil.copytree(SOURCE, app / "kscript-socket")
        (app / "main.kscript").write_text(MAIN)
        (app / "kscript.json").write_text(json.dumps({
            "schemaVersion": 1,
            "dependencies": {"kscript/socket": {"path": "kscript-socket", "listen": True}},
        }))

        def run(*command):
            done = subprocess.run(command, cwd=app, capture_output=True, text=True)
            assert done.returncode == 0, (command, done.stdout, done.stderr)

        run(kscript, "lock", "main.kscript")
        with listening([kscript, "serve", "main.kscript", "--port", "0", "--locked"], app) as (_, address):
            check(address)
        native = app / "socket-app"
        run(kscript, "build", "main.kscript", "--out", str(native), "--locked")
        with listening([str(native), "--serve", "--listen", "127.0.0.1:0"], app) as (_, address):
            check(address)
    print("socket: VM and standalone passed")


if __name__ == "__main__":
    main()
