"""A passkey device in a few lines of Python, for tests only. Nothing here is constant in time."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from hashlib import sha256
import json
import secrets

P = 2**256 - 2**224 + 2**192 + 2**96 - 1
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296, 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def text(data):
    return urlsafe_b64encode(data).rstrip(b"=").decode()


def data(text):
    return urlsafe_b64decode(text + "=" * (-len(text) % 4))


def cbor(value):
    def head(kind, number):
        for size, mark in ((0, None), (1, 24), (2, 25), (4, 26)):
            if number < (24 if not size else 256**size):
                return bytes([kind << 5 | (mark or number)]) + (number.to_bytes(size, "big") if size else b"")
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        return head(3, len(value.encode())) + value.encode()
    return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())


def add(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0] and (a[1] + b[1]) % P == 0:
        return None
    slope = (3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, P) if a == b else (b[1] - a[1]) * pow(b[0] - a[0], -1, P)
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


def times(k, point):
    total = None
    while k:
        if k & 1:
            total = add(total, point)
        point, k = add(point, point), k >> 1
    return total


class P256:
    """As a phone or a laptop makes it."""

    algorithm = -7

    def __init__(self):
        self.d = secrets.randbelow(N - 1) + 1
        x, y = times(self.d, G)
        self.key = cbor({1: 2, 3: -7, -1: 1, -2: x.to_bytes(32, "big"), -3: y.to_bytes(32, "big")})

    def sign(self, message):
        digest = int.from_bytes(sha256(message).digest(), "big")
        k = secrets.randbelow(N - 1) + 1
        r = times(k, G)[0] % N
        s = pow(k, -1, N) * (digest + r * self.d) % N

        def number(value):
            raw = value.to_bytes(value.bit_length() // 8 + 1, "big")
            return b"\x02" + bytes([len(raw)]) + raw
        body = number(r) + number(s)
        return b"\x30" + bytes([len(body)]) + body


def prime(bits):
    while True:
        n = secrets.randbits(bits) | 3 << bits - 2 | 1
        if all(n % small for small in range(3, 2000, 2)) and all(
                strong(n, secrets.randbelow(n - 3) + 2) for _ in range(12)):
            return n


def strong(n, base):
    d, twos = n - 1, 0
    while d % 2 == 0:
        d, twos = d // 2, twos + 1
    x = pow(base, d, n)
    if x in (1, n - 1):
        return True
    for _ in range(twos - 1):
        x = x * x % n
        if x == n - 1:
            return True
    return False


class RSA:
    """As Windows Hello makes it."""

    algorithm = -257

    def __init__(self):
        e = 65537
        while True:
            p, q = prime(1024), prime(1024)
            if p != q and (p - 1) % e and (q - 1) % e:
                break
        self.n, self.d = p * q, pow(e, -1, (p - 1) * (q - 1))
        self.key = cbor({1: 3, 3: -257, -1: self.n.to_bytes(256, "big"), -2: b"\x01\x00\x01"})

    def sign(self, message):
        info = bytes.fromhex("3031300d060960864801650304020105000420") + sha256(message).digest()
        block = b"\x00\x01" + b"\xff" * (256 - 3 - len(info)) + b"\x00" + info
        return pow(int.from_bytes(block, "big"), self.d, self.n).to_bytes(256, "big")


class Device:
    """One passkey. `origin` is what the browser says, and nobody asks it to be true."""

    def __init__(self, origin, kind=P256):
        self.origin, self.pair = origin, kind()
        self.id, self.handle, self.counter = secrets.token_bytes(32), None, 0

    def _client(self, kind, challenge):
        said = {"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}
        return json.dumps(said, separators=(",", ":")).encode()

    def _signed(self, domain, flags, more=b""):
        return sha256(domain.encode()).digest() + bytes([flags]) + self.counter.to_bytes(4, "big") + more

    def create(self, options):
        options = json.loads(options)["create"]
        assert self.pair.algorithm in [each["alg"] for each in options["pubKeyCredParams"]]
        assert text(self.id) not in [each["id"] for each in options["excludeCredentials"]]
        self.handle = data(options["user"]["id"])
        client = self._client("webauthn.create", options["challenge"])
        attested = bytes(16) + len(self.id).to_bytes(2, "big") + self.id + self.pair.key
        object_ = cbor({"fmt": "none", "attStmt": {}, "authData": self._signed(options["rp"]["id"], 0x45, attested)})
        return json.dumps({"id": text(self.id), "clientDataJSON": text(client), "attestationObject": text(object_)})

    def get(self, options):
        options = json.loads(options)["get"]
        allowed = [each["id"] for each in options["allowCredentials"]]
        assert not allowed or text(self.id) in allowed
        client = self._client("webauthn.get", options["challenge"])
        signed = self._signed(options["rpId"], 5)
        return json.dumps({
            "id": text(self.id), "clientDataJSON": text(client), "authenticatorData": text(signed),
            "signature": text(self.pair.sign(signed + sha256(client).digest())), "userHandle": text(self.handle)})
