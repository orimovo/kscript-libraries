"""Run every relay case on the locked VM and a standalone build. Loopback only.

python3 -B examples/relay/check.py /path/to/kscript /path/to/kscript-services

The identity provider is a loopback fake, and every key, token and account is
made for the run. Only the temporary app's pairing and idle deadlines are
scaled by default. --real-time and --virtual-time keep the original limits.
"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

EXAMPLE = Path(__file__).resolve().parent
ROOT = EXAMPLE.parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from browser_auth import configure  # noqa: E402
from oidc import CLIENT, SECRET, Provider, Signer  # noqa: E402
from web import listening  # noqa: E402


HOST = "relay.example.test"
ORIGIN = "https://" + HOST
MAX_FRAME = 49152
# The eight-byte-aligned identity point, a small-order Ed25519 key, and the
# signature (R = identity, S = 0) that would verify any message under it.
SMALL_ORDER = base64.b64encode(b"\x01" + bytes(31)).decode()
FORGED = base64.b64encode(b"\x01" + bytes(63)).decode()
SIGNER = """import "kscript/crypto" as crypto
import "kscript/http" as http

let request = http.receive()
if request.path == "/keys" {
    let pair = crypto.ed25519KeyPair()
    http.respond(request, 200, "{pair.publicKey}\\n{pair.privateKey}")
} else {
    let key: string = request.body->before("\\n")
    http.respond(request, 200, crypto.signEd25519(key, request.body->after("\\n")))
}
"""


def call(address, method, path, body=None, headers=None):
    client = http.client.HTTPConnection(*address, timeout=20)
    client.request(method, path, body, headers or {})
    reply = client.getresponse()
    text = reply.read().decode()
    client.close()
    return reply.status, text, reply.headers


class Socket:
    """A raw client, so that limits and close codes are seen as the host sends them."""

    def __init__(self, address, path, headers):
        self.stream = socket.create_connection(address, timeout=20)
        sent = {"Host": HOST, "Upgrade": "websocket", "Connection": "Upgrade",
                "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(),
                "Sec-WebSocket-Version": "13", **headers}
        head = f"GET {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in sent.items())
        self.stream.sendall((head + "\r\n").encode())
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            chunk = self.stream.recv(1)
            assert chunk, (path, head)
            head += chunk
        self.status = int(head.split()[1])

    def exact(self, size):
        data = b""
        while len(data) < size:
            chunk = self.stream.recv(size - len(data))
            assert chunk, "connection dropped without a close frame"
            data += chunk
        return data

    def frame(self, timeout=20):
        self.stream.settimeout(timeout)
        first, second = self.exact(2)
        size = second & 0x7F
        if size == 126:
            size = struct.unpack(">H", self.exact(2))[0]
        elif size == 127:
            size = struct.unpack(">Q", self.exact(8))[0]
        return first & 0x0F, self.exact(size)

    def text(self):
        opcode, payload = self.frame()
        assert opcode == 1, (opcode, payload[:80])
        return payload.decode()

    def json(self):
        return json.loads(self.text())

    def closed(self, timeout=20):
        opcode, payload = self.frame(timeout)
        assert opcode == 8, (opcode, payload[:80])
        self.stream.close()
        return struct.unpack(">H", payload[:2])[0]

    def write(self, text, opcode=1):
        payload = text.encode()
        size = len(payload)
        if size < 126:
            head = bytes([0x80 | opcode, 0x80 | size])
        elif size < 65536:
            head = bytes([0x80 | opcode, 0xFE]) + struct.pack(">H", size)
        else:
            head = bytes([0x80 | opcode, 0xFF]) + struct.pack(">Q", size)
        mask = os.urandom(4)
        repeated = (mask * (size // 4 + 1))[:size]
        masked = (int.from_bytes(payload, "big") ^ int.from_bytes(repeated, "big")).to_bytes(size, "big")
        self.stream.sendall(head + mask + masked)

    def close(self):
        self.write("", opcode=8)
        self.stream.close()


def refresh(page):
    match = re.search(r'content="0;url=([^"]+)"', page)
    assert match, page
    return match[1].replace("&amp;", "&")


class Run:
    def __init__(self, address, signer, idp):
        self.address, self.signer, self.idp = address, signer, idp
        self.codes = 0

    # The browser side.
    def request(self, method, path, cookie="", body=None, expected=200, **headers):
        sent = {"Host": HOST, **({"Cookie": cookie} if cookie else {}), **headers}
        if body is not None:
            sent["Content-Type"] = "application/x-www-form-urlencoded"
        status, text, got = call(self.address, method, path, body, sent)
        assert status == expected, (method, path, expected, status, text)
        assert SECRET not in text
        return text, {c.split("=", 1)[0]: c.split(";")[0] for c in got.get_all("Set-Cookie", [])}

    def authorize(self, started, cookie, claims):
        """Walk a sign-in through the fake provider. Returns the callback's page and cookies."""
        page, cookies = started
        query = {k: v[0] for k, v in parse_qs(urlsplit(refresh(page)).query).items()}
        self.codes += 1
        code = f"{self.address[1]}-{self.codes}"
        self.idp.codes[code] = {"challenge": query["code_challenge"], "nonce": query["nonce"], "claims": claims}
        login = cookies["__Host-oidc-login"]
        callback = "/auth/callback?" + urlencode({"code": code, "state": query["state"]})
        return self.request("GET", callback, "; ".join(filter(None, [cookie, login])))

    def sign_in(self, subject):
        return self.authorize(self.request("GET", "/auth/login"), "", {"sub": subject})[1]["__Host-oidc-session"]

    def step_up(self, cookie, claims):
        """Returns the session the step-up ended with, or the one it began with."""
        assert refresh(self.form("/auth/step-up", cookie, {})[0]) == "/auth/step-up"
        started = self.request("GET", "/auth/step-up", cookie)
        self.request("GET", "/auth/step-up", cookie, expected=403)
        return self.authorize(started, cookie, claims)[1].get("__Host-oidc-session", cookie)

    def form(self, path, cookie, fields, expected=200):
        csrf = re.search('value="([a-f0-9]{64})"', self.request("GET", "/", cookie)[0])[1]
        return self.request("POST", path, cookie, urlencode({"csrf": csrf, **fields}), expected,
                            Origin=ORIGIN, **{"Sec-Fetch-Site": "same-origin"})

    # The agent side.
    def key_pair(self):
        status, text, _ = call(self.signer, "GET", "/keys", headers={"Host": "localhost"})
        assert status == 200, text
        return text.split("\n")

    def sign(self, private, message):
        status, text, _ = call(self.signer, "POST", "/sign", f"{private}\n{message}", {"Host": "localhost"})
        assert status == 200, text
        return text

    def signed(self, agent, target, method="GET", body="", skew=0):
        now = str(int(time.time()) + skew)
        digest = __import__("hashlib").sha256(body.encode()).hexdigest()
        nonce = secrets.token_urlsafe(16)
        message = f"rw-relay-v1\n{method} {target}\n{now}\n{nonce}\n{digest}"
        return {"Authorization": "Bearer " + agent["token"], "X-RW-Time": now, "X-RW-Nonce": nonce,
                "X-RW-Signature": self.sign(agent["private"], message)}

    def open(self, agent, target, expected=101, headers=None):
        opened = Socket(self.address, target, self.signed(agent, target) if headers is None else headers)
        assert opened.status == expected, (target, expected, opened.status)
        if expected != 101:
            opened.stream.close()
        return opened

    def control(self, machine):
        control = self.open(machine, "/agent/v1/relay/control")
        # Frames queued before the handler has run are not a readiness signal.
        time.sleep(0.2)
        return control

    def new_stream(self, warden, machine, control):
        side = self.open(warden, f"/agent/v1/relay/stream/new?machine={machine['id']}")
        stream = side.json()["stream"]
        assert re.fullmatch("s_[A-Za-z0-9_-]{43}", stream), stream
        # The control socket is told the stream id and nothing else.
        assert control.json() == {"open": stream}
        return side, f"/agent/v1/relay/stream/{stream}"

    def paired(self, warden, machine, control):
        side, target = self.new_stream(warden, machine, control)
        other = self.open(machine, target)
        assert side.json() == {"paired": True}
        return side, other, target

    def forwards(self, side, other):
        side.write("to machine")
        assert other.text() == "to machine"
        other.write("to warden")
        assert side.text() == "to warden"

    def join(self, code, public, expected):
        status, text, _ = call(self.address, "POST", "/agent/v1/machines/join",
                               urlencode({"code": code, "publicKey": public}),
                               {"Host": HOST, "Content-Type": "application/x-www-form-urlencoded"})
        assert status == expected, (expected, status, text)
        return json.loads(text) if status == 200 else None


