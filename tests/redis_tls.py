"""Loopback peer for the certificate checks of the service's Redis connection."""
import json
from pathlib import Path
import socket
import ssl
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).parent))
from postgres_tls import aborted, certificates, exact, silent  # noqa: E402

AUTH = b"*3\r\n$4\r\nAUTH\r\n$4\r\nshop\r\n$10\r\ndisposable\r\n"
PING = b"*1\r\n$4\r\nPING\r\n"


def serve(connection, context, mode):
    if mode == "plain":
        # A server without TLS says something else to a greeting it does not know.
        exact(connection, 1)
        connection.sendall(b"-ERR unknown command\r\n")
        connection.shutdown(socket.SHUT_WR)
        while connection.recv(4096):
            pass
        return
    with context.wrap_socket(connection, server_side=True, do_handshake_on_connect=False) as stream:
        try:
            stream.do_handshake()
            if mode == "scram":
                assert exact(stream, len(AUTH)) == AUTH
                stream.sendall(b"+OK\r\n")
                assert exact(stream, len(PING)) == PING
                stream.sendall(b"+PONG\r\n")
            # A rejected server gets no login, only the alert.
            silent(stream)
        except (ssl.SSLError, ConnectionError) as error:
            assert aborted(error, mode) or mode == "scram", f"{mode}: {error}"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        ca, other, cases = certificates(Path(directory))
    name, address, stranger, wrong, expired, early, plain, _ = cases
    cases = [name, address, stranger, stranger, wrong, expired, early, plain]
    # Keys are already off disk. The test receives only a port and public certificates.
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(20)
        print(json.dumps([server.getsockname()[1], ca, other]), flush=True)
        for (context, _), mode in cases:
            connection, _ = server.accept()
            with connection:
                connection.settimeout(10)
                serve(connection, context, mode)
