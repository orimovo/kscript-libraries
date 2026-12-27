"""Send mail through SMTP and SendGrid to servers on loopback, on the VM and standalone.

Run with python3 -B tests/mail_smtp.py /path/to/kscript /path/to/kscript-services.
Needs openssl for disposable certificates. No mail leaves the machine.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time

from letters import MAIL, QUEUE, Application, interface, post


TESTS = Path(__file__).resolve().parent
SHOP = {"email": "shop@books.test", "name": "Büro Books"}
USER = "books"
SEND = '''import "kscript/mail" as mail
let note = mail.compose(to: "ann@books.test", name: "Ann Räder", subject: "Tea \\"雪\\"", text: ".\\nAt four?\\n..\\n", html: "<p>At four? 雪</p>")
    ->to("bo@books.test")->cc("cy@books.test")->bcc("dee@books.test")->replyTo("help@books.test")
    ->attach("Rechnung März.pdf", "%PDF \\u0000\\r\\n.\\r\\n end"->toBytes())
echo note->send()->toJson()
'''
# The first server only drips, and the second one takes six seconds.
SLOW = '''import "kscript/mail" as mail
let note = mail.compose(to: "ann@books.test", subject: "Hi", text: "Hi Ann")
echo [note->send(timeout: 1s).code, note->send(mailer: "kind").code]->toJson()
'''
# A file from the folder that whoever runs the program allows.
FROM_FOLDER = '''import "kscript/io" as io
import "kscript/mail" as mail
echo mail.compose(to: "ann@books.test", subject: "Hi", text: "Hi Ann")->attach("may.pdf", io.readBytes("may.pdf"))->send().accepted
'''
FILE = b"%PDF \0\r\n.\r\n end"


def certificates(root):
    """An authority of its own, and a server that it knows as 127.0.0.1 and one as another name."""
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=root, check=True, capture_output=True, timeout=30)

    key = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes")
    openssl("req", *key, "-x509", "-days", "2", "-subj", "/CN=Disposable Test CA",
            "-addext", "basicConstraints=critical,CA:TRUE", "-out", "ca.pem", "-keyout", "ca.key")
    contexts = []
    for name, subject in (("here", "IP:127.0.0.1"), ("other", "DNS:mail.other.test")):
        openssl("req", *key, "-subj", "/CN=fixture", "-out", name + ".csr", "-keyout", name + ".key")
        (root / (name + ".ext")).write_text("subjectAltName=" + subject + "\nbasicConstraints=critical,CA:FALSE\n")
        openssl("x509", "-req", "-days", "2", "-in", name + ".csr", "-CA", "ca.pem", "-CAkey", "ca.key",
                "-set_serial", "7", "-extfile", name + ".ext", "-out", name + ".pem")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(root / (name + ".pem"), root / (name + ".key"))
        contexts.append(context)
    return contexts


def private(path, text):
    path.touch(mode=0o600)
    path.write_text(text, encoding="utf-8")
    return str(path)


def one(app, mailer, **more):
    app.configure({"mail": {"default": "shop", "from": SHOP, "mailers": {"shop": mailer}, **more}})


def smtp(server, **more):
    return {"transport": "smtp", "host": "127.0.0.1", "port": server.port, **more}


def sent(app, program):
    return json.loads(app.start(program))


def check(letter):
    assert (letter.sender, letter.people) == ("shop@books.test", ["ann@books.test", "bo@books.test", "cy@books.test", "dee@books.test"])
    people = [(one.display_name, one.addr_spec) for name in ("From", "To", "Cc", "Reply-To") for one in letter[name].addresses]
    assert people == [("Büro Books", "shop@books.test"), ("Ann Räder", "ann@books.test"), ("", "bo@books.test"),
                      ("", "cy@books.test"), ("", "help@books.test")], people
    # The Message-ID is 32 random hex characters and the sender's domain, so it can end in "dee@".
    rest = b"\r\n".join(line for line in letter.data.split(b"\r\n") if not line.startswith(b"Message-ID:"))
    assert letter["Bcc"] is None and b"dee@" not in rest
    assert letter["Subject"] == 'Tea "雪"' and letter["Date"] and letter["Message-ID"]
    assert letter.part("plain").splitlines() == [".", "At four?", ".."]
    assert "<p>At four? 雪</p>" in letter.part("html")
    assert letter.files() == {"Rechnung März.pdf": ("application/pdf", FILE)}
    # Seven bits and short lines get through every server on the way.
    assert letter.data.isascii() and max(map(len, letter.data.split(b"\r\n"))) <= 998


def servers(app, root, program):
    here, other = certificates(root)
    word = secrets.token_urlsafe(24)
    app.secrets.append(word)
    known = {"ca": private(app.private / "ca.pem", (root / "ca.pem").read_text(encoding="utf-8"))}
    login = {"user": USER, "passwordFile": private(app.private / "smtp.key", word + "\n")}
    good = {"accepted": True, "via": "shop", "status": None, "code": ""}

    # A local inbox such as Mailpit: no TLS and no sign-in, on this machine only.
    with post() as server:
        one(app, smtp(server, encryption="none"))
        assert sent(app, program) == good
        check(*server.letters)
        assert not server.letters[0].secure
        # One reader that the server refuses, and nobody gets it.
        server.refuses["bo@books.test"] = 550
        assert sent(app, program) == {"accepted": False, "via": "shop", "status": 550, "code": "refused"}
        server.refuses.clear()
        server.answers.append(451)
        assert sent(app, program)["status"] == 451
        assert len(server.letters) == 1
        # Longer than one call to the provider may take.
        server.slow = 5
        assert sent(app, program) == good
        assert len(server.letters) == 2

    with post(tls=here, login=(USER, word)) as server:
        one(app, smtp(server, **known, **login))
        assert sent(app, program) == good
        check(*server.letters)
        assert server.letters[0].secure and server.letters[0].user == USER
        # Nothing but the greeting goes over the open connection.
        assert server.heard[:2] == ["EHLO", "STARTTLS"]

        def refused(code, mailer):
            one(app, mailer)
            before = len(server.heard)
            result = sent(app, program)
            assert result == {"accepted": False, "via": "", "status": None, "code": code}, (code, result)
            assert len(server.letters) == 1
            return server.heard[before:]

        # An authority that nobody told it about, and a wrong password.
        assert "AUTH" not in refused("tls", smtp(server, **login))
        assert "MAIL" not in refused("auth", smtp(server, **known, user=USER, password="wrong"))
        # Somebody on the way took the offer of TLS out.
        server.offers_tls = False
        assert refused("tls", smtp(server, **known, **login)) == ["EHLO"]
        server.offers_tls, server.tls = True, other
        assert "AUTH" not in refused("tls", smtp(server, **known, **login))

    with post(tls=here, wrapped=True, login=(USER, word)) as server:
        one(app, smtp(server, encryption="tls", **known, **login))
        assert sent(app, program) == good
        check(*server.letters)
    # Nobody listens any more.
    assert sent(app, program)["code"] == "network"
    return here


def dripping(tls, closed):
    """A server that gives its greeting as one byte of a TLS record at a time, each within any
    limit. Puts the seconds until the client went away into `closed`."""
    def serve(listener):
        with listener, listener.accept()[0] as line:
            start = time.monotonic()
            line.settimeout(20)
            into, out = ssl.MemoryBIO(), ssl.MemoryBIO()
            talk = tls.wrap_bio(into, out, server_side=True)
            while True:
                try:
                    talk.do_handshake()
                    break
                except ssl.SSLWantReadError:
                    line.sendall(out.read())
                    into.write(line.recv(65536))
            line.sendall(out.read())
            talk.write(b"220 " + b"x" * 400 + b"\r\n")
            line.settimeout(0.1)
            try:
                for byte in out.read():
                    line.sendall(bytes([byte]))
                    try:
                        if not line.recv(65536):
                            break
                    except TimeoutError:
                        pass
            except OSError:
                pass
            closed.append(time.monotonic() - start)

    listener = socket.create_server(("127.0.0.1", 0))
    thread = threading.Thread(target=serve, args=(listener,), daemon=True)
    thread.start()
    return listener.getsockname()[1], thread


def slow(app, tls, program):
    """The time of a send is its end, also inside the provider: while the program goes on, no
    thread stays with a server that only drips."""
    ca = str(app.private / "ca.pem")
    closed = []
    with post() as server:
        port, thread = dripping(tls, closed)
        shop = {"transport": "smtp", "host": "127.0.0.1", "port": port, "encryption": "tls", "ca": ca}
        app.configure({"mail": {"default": "shop", "from": SHOP,
                                "mailers": {"shop": shop, "kind": smtp(server, encryption="none")}}})
        server.slow = 6
        assert sent(app, program) == ["timeout", ""]
        thread.join(30)
    assert closed and closed[0] < 4, closed


def sendgrid(app, program):
    key = "SG." + secrets.token_urlsafe(24)
    app.secrets.append(key)
    with interface(key) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        one(app, {"transport": "sendgrid", "origin": origin, "keyFile": private(app.private / "sendgrid.key", key)})
        assert sent(app, program)["accepted"]
        (path, kind, authorized, message), = server.received
        assert path == "/v3/mail/send" and kind == "application/json" and authorized
        assert message["personalizations"] == [{"to": [{"email": "ann@books.test", "name": "Ann Räder"}, {"email": "bo@books.test"}],
                                                "cc": [{"email": "cy@books.test"}], "bcc": [{"email": "dee@books.test"}]}]
        assert message["from"] == SHOP and message["reply_to"] == {"email": "help@books.test"} and message["subject"] == 'Tea "雪"'
        assert [part["type"] for part in message["content"]] == ["text/plain", "text/html"]
        (file,) = message["attachments"]
        assert (file["filename"], file["type"]) == ("Rechnung März.pdf", "application/pdf")
        # Only 202 means that it will be sent, and it goes nowhere else.
        for status in (400, 200, 302):
            server.answers.append(status)
            result = sent(app, program)
            assert result == {"accepted": False, "via": "shop", "status": status, "code": "refused"}, result
        assert len(server.received) == 4 and all(path == "/v3/mail/send" for path, *_ in server.received)


def queued(cli, provider, root):
    app = Application(cli, provider, root / "queued", QUEUE)
    source = (TESTS / "mail-queue.test.kscript").read_text(encoding="utf-8")
    for program in app.programs("queued", source):
        with post() as server:
            server.answers = [250, 250, 550, 550]
            app.configure({"jobs": str(app.private / "jobs.sqlite"),
                           "mail": {"default": "shop", "from": SHOP, "mailers": {"shop": smtp(server, encryption="none")}}})
            app.start(program)
            large, once, refused = server.letters
            assert [letter["Subject"] for letter in server.letters] == ["Large", "Once", "Refused"]
            assert large.people == ["ann@books.test", "bo@books.test"] and large["Bcc"] is None
            assert large.part("html").strip() == "<p>" + "雪 & snow " * 50000 + "</p>"
            assert large.part("plain").startswith("雪 & snow 雪 & snow")
            assert large.files() == {"may.pdf": ("application/pdf", b"%PDF-1.7 \0 end")}
        # A letter that was sent does not stay behind, and the queue never had it.
        assert "雪 & snow".encode() not in app.left()
        app.forget()


def attached(cli, provider, root):
    app = Application(cli, provider, root / "attached", (*MAIL, "io"))
    folder = root / "attached" / "invoices"
    folder.mkdir()
    pdf = b"%PDF-1.7\n" + bytes(range(256)) * 2000
    with post() as server:
        one(app, smtp(server, encryption="none"))
        for program in app.programs("attached", FROM_FOLDER):
            (folder / "may.pdf").write_bytes(pdf)
            assert app.start(program, "--read", folder) == "true"
            assert server.letters.pop().files() == {"may.pdf": ("application/pdf", pdf)}
            app.start(program, error="KS_GRANT")
            if os.name != "nt":
                (folder / "may.pdf").unlink()
                (folder / "may.pdf").symlink_to(app.config)
                app.start(program, "--read", folder, error="KS_")
                (folder / "may.pdf").unlink()
        assert not server.letters


def settings(app):
    """The provider does not start with a setting that would send a password or a letter in the open."""
    def starts(mailer, **mail):
        one(app, mailer, **mail)
        return subprocess.run([app.service], input=b"", capture_output=True, timeout=30).returncode == 0

    inbox = {"transport": "smtp", "host": "127.0.0.1", "encryption": "none"}
    away = {"transport": "smtp", "host": "mail.books.test", "user": USER, "password": "x"}
    assert starts(inbox) and starts(away) and starts(dict(away, encryption="none", plain=True))
    for host in ("localhost", "mailpit", "192.0.2.1", "mail.books.test"):
        assert not starts(dict(inbox, host=host)), host
    assert not starts(dict(away, encryption="none")) and not starts(dict(away, plain=True))
    assert not starts(dict(away, passwordFile=str(app.private / "smtp.key"))) and not starts(dict(away, password=None))
    assert not starts(inbox, default="other") and not starts(inbox, allowFrom=["nobody"])
    app.configure({"mail": {"default": "shop", "mailers": {"shop": inbox}}})
    assert subprocess.run([app.service], input=b"", capture_output=True, timeout=30).returncode, "no sender"
    if os.name == "nt":
        return
    named = {key: value for key, value in away.items() if key != "password"}
    key = app.private / "smtp.key"
    assert starts(dict(named, passwordFile=str(key)))
    key.chmod(0o644)
    assert not starts(dict(named, passwordFile=str(key)))
    key.chmod(0o600)
    link = app.private / "link.key"
    link.symlink_to(key)
    assert not starts(dict(named, passwordFile=str(link)))
    private(app.private / "large.key", "x" * 20000)
    assert not starts(dict(named, passwordFile=str(app.private / "large.key")))
    # The provider gets no variable of the host.
    assert not starts(dict(named, passwordEnv="SMTP_PASSWORD"))


def exercise(cli, provider, root):
    # Each group has an application of its own, which it configures again and
    # again, so their waits for slow servers overlap.
    def send(number):
        app = Application(cli, provider, root / f"send-{number}")
        folder = root / f"certificates-{number}"
        folder.mkdir()
        program = list(app.programs("send", SEND))[number]
        servers(app, folder, program)
        sendgrid(app, program)

    def dripped(number):
        app = Application(cli, provider, root / f"slow-{number}")
        folder = root / f"drip-{number}"
        folder.mkdir()
        tls = certificates(folder)[0]
        private(app.private / "ca.pem", (folder / "ca.pem").read_text(encoding="utf-8"))
        slow(app, tls, list(app.programs("slow", SLOW))[number])

    with ThreadPoolExecutor(6) as pool:
        running = [pool.submit(send, 0), pool.submit(send, 1), pool.submit(dripped, 0), pool.submit(dripped, 1),
                   pool.submit(queued, cli, provider, root), pool.submit(attached, cli, provider, root)]
        for each in running:
            each.result()
    app = Application(cli, provider, root / "settings")
    (app.private / "smtp.key").write_text("x\n", encoding="utf-8")
    (app.private / "smtp.key").chmod(0o600)
    settings(app)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        exercise(args.kscript.resolve(strict=True), args.provider.resolve(strict=True), Path(directory).resolve())
    print("Mail over plain loopback, STARTTLS, TLS, SendGrid and a queue passed on the VM and standalone")
