"""Disposable loopback peer for the service's HTTPS certificate checks."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile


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
subjectAltName = IP:127.0.0.1
extendedKeyUsage = serverAuth
[wrong]
subjectAltName = IP:127.0.0.2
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
    openssl("req", *key, "-x509", "-subj", "/CN=Disposable Test CA", "-days", "7",
            "-addext", "basicConstraints=critical,CA:TRUE", "-out", "ca.pem", "-keyout", "ca.key")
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
        return context

    valid = leaf(-1, 1)
    return (root / "ca.pem").read_text(), [
        (valid, "TLSV1_ALERT_UNKNOWN_CA"),
        (valid, None),
        (valid, None),
        (leaf(-1, 1, "wrong"), "SSLV3_ALERT_BAD_CERTIFICATE"),
        # TLS uses certificate_expired for both ends of the validity window.
        (leaf(-2, -1), "SSLV3_ALERT_CERTIFICATE_EXPIRED"),
        (leaf(1, 2), "SSLV3_ALERT_CERTIFICATE_EXPIRED"),
    ]


def serve(stream, alert):
    try:
        stream.do_handshake()
    except ssl.SSLError as error:
        if alert and error.reason == alert:
            return
        raise
    if alert:
        raise AssertionError(f"TLS handshake succeeded, expected {alert}")
    request = b""
    while not request.endswith(b"\r\n\r\nfixture"):
        chunk = stream.recv(4096)
        if not chunk or len(request) > 4096:
            raise AssertionError("missing fixture POST body")
        request += chunk
    # The body names the caller, so the test sees which User-Agent was sent.
    lines = request.split(b"\r\n\r\n")[0].split(b"\r\n")[1:]
    name = b",".join(line.split(b": ", 1)[1] for line in lines if line.lower().startswith(b"user-agent: "))
    stream.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n%s" % (len(name), name))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        ca, cases = certificates(Path(directory))
    # Keys are already off disk. The test receives only a port and a public certificate.
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(10)
        print(json.dumps([server.getsockname()[1], ca]), flush=True)
        for context, expected in cases:
            connection, _ = server.accept()
            with connection:
                connection.settimeout(5)
                with context.wrap_socket(connection, server_side=True,
                                         do_handshake_on_connect=False) as stream:
                    serve(stream, expected)
