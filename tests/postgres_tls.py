"""Disposable loopback peer for the service's PostgreSQL certificate checks."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import socket
import ssl
import struct
import subprocess
import tempfile

PASSWORD = b"disposable"

# openssl ca accepts explicit start and end dates even on OpenSSL 3.0.
CONFIG = """\
[req]
distinguished_name = dn
[dn]
[ca]
default_ca = local
[local]
database = index
serial = serial
new_certs_dir = .
certificate = ca.pem
private_key = ca.key
default_md = sha256
policy = subject
unique_subject = no
[subject]
commonName = supplied
[server]
subjectAltName = DNS:localhost,IP:127.0.0.1
extendedKeyUsage = serverAuth
[wrong]
subjectAltName = DNS:elsewhere.invalid,IP:127.0.0.2
extendedKeyUsage = serverAuth
"""


def certificates(root):
    def openssl(command, *args):
        result = subprocess.run(["openssl", command, "-config", "ca.cnf", *args], cwd=root,
                                timeout=10, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stderr)

    (root / "index").touch()
    (root / "serial").write_text("01\n")
    (root / "ca.cnf").write_text(CONFIG)
    key = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    authority = [*key, "-x509", "-days", "7", "-addext", "basicConstraints=critical,CA:TRUE"]
    openssl("req", *authority, "-subj", "/CN=Disposable Test CA",
            "-out", "ca.pem", "-keyout", "ca.key")
    openssl("req", *authority, "-subj", "/CN=Unrelated CA",
            "-out", "other.pem", "-keyout", "other.key")
    openssl("req", *key, "-subj", "/CN=fixture", "-out", "server.csr", "-keyout", "server.key")
    now = datetime.now(timezone.utc)

    def date(offset):
        return (now + timedelta(days=offset)).strftime("%Y%m%d%H%M%SZ")

    def leaf(start, end, extensions="server"):
        openssl("ca", "-batch", "-notext", "-extensions", extensions,
                "-startdate", date(start), "-enddate", date(end), "-in", "server.csr",
                "-out", "leaf.pem")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(root / "leaf.pem", root / "server.key")
        der = ssl.PEM_cert_to_DER_cert((root / "leaf.pem").read_text())
        return context, hashlib.sha256(der).digest()

    valid = leaf(-1, 1)
    cases = [
        (valid, "scram"),  # DNS name
        (valid, "scram"),  # loopback address
        (valid, "TLSV1_ALERT_UNKNOWN_CA"),
        (leaf(-1, 1, "wrong"), "SSLV3_ALERT_BAD_CERTIFICATE"),
        # TLS uses certificate_expired for both ends of the validity window.
        (leaf(-2, -1), "SSLV3_ALERT_CERTIFICATE_EXPIRED"),
        (leaf(1, 2), "SSLV3_ALERT_CERTIFICATE_EXPIRED"),
        (valid, "plain"),
        (valid, "trust"),
    ]
    return (root / "ca.pem").read_text(), (root / "other.pem").read_text(), cases


def exact(stream, size):
    data = b""
    while len(data) < size:
        chunk = stream.recv(size - len(data))
        if not chunk:
            raise AssertionError("connection closed early")
        data += chunk
    return data


def message(stream):
    tag = exact(stream, 1)
    return tag, exact(stream, struct.unpack("!I", exact(stream, 4))[0] - 4)


def send(stream, tag, body):
    stream.sendall(tag + struct.pack("!I", len(body) + 4) + body)


def silent(stream):
    """The client must give up without sending anything more."""
    try:
        data = stream.recv(1)
    except (ConnectionError, ssl.SSLError):
        return
    if data:
        raise AssertionError("client sent data to a rejected server")


def scram(stream, binding):
    send(stream, b"R", struct.pack("!I", 10) + b"SCRAM-SHA-256-PLUS\0SCRAM-SHA-256\0\0")
    tag, body = message(stream)
    mechanism, rest = body.split(b"\0", 1)
    assert tag == b"p" and mechanism == b"SCRAM-SHA-256-PLUS"
    header = b"p=tls-server-end-point,,"
    first = rest[4:]
    assert first.startswith(header)
    bare = first[len(header):]
    nonce = bare.split(b"r=", 1)[1] + b"server"
    salt = b"fixture-salt"
    challenge = b"r=%s,s=%s,i=4096" % (nonce, base64.b64encode(salt))
    send(stream, b"R", struct.pack("!I", 11) + challenge)
    tag, final = message(stream)
    without_proof, proof = final.rsplit(b",p=", 1)
    fields = dict(part.split(b"=", 1) for part in without_proof.split(b","))
    assert tag == b"p" and fields[b"r"] == nonce
    assert base64.b64decode(fields[b"c"]) == header + binding, "channel binding"

    def mac(key, data):
        return hmac.new(key, data, hashlib.sha256).digest()

    salted = hashlib.pbkdf2_hmac("sha256", PASSWORD, salt, 4096)
    signed = b",".join([bare, challenge, without_proof])
    client_key = mac(salted, b"Client Key")
    signature = mac(hashlib.sha256(client_key).digest(), signed)
    assert base64.b64decode(proof) == bytes(a ^ b for a, b in zip(client_key, signature))
    verifier = base64.b64encode(mac(mac(salted, b"Server Key"), signed))
    send(stream, b"R", struct.pack("!I", 12) + b"v=" + verifier)
    send(stream, b"R", struct.pack("!I", 0))


def aborted(error, mode):
    """Whether a rejecting client ended the connection as expected.

    Linux resets a socket closed with unread data, which can discard the alert
    before it is read. The client still sent nothing and reports a failure.
    """
    if mode in ("scram", "trust"):
        return False
    return isinstance(error, (ssl.SSLEOFError, ConnectionError)) or error.reason == mode


def serve(connection, context, binding, mode):
    assert exact(connection, 8) == struct.pack("!II", 8, 80877103), "expected SSLRequest"
    if mode == "plain":
        connection.sendall(b"N")
        silent(connection)
        return
    connection.sendall(b"S")
    with context.wrap_socket(connection, server_side=True,
                             do_handshake_on_connect=False) as stream:
        try:
            stream.do_handshake()
        except (ssl.SSLError, ConnectionError) as error:
            if aborted(error, mode):
                return
            raise AssertionError(f"{mode}: handshake failed") from error
        if mode not in ("scram", "trust"):
            # TLS 1.3 reports the client's alert on the first read.
            try:
                data = stream.recv(1)
            except (ssl.SSLError, ConnectionError) as error:
                assert aborted(error, mode), f"{mode}: {error}"
                return
            if not data:
                return  # Closed without sending anything.
            raise AssertionError(f"expected {mode}, received {data!r}")
        length = struct.unpack("!I", exact(stream, 4))[0]
        exact(stream, length - 4)
        if mode == "trust":
            send(stream, b"R", struct.pack("!I", 0))
            silent(stream)
            return
        scram(stream, binding)
        send(stream, b"Z", b"I")
        tag, _ = message(stream)
        assert tag == b"Q"
        send(stream, b"C", b"SET\0")
        send(stream, b"Z", b"I")
        # Stay open until the client leaves, so the reply is not cut off.
        try:
            while stream.recv(4096):
                pass
        except (ConnectionError, ssl.SSLError):
            pass


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        ca, other, cases = certificates(Path(directory))
    # Keys are already off disk. The test receives only a port and public certificates.
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(20)
        print(json.dumps([server.getsockname()[1], ca, other]), flush=True)
        for (context, binding), mode in cases:
            connection, _ = server.accept()
            with connection:
                connection.settimeout(10)
                serve(connection, context, binding, mode)
