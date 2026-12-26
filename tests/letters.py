"""Mail servers on loopback, and an application with a provider of its own. The mail tests use it."""

from contextlib import contextmanager
from email import message_from_bytes, policy
from http.server import BaseHTTPRequestHandler, HTTPServer
import base64
import json
import os
from pathlib import Path
import shutil
import socketserver
import ssl
import subprocess
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
LIBS = ROOT / "libraries"
SUFFIX = ".exe" if os.name == "nt" else ""
# The libraries of a mail, and the ones that a queue needs besides.
MAIL = ("mail", "service", "terminal")
QUEUE = (*MAIL, "queue")
JOBS = (*QUEUE, "job", "worker", "calendar", "convert", "json", "csv")
WEB = (*MAIL, "routes", "policy", "router", "http", "middleware", "query", "web", "html", "json", "component", "view")
CALLS = {"ai", "mail", "queue", "job", "worker"}


class Letter:
    """One letter as the server got it."""

    def __init__(self, sender, people, data, secure, user):
        self.sender, self.people, self.data, self.secure, self.user = sender, people, data, secure, user
        self.message = message_from_bytes(data, policy=policy.default)

    def __getitem__(self, name):
        return self.message[name]

    def part(self, kind):
        return self.message.get_body(preferencelist=(kind,)).get_content()

    def files(self):
        return {part.get_filename(): (part.get_content_type(), part.get_payload(decode=True))
                for part in self.message.iter_attachments()}


class Connection(socketserver.StreamRequestHandler):
    timeout = 20

    def say(self, *lines):
        self.wfile.write(b"".join(line.encode() + b"\r\n" for line in lines))

    def secure(self):
        self.connection = self.server.tls.wrap_socket(self.connection, server_side=True)
        self.rfile, self.wfile = self.connection.makefile("rb"), self.connection.makefile("wb", 0)

    def hello(self, secure):
        server = self.server
        offers = ["test"]
        if server.tls and not server.wrapped and not secure and server.offers_tls:
            offers.append("STARTTLS")
        if server.login and (secure or server.wrapped):
            offers.append("AUTH PLAIN")
        self.say(*(f"250-{offer}" for offer in offers), "250 SIZE 2000000")

    def handle(self):
        try:
            self.talk()
        except (OSError, ssl.SSLError):
            # A client that does not trust this server only goes away.
            pass

    def talk(self):
        server = self.server
        secure = server.wrapped
        if server.wrapped:
            self.secure()
        user, sender, people = None, None, []
        self.say("220 test")
        while line := self.rfile.readline(4096):
            text = line.decode("ascii").rstrip("\r\n")
            server.heard.append(text.split(" ")[0])
            word = text.split(":")[0].upper()
            if word.startswith("EHLO"):
                self.hello(secure)
            elif word == "STARTTLS":
                self.say("220 go")
                self.secure()
                secure, user = True, None
            elif word.startswith("AUTH PLAIN"):
                name, word = base64.b64decode(text.split(" ")[2]).decode().split("\0")[1:]
                user = name if (name, word) == server.login else None
                self.say("235 ok" if user else f"535 no {word}")
            elif server.login and not user and word not in ("QUIT", "RSET"):
                self.say("530 sign in")
            elif word == "MAIL FROM":
                sender, people = text.split("<")[1].split(">")[0], []
                self.say("250 ok")
            elif word == "RCPT TO":
                person = text.split("<")[1].split(">")[0]
                refused = server.refuses.get(person)
                people += [] if refused else [person]
                self.say(f"{refused} no {person}" if refused else "250 ok")
            elif word == "DATA":
                self.say("354 go")
                data = b""
                while (line := self.rfile.readline()) != b".\r\n":
                    data += line[1:] if line.startswith(b".") else line
                time.sleep(server.slow)
                status = server.answers.pop(0) if server.answers else 250
                if status == 250:
                    server.letters.append(Letter(sender, people, data, secure, user))
                self.say(f"{status} done")
            elif word == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("250 ok")


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