def eventually(action):
    """A close is handled by its own event, so a freed slot takes a moment."""
    for _ in range(40):
        try:
            return action()
        except AssertionError:
            time.sleep(0.1)
    return action()


def deadlines(source, real_time):
    """Change only the two socket deadlines in the disposable copy before locking it."""
    text = source.read_text(encoding="utf-8")
    pair, idle = (30, 300) if real_time else (5, 30)
    for name, original, seconds in (("unpaired", 30000, pair), ("idleLimit", 300000, idle)):
        declaration = f"export const {name} = {original}\n"
        assert text.count(declaration) == 1, f"Check the relay {name} contract"
        text = text.replace(declaration, f"export const {name} = {seconds * 1000}\n")
    assert text.count('socket.timer(handle, "pair", unpaired)') == 1
    assert text.count("idle: idleLimit)") == 2
    if not real_time:
        source.write_text(text, encoding="utf-8")
    return pair, idle


def idle_close(started, seconds, side, other):
    # Watch both sides during the rest of the suite so an early close can't
    # hide in a socket buffer while the client is busy with other cases.
    remaining = seconds + 20 - (time.monotonic() - started)
    ready, _, _ = select.select([side.stream, other.stream], [], [], max(remaining, 0))
    elapsed = time.monotonic() - started
    assert ready and seconds * 295 / 300 <= elapsed <= seconds + 20, (seconds, elapsed)
    codes = [side.closed(), other.closed()]
    assert 1008 in codes and set(codes) <= {1000, 1008}, codes


