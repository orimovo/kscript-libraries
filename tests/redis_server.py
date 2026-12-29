"""A disposable Redis or Valkey server for tests, on a loopback port of its own.

  python3 -B tests/redis_server.py [--tls] COMMAND...

runs a command and stops the server after it. KSCRIPT_TEST_REDIS is the address
of a user with no more rights than a queue or a shared state needs, and
KSCRIPT_TEST_REDIS_ADMIN that of one who may look at everything. The password
and the certificate are made for one run. The program is redis-server
or valkey-server on PATH, or a container of the image below if there is none.
"""

import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit

IMAGE = "redis:7-alpine"
# What services/README.md asks for, and nothing more.
RIGHTS = {
    "keys": "~shop:* +get +mget +set +del +exists +pexpire +pttl +incrby +rpush +lpop +lrange +ping +select",
    "stores": "~{kscript_* +@read +@write -@dangerous +evalsha +eval +time +info +ping +select",
}


class RedisError(Exception):
    pass


class Client:
    """One connection. `ask` returns bytes, numbers, None and lists."""

    def __init__(self, url, ca=None, timeout=30):
        parts = urlsplit(url)
        stream = socket.create_connection((parts.hostname, parts.port), timeout=timeout)
        if parts.scheme == "rediss":
            stream = ssl.create_default_context(cafile=ca).wrap_socket(stream, server_hostname=parts.hostname)
        self.stream, self.replies = stream, stream.makefile("rb")
        if parts.password:
            self.ask("AUTH", *([unquote(parts.username)] if parts.username else []), unquote(parts.password))
        if parts.path.strip("/"):
            self.ask("SELECT", parts.path.strip("/"))

    def ask(self, *parts):
        parts = [part if isinstance(part, bytes) else str(part).encode() for part in parts]
        self.stream.sendall(b"*%d\r\n" % len(parts) + b"".join(b"$%d\r\n%s\r\n" % (len(part), part) for part in parts))
        return self.reply()

    def reply(self):
        line = self.replies.readline()
        if not line.endswith(b"\r\n"):
            raise ConnectionError("closed")
        kind, text = line[:1], line[1:-2]
        if kind == b"-":
            raise RedisError(text.decode())
        if kind == b"+":
            return text
        if kind == b":":
            return int(text)
        if int(text) < 0:
            return None
        if kind == b"*":
            return [self.reply() for _ in range(int(text))]
        return self.replies.read(int(text) + 2)[:-2]

    def close(self):
        self.replies.close()
        self.stream.close()


def certificate(folder):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=folder, check=True, capture_output=True, timeout=30)

    key = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    (folder / "server.ext").write_text("subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n")
    openssl("req", *key, "-x509", "-days", "1", "-subj", "/CN=Disposable CA", "-keyout", "ca.key", "-out", "ca.pem")
    openssl("req", *key, "-subj", "/CN=localhost", "-keyout", "server.key", "-out", "server.csr")
    openssl("x509", "-req", "-days", "1", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-CAcreateserial", "-extfile", "server.ext", "-out", "server.pem")
    (folder / "ca.pem").chmod(0o600)


def program():
    return shutil.which("redis-server") or shutil.which("valkey-server")


class Server:
    """The user `test` may do anything, `keys` and `stores` only what RIGHTS says."""

    def __init__(self, folder, *options):
        self.folder = Path(folder).resolve()
        self.password = "p@/%" + secrets.token_hex(12)
        self.program = program()
        self.name = "kscript-test-redis-" + secrets.token_hex(6)
        self.process = None
        with socket.socket() as one, socket.socket() as two:
            one.bind(("127.0.0.1", 0))
            two.bind(("127.0.0.1", 0))
            self.port, self.tls_port = one.getsockname()[1], two.getsockname()[1]
        certificate(self.folder)
        self.ca = str(self.folder / "ca.pem")
        (self.folder / "data").mkdir()
        place = str(self.folder) if self.program else "/test"
        lines = [
            "bind " + ("127.0.0.1" if self.program else "0.0.0.0"), "protected-mode no", "daemonize no",
            f"port {self.port}", f"tls-port {self.tls_port}", "tls-auth-clients no",
            f"tls-cert-file {place}/server.pem", f"tls-key-file {place}/server.key", f"tls-ca-cert-file {place}/ca.pem",
            f"dir {place}/data" if self.program else "dir /data", 'save ""', "appendonly yes", "appendfsync always",
            f"requirepass {self.password}", f"user test on >{self.password} ~* &* +@all",
            *(f"user {name} on >{self.password} {rights}" for name, rights in RIGHTS.items()), *options]
        config = self.folder / "redis.conf"
        config.touch(mode=0o600)
        config.write_text("\n".join(lines) + "\n")

    def url(self, user="test", database=2, scheme="redis", host=None):
        password = "".join(f"%{ord(c):02X}" if c in "@/%" else c for c in self.password)
        port, host = (self.port, host or "127.0.0.1") if scheme == "redis" else (self.tls_port, host or "localhost")
        return f"{scheme}://{user}:{password}@{host}:{port}/{database}"

    def docker(self, *args):
        return subprocess.run(["docker", *args], check=True, capture_output=True, timeout=60)

    def start(self):
        if self.program:
            with open(self.folder / "log", "ab") as log:
                self.process = subprocess.Popen([self.program, self.folder / "redis.conf"], stdout=log, stderr=log)
        elif self.process is None:
            self.process = self.name
            ports = [part for port in (self.port, self.tls_port) for part in ("-p", f"127.0.0.1:{port}:{port}")]
            self.docker("run", "-d", "--name", self.name, *ports, "-v", f"{self.folder}:/test:ro",
                        "--entrypoint", "redis-server", IMAGE, "/test/redis.conf")
        else:
            self.docker("start", self.name)
        until = time.monotonic() + 30
        while True:
            try:
                return self.client().close()
            except (OSError, RedisError):
                if time.monotonic() > until:
                    raise
                time.sleep(0.05)

    def client(self, **more):
        return Client(self.url(**more), self.ca, timeout=10)

    def kill(self):
        """At once, as a crash would."""
        if self.program:
            self.process.kill()
            self.process.wait()
        else:
            self.docker("kill", self.name)

    def __enter__(self):
        try:
            self.start()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        if self.program:
            if self.process:
                self.kill()
        elif self.process:
            self.docker("rm", "-f", "-v", self.name)


if __name__ == "__main__":
    tls = sys.argv[1] == "--tls"
    # CI keeps the data in memory with the other test databases, see tools/test_services.sh.
    with tempfile.TemporaryDirectory(dir=os.environ.get("KSCRIPT_TEST_STORES")) as directory, Server(directory) as server:
        scheme = "rediss" if tls else "redis"
        env = dict(os.environ, KSCRIPT_TEST_REDIS=server.url("stores", scheme=scheme),
                   KSCRIPT_TEST_REDIS_ADMIN=server.url(scheme=scheme))
        if tls:
            env["KSCRIPT_TEST_REDIS_CA"] = server.ca
        code = subprocess.run(sys.argv[1 + tls:], env=env).returncode
        # A failed command shows what the server itself said. A container keeps its own.
        if code and server.program:
            lines = (server.folder / "log").read_text(encoding="utf-8", errors="replace").splitlines()
            print("--- Redis log, last 200 lines ---", *lines[-200:], sep="\n", file=sys.stderr, flush=True)
    sys.exit(code)