@contextmanager
def post(tls=None, wrapped=False, login=None, offers_tls=True):
    """A mail server that keeps what it gets. `answers` are its next answers to a whole letter,
    each after `slow` seconds."""
    with Server(("127.0.0.1", 0), Connection) as server:
        server.tls, server.wrapped, server.login, server.offers_tls = tls, wrapped, login, offers_tls
        server.letters, server.heard, server.answers, server.refuses, server.slow = [], [], [], {}, 0
        server.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield server
        finally:
            server.shutdown()


class Receiver(BaseHTTPRequestHandler):
    """In place of the HTTP interface of SendGrid. `answers` are its next statuses."""
    timeout = 3

    def log_message(self, *_):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        auth = self.headers.get("Authorization") == "Bearer " + self.server.key
        assert self.server.key.encode() not in raw
        self.server.received.append((self.path, self.headers["Content-Type"], auth, json.loads(raw)))
        status = self.server.answers.pop(0) if getattr(self.server, "answers", None) else 202
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/never")
        # Make accidental exposure in either headers or response bodies detectable.
        self.send_header("X-Trace", self.server.key)
        self.end_headers()
        self.wfile.write(self.server.key.encode())


@contextmanager
def interface(key):
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        server.key, server.received, server.answers = key, [], []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class Application:
    """A program in a folder of its own, with its copy of the provider."""

    def __init__(self, cli, provider, root, libraries=MAIL):
        self.cli, self.root = cli, root
        self.folder, self.private = root / "app", root / "private"
        root.mkdir(exist_ok=True)
        self.folder.mkdir()
        self.private.mkdir(mode=0o700)
        self.service = Path(shutil.copy2(provider, self.private))
        self.config = self.private / "kscript-services.json"
        self.config.touch(mode=0o600)
        self.config.write_text("{}", encoding="utf-8")
        self.env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
        self.secrets = []
        self.deps = {}
        for name in libraries:
            shutil.copytree(LIBS / ("kscript-" + name), self.folder / ("kscript-" + name))
            self.deps["kscript/" + name] = {"path": "kscript-" + name, **({"service": True} if name in CALLS else {}),
                                            **({"listen": True} if name == "routes" else {})}
        self.manifest()

    def manifest(self):
        text = json.dumps({"schemaVersion": 1, "dependencies": self.deps})
        (self.folder / "kscript.json").write_text(text, encoding="utf-8")

    def configure(self, settings):
        self.config.write_text(json.dumps(settings), encoding="utf-8")

    def forget(self):
        """What the last program left behind. SQLite may still remove some of it."""
        for path in self.private.glob("*.sqlite*"):
            path.unlink(missing_ok=True)

    def left(self):
        """The bytes of every store. Again when SQLite moves some of them meanwhile."""
        while True:
            try:
                return b"".join(path.read_bytes() for path in sorted(self.private.glob("*.sqlite*")))
            except FileNotFoundError:
                continue

    def run(self, *args, error=None, timeout=120):
        done = subprocess.run([str(arg) for arg in args], cwd=self.folder, env=self.env, capture_output=True, timeout=timeout)
        output = done.stdout + done.stderr
        assert not any(secret.encode() in output for secret in self.secrets), "a secret in the output"
        if error:
            assert done.returncode and error.encode() in output, (args, done)
        else:
            assert done.returncode == 0, (args, done)
        return done

    def programs(self, name, source, entry="main.test.kscript"):
        """The program on the VM and as an executable of its own."""
        (self.folder / entry).write_text(source, encoding="utf-8")
        self.run(self.cli, "lock", entry)
        self.run(self.cli, "check", entry, "--locked")
        exe = self.folder / (name + SUFFIX)
        self.run(self.cli, "build", entry, "--out", exe, "--locked")
        return [([self.cli, "run", entry], ["--locked"]), ([exe], [])]

    def start(self, program, *grants, error=None):
        cmd, flags = program
        done = self.run(*cmd, "--service", self.service, *grants, *flags, error=error)
        if error:
            return None
        text = done.stdout.decode("utf-8")
        return (json.loads(text)["result"]["output"] if flags else text).strip()