def advance(clock, step, *clients):
    # The real sockets must still be open before the simulated deadline.
    ready, _, _ = select.select([client.stream for client in clients], [], [], 0)
    assert not ready, "socket closed before the clock step"
    clock.stdin.write(struct.pack(">I", step))
    clock.stdin.flush()
    # Wait for the reactor's scan, not just delivery to the stdin pipe.
    deadline = time.monotonic() + 8
    expected = f"SOCKET_CLOCK {step}\n".encode()
    received = b""
    while received != expected:
        remaining = deadline - time.monotonic()
        assert remaining > 0 and select.select([clock.stderr], [], [], remaining)[0], "clock scan timed out"
        chunk = os.read(clock.stderr.fileno(), len(expected) + 1)
        received += chunk
        assert chunk and expected.startswith(received), f"invalid clock reply {received!r}"


def virtual_idle(clock, run, idle, active):
    # Both pairs opened at clock zero. Refresh only one pair, one millisecond
    # before the idle limit. Receiving the forwarded frames synchronises both
    # directions with the reactor before the next scan.
    advance(clock, 299_999, *idle, *active)
    run.forwards(*active)
    for pair, live, deadline in ((idle, active, 300_000), (active, (), 599_999)):
        advance(clock, deadline, *pair, *live)
        streams = [peer.stream for peer in (*pair, *live)]
        assert not select.select(streams, [], [], 0.1)[0], "idle closed early"
        advance(clock, deadline + 1, *pair, *live)
        codes = [peer.closed(timeout=8) for peer in pair]
        assert 1008 in codes and set(codes) <= {1000, 1008}, codes


def cases(run, pool, pair_seconds, idle_seconds, clock=None):
    owner, other_owner = run.sign_in("player-1"), run.sign_in("player-9")

    def warden(cookie):
        public, private = run.key_pair()
        return {**json.loads(run.form("/wardens", cookie, {"publicKey": public})[0]), "private": private}

    # Small-order, foreign and malformed keys are never stored.
    for key in (SMALL_ORDER, "ssh-rsa " + "A" * 64, "A" * 43 + "!", "short"):
        run.form("/wardens", owner, {"publicKey": key}, expected=400)
    run.request("POST", "/wardens", owner, urlencode({"csrf": "0" * 64, "publicKey": run.key_pair()[0]}), 403,
                Origin=ORIGIN, **{"Sec-Fetch-Site": "same-origin"})
    first, second = warden(owner), warden(other_owner)

    # Add machine needs a recent sign-in by the same account, once.
    run.form("/machines", owner, {"warden": first["id"]}, expected=403)
    now = int(time.time())
    for claims in ({"auth_time": now - 3600}, {}, {"auth_time": str(now)}, {"auth_time": now - 30}):
        session = run.step_up(owner, {"sub": "player-1", **claims})
        run.form("/machines", session, {"warden": first["id"]}, expected=403)
    someone = run.step_up(owner, {"sub": "player-3", "auth_time": int(time.time()) + 5})
    assert someone != owner
    for cookie, expected in ((someone, 404), (owner, 403)):
        run.form("/machines", cookie, {"warden": first["id"]}, expected=expected)

    def join_code(cookie, subject, of):
        session = run.step_up(cookie, {"sub": subject, "auth_time": int(time.time()) + 5})
        # The confirmation belongs to the session that stepped up. Another live
        # session of the account, or the one it replaced, cannot spend it.
        for stolen in (run.sign_in(subject), cookie):
            run.form("/machines", stolen, {"warden": of["id"]}, expected=403)
        code = json.loads(run.form("/machines", session, {"warden": of["id"]})[0])["code"]
        run.form("/machines", session, {"warden": of["id"]}, expected=403)
        return session, code

    # Starting a step-up is a same-origin POST with the CSRF token.
    run.request("GET", "/auth/step-up", owner, expected=403)
    run.request("POST", "/auth/step-up", owner, urlencode({"csrf": "0" * 64}), 403,
                Origin=ORIGIN, **{"Sec-Fetch-Site": "same-origin"})

    run.form("/machines", owner, {"warden": second["id"]}, expected=404)
    owner, code = join_code(owner, "player-1", first)
    other_owner, other_code = join_code(other_owner, "player-9", second)

    def machine(code, expected=200):
        public, private = run.key_pair()
        joined = run.join(code, public, expected)
        return {**joined, "private": private} if joined else None

    # Ten joins are allowed in the window, whatever their answer. The 11th is not.
    one, two = machine(code), machine(other_code)          # 1, 2
    machine(code, expected=403)                             # 3: the code was spent
    run.join("unused", SMALL_ORDER, 400)                    # 4
    run.join("unused", "ssh-rsa " + "A" * 64, 400)          # 5
    for _ in range(5):                                      # 6 to 10
        machine("unused", expected=403)
    machine("unused", expected=429)                         # 11

    # No valid bearer and signature, no upgrade.
    control_path = "/agent/v1/relay/control"
    good = run.signed(one, control_path)
    refused = [
        {},
        {"Authorization": good["Authorization"]},
        {k: v for k, v in good.items() if k != "Authorization"},
        {**good, "Authorization": "Bearer " + "A" * 43},
        {**good, "X-RW-Signature": "A" * 86 + "=="},
        {**good, "X-RW-Signature": "not base64"},
        {**good, "X-RW-Signature": "A" * 4000},
        run.signed({**one, "private": two["private"]}, control_path),
        run.signed(one, control_path + "/other"),
        run.signed(one, control_path, skew=-3600),
        run.signed(one, control_path, skew=3600),
        {**good, "X-RW-Signature": FORGED},
        {k: v for k, v in good.items() if k != "X-RW-Nonce"},
        {**good, "X-RW-Nonce": "B" * 22},
    ]
    for headers in refused:
        run.open(one, control_path, expected=401, headers=headers)
    # A failed handshake or a browser is refused by the host, whatever it signs.
    for extra, expected in (({"Sec-WebSocket-Version": "12"}, 400), ({"Origin": ORIGIN}, 403)):
        run.open(one, control_path, expected=expected, headers={**run.signed(one, control_path), **extra})
    run.open(first, control_path, expected=403)
    run.open(one, "/agent/v1/relay/stream/new?machine=" + one["id"], expected=404)
    run.open(one, "/agent/v1/relay/other", expected=404)

    # Key check: 204 at once while there is nothing to report, then 2 s later.
    check_path = "/agent/v1/machines/check"

    def poll(agent, expected, **options):
        headers = {"Host": HOST, **run.signed(agent, check_path, **options)}
        started = time.monotonic()
        status, text, _ = call(run.address, "GET", check_path, headers=headers)
        assert status == expected and time.monotonic() - started < 2, (status, text)
        # An accepted request is refused when it is sent again.
        if expected != 401:
            assert call(run.address, "GET", check_path, headers=headers)[0] == 401
        return text

    poll(one, 204)
    time.sleep(2)
    poll(one, 204)
    poll(one, 401, skew=-3600)
    poll(first, 401)
    report = f"/agent/v1/wardens/check?machine={one['id']}"
    for agent, body, sent, expected in ((second, "nonce", "nonce", 404), (first, "nonce", "changed", 401),
                                        (one, "nonce", "nonce", 401), (first, "nonce", "nonce", 204)):
        status, text, _ = call(run.address, "POST", report, sent,
                               {"Host": HOST, **run.signed(agent, report, "POST", body)})
        assert status == expected, (expected, status, text)
    poll(two, 204)
    assert poll(one, 200) == "nonce"
    poll(one, 204)

    # An idle paired stream of the other owner, checked at the end of the run.
    idle_control = run.control(two)
    idle_started = time.monotonic()
    idle_side, idle_other, _ = run.paired(second, two, idle_control)
    if clock is None:
        idle = pool.submit(idle_close, idle_started, idle_seconds, idle_side, idle_other)
    else:
        active = run.paired(second, two, idle_control)[:2]

    # A captured upgrade cannot be replayed to take over the control socket:
    # the replay is refused and the first socket goes on hearing of streams.
    captured = run.signed(one, control_path)
    control = run.open(one, control_path, headers=captured)
    time.sleep(0.2)
    run.open(one, control_path, expected=401, headers=captured)
    # Unpaired at the deadline: closed with 4408 and the id is spent.
    started = time.monotonic()
    alone, target = run.new_stream(first, one, control)
    if clock is None:
        assert alone.closed(timeout=pair_seconds + 15) == 4408
        assert pair_seconds * 29 / 30 <= time.monotonic() - started <= pair_seconds + 10
    else:
        advance(clock, 29_999, alone, idle_side, idle_other)
        assert not select.select([alone.stream], [], [], 0.1)[0], "pair timer fired early"
        advance(clock, 30_000, alone, idle_side, idle_other)
        assert alone.closed(timeout=8) == 4408
    run.open(one, target, expected=404)

    # A frame before pairing is refused, and nothing is kept for the machine.
    early, target = run.new_stream(first, one, control)
    early.write("too soon")
    assert early.closed() == 1008
    run.open(one, target, expected=404)

    # One bound socket per side; a second is refused and the first keeps working.
    side, other, target = run.paired(first, one, control)
    run.forwards(side, other)
    assert run.open(first, target).closed() == 4409
    assert run.open(one, target).closed() == 4409
    run.forwards(side, other)
    # Another owner's token on this stream id, or for this machine, is refused.
    run.open(second, target, expected=403)
    run.open(two, target, expected=403)
    run.open(second, "/agent/v1/relay/stream/new?machine=" + one["id"], expected=404)
    run.open(first, "/agent/v1/relay/stream/new?machine=" + two["id"], expected=404)
    run.open(one, "/agent/v1/relay/stream/s_" + "A" * 43, expected=404)
    run.forwards(side, other)
    # 48 KiB arrives intact. One byte more closes with 1009 and ends the stream.
    largest = "A" * MAX_FRAME
    side.write(largest)
    assert other.text() == largest
    side.write(largest + "A")
    assert side.closed() == 1009
    assert other.closed() == 1000
    eventually(lambda: run.open(one, target, expected=404))

    # Eight pending streams. The ninth is refused until one is gone.
    pending = [run.new_stream(first, one, control) for _ in range(8)]
    ninth = "/agent/v1/relay/stream/new?machine=" + one["id"]
    run.open(first, ninth, expected=429)
    for waiting, _ in pending:
        waiting.close()

    def again():
        opened = run.new_stream(first, one, control)
        opened[0].close()

    eventually(again)
    time.sleep(1)

    # Sixteen open streams for one machine. The seventeenth is refused.
    streams = [run.paired(first, one, control) for _ in range(16)]
    extra, target = run.new_stream(first, one, control)
    run.open(one, target, expected=429)
    run.forwards(*streams[-1][:2])
    streams[0][0].close()
    assert streams[0][1].closed() == 1000
    freed = eventually(lambda: run.open(one, target))
    assert extra.json() == {"paired": True}
    run.forwards(extra, freed)
    for opened in [*streams[1:], (extra, freed)]:
        opened[0].close()
        assert opened[1].closed() == 1000
    time.sleep(1)

    # Removing a machine closes its control, stream and pending sockets.
    side, other, _ = run.paired(first, one, control)
    waiting, target = run.new_stream(first, one, control)
    run.form("/machines/remove", other_owner, {"machine": one["id"]}, expected=404)
    run.forwards(side, other)
    run.form("/machines/remove", owner, {"machine": one["id"]}, expected=204)
    for closed in (control, side, other, waiting):
        assert closed.closed() in (1000, 1008)
    run.open(one, control_path, expected=401)
    run.open(one, target, expected=401)
    run.open(first, ninth, expected=404)
    poll(one, 401)
    run.form("/machines/remove", owner, {"machine": one["id"]}, expected=404)

    # Wardens are capped for each account (one is linked already) and in all.
    def link(cookie, expected):
        public, private = run.key_pair()
        text = run.form("/wardens", cookie, {"publicKey": public}, expected)[0]
        return {**json.loads(text), "private": private} if expected == 200 else None

    for _ in range(4):
        spare = link(owner, 200)
    link(owner, 429)
    link(owner, 429)
    # The other account is not affected, and refusals used none of the 20.
    for _ in range(4):
        link(other_owner, 200)
    for subject in ("player-11", "player-12"):
        session = run.sign_in(subject)
        for _ in range(5):
            link(session, 200)
    link(run.sign_in("player-13"), 429)

    # One agent's accepted requests, and so its stored nonces, are capped.
    def signed_report(expected):
        target = f"/agent/v1/wardens/check?machine={two['id']}"
        status, text, _ = call(run.address, "POST", target, "x",
                               {"Host": HOST, **run.signed(spare, target, "POST", "x")})
        assert status == expected, (expected, status, text)

    for _ in range(200):
        signed_report(404)
    signed_report(401)

    # Step-up starts are capped, which caps join codes and machines.
    statuses = []
    while 429 not in statuses and len(statuses) <= 10:
        csrf = re.search('value="([a-f0-9]{64})"', run.request("GET", "/", owner)[0])[1]
        statuses.append(call(run.address, "POST", "/auth/step-up", urlencode({"csrf": csrf}),
                             {"Host": HOST, "Cookie": owner, "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin",
                              "Content-Type": "application/x-www-form-urlencoded"})[0])
    # Six were used above: four refused claims, one other account and the code.
    assert statuses == [200] * 4 + [429], statuses

    if clock is None:
        idle.result()
    else:
        virtual_idle(clock, run, (idle_side, idle_other), active)


@contextmanager
def shown(server, name):
    """Print what the server wrote when a case fails: a status alone does not say why."""
    try:
        yield
    except BaseException:
        server.kill()
        try:
            written = server.communicate(timeout=8)[1]
        except subprocess.TimeoutExpired as waited:
            written = waited.stderr or b""
        print(f"--- what the {name} server wrote\n{written[-8000:].decode(errors='replace')}", file=sys.stderr, flush=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    timing = parser.add_mutually_exclusive_group()
    timing.add_argument("--virtual-time", action="store_true", help="advance a test host's socket clock via stdin")
    timing.add_argument("--real-time", action="store_true", help="use the unchanged relay deadlines")
    args = parser.parse_args()
    if args.virtual_time and os.name != "posix":
        parser.error("--virtual-time needs selectable subprocess pipes")
    cli, provider = str(args.cli.resolve(strict=True)), args.provider.resolve(strict=True)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        app = shutil.copytree(EXAMPLE, root / "app", ignore=shutil.ignore_patterns("*.py", "__pycache__"))
        pair, idle = deadlines(app / "main.kscript", args.real_time or args.virtual_time)
        manifest = json.loads((app / "kscript.json").read_text(encoding="utf-8"))
        for dependency in manifest["dependencies"].values():
            shutil.copytree(ROOT / "libraries" / dependency["path"], app / dependency["path"])

        def run(*command, cwd=app, denied=""):
            done = subprocess.run([cli, *command], cwd=cwd, capture_output=True, text=True, timeout=300)
            if denied:
                assert done.returncode and denied in done.stdout + done.stderr, (command, done.stdout)
            else:
                assert done.returncode == 0, (command, done.stdout, done.stderr)

        # A provider package without its delegation is refused. The listener
        # itself is the operator's `--listen`; `listen` delegates it to packages.
        for name in ("kscript/crypto", "kscript/oidc", "kscript/shared"):
            denied = json.loads(json.dumps(manifest))
            del denied["dependencies"][name]["service"]
            (app / "kscript.json").write_text(json.dumps(denied), encoding="utf-8")
            run("lock", "main.kscript", denied="KS_GRANT")
        # Any other package needs `listen` before it can touch a socket.
        other = root / "other"
        (other / "raw").mkdir(parents=True)
        (other / "raw" / "kscript.json").write_text(json.dumps({
            "schemaVersion": 1, "name": "acme/raw", "kind": "library", "version": "1.0.0",
            "exports": {".": "index.kscript"}}), encoding="utf-8")
        (other / "raw" / "index.kscript").write_text(
            'export fn shut(name: string): map => hostSocket({op: "close", name: name, code: 1000})\n', encoding="utf-8")
        (other / "main.kscript").write_text('import "acme/raw" as raw\necho raw.shut("control")\n', encoding="utf-8")
        # With no host right at all the primitive does not exist for it.
        for rights, code in (({}, "KS_CALL"), ({"host": ["connect"]}, "KS_GRANT")):
            (other / "kscript.json").write_text(json.dumps({
                "schemaVersion": 1, "dependencies": {"acme/raw": {"path": "raw", **rights}}}), encoding="utf-8")
            run("lock", "main.kscript", cwd=other, denied=code)
        (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        run("lock", "main.kscript")
        run("check", "main.kscript", "--locked")
        native = app / ("relay.exe" if os.name == "nt" else "relay")
        run("build", "main.kscript", "--out", str(native), "--locked")

        signer = root / "signer"
        signer.mkdir()
        dependencies = {name: manifest["dependencies"][name]
                        for name in ("kscript/crypto", "kscript/http", "kscript/service")}
        for dependency in dependencies.values():
            shutil.copytree(ROOT / "libraries" / dependency["path"], signer / dependency["path"])
        (signer / "main.kscript").write_text(SIGNER, encoding="utf-8")
        (signer / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}),
                                            encoding="utf-8")
        run("lock", "main.kscript", cwd=signer)

        idp = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        idp.issuer = f"http://127.0.0.1:{idp.server_port}"
        idp.signer = Signer(root)
        idp.codes = {}
        threading.Thread(target=idp.serve_forever, daemon=True).start()

        def service(name, settings):
            executable = configure(provider, root / name, settings)
            # A first launch of a fresh copy can be slow enough to miss a deadline.
            subprocess.run([executable], input=b"", check=True, capture_output=True, timeout=60)
            return str(executable)

        def variant(name, command, flags):
            settings = {"crypto": True, "identity": str(root / name / "accounts.sqlite"),
                        "shared": {"path": str(root / name / "shared.sqlite")},
                        "oidc": {"issuer": idp.issuer, "clientId": CLIENT, "clientSecret": SECRET,
                                 "redirectUri": ORIGIN + "/auth/callback", "postLogoutRedirectUri": ORIGIN + "/"}}
            executable = service(name, settings)
            served = [*command, "--listen", "127.0.0.1:0", "--serve", "--workers", "4",
                      "--socket-per-ip", "256"]
            unsigned = [*served, *flags]
            # No provider grant: the upgrade is not accepted.
            with listening(unsigned, app) as (_, address):
                headers = {"Authorization": "Bearer x", "X-RW-Time": "1", "X-RW-Signature": "x"}
                try:
                    status = Socket(address, "/agent/v1/relay/control", headers).status
                except (AssertionError, ConnectionError):
                    status = None
                assert status != 101, status
            signing = service(name + "-signer", {"crypto": True})
            with listening([cli, "serve", "main.kscript", "--port", "0", "--service", signing,
                            "--workers", "2", "--locked"], signer) as (_, keys), \
                    listening([*served, "--service", executable, *flags], app, socket_clock=args.virtual_time,
                              drain=False) as (server, address):
                with ThreadPoolExecutor(1) as pool, shown(server, name):
                    cases(Run(address, keys, idp), pool, pair, idle, server if args.virtual_time else None)
            print(f"relay: {name} passed", flush=True)

        with ThreadPoolExecutor(2) as pool:
            runs = [pool.submit(variant, "vm", [cli, "run", "main.kscript"], ["--locked"]),
                    pool.submit(variant, "standalone", [str(native)], [])]
            for done in runs:
                done.result()
        idp.shutdown()
        idp.server_close()
    print("relay: every case passed on the VM and standalone")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    main()
