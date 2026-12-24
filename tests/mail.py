"""Run with python3 -B tests/mail.py /path/to/kscript /path/to/kscript-services."""
import argparse
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import threading


LIBS = Path(__file__).resolve().parents[1] / "libraries"
SUFFIX = ".exe" if os.name == "nt" else ""
BASE = '''import "kscript/mail" as mail
let from: email = "sender@example.test"
let to: email = "reader@example.test"
let note = mail.compose(from, to, "Receipt", "Tea")
'''
INVALID = [
    r'mail.compose(from, to, "Hi\r\nBcc: hidden@example.test", "Tea")',
    r'mail.compose(from, to, "Hi\u0000there", "Tea")',
    r'mail.compose(from, to, "Hi\u2028there", "Tea")',
    'mail.compose(from, to, " ", "Tea")',
    'mail.compose(from, to, "a"->repeat(257), "Tea")',
    'mail.compose(from, to, "Subject", " ")',
    'mail.compose(from, to, "Subject", "a"->repeat(65536), html: "x")',
    r'mail.compose(from, to, "Subject", "Tea\u0000")',
    r'mail.record(mail.fake(), note->set("subject", "Hi\nBcc: hidden@example.test"))',
    'mail.payload(mail.compose(from, to, "Subject", "a"->repeat(8192)))',
    'mail.restore("unknown")',
    'mail.restore(note->payload()->replace("mail-v1", "mail-v2"))',
    r'mail.restore(note->payload() + "\n" + note->payload())',
    r'mail.restore(note->payload()->replace("Receipt", "\"Hi\r\nBcc: hidden@example.test\""))',
    r'note->send("bad\r\nX-Field: yes")',
    'note->send("")',
    'note->attach("../may.pdf", "a"->toBytes())',
    r'note->attach("may.pdf\r\nX: y", "a"->toBytes())',
    r'note->attach("may\u202efdp.exe", "a"->toBytes())',
    r'note->attach("a\".pdf", "a"->toBytes())',
    'note->attach(".profile", "a"->toBytes())',
    'note->attach(" ", "a"->toBytes())',
    'note->attach("a"->repeat(129), "a"->toBytes())',
    'note->attach("a.txt", "a"->repeat(716801)->toBytes())',
    'note->attach("a.txt", "a"->repeat(400000)->toBytes())->attach("b.txt", "a"->repeat(400000)->toBytes())',
    'note->send("test", "https://api.sendgrid.com@other.invalid")',
    'note->send("test", "http://127.0.0.1:80/path")',
]


class Receiver(BaseHTTPRequestHandler):
    timeout = 3
    seen = set()

    def log_message(self, *_):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        auth = self.headers.get("Authorization") == "Bearer " + self.server.key
        assert self.server.key.encode() not in raw
        message = json.loads(raw)
        self.server.received.append((self.path, self.headers["Content-Type"], auth, message))
        status = {"Status 400": 400, "Status 200": 200, "Status 302": 302, "Busy": 503}.get(message["subject"], 202)
        # A server that is down for one attempt only.
        if message["subject"] == "Recovers" and "Recovers" not in self.seen:
            status = 503
        self.seen.add(message["subject"])
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/never")
        # Make accidental exposure in either headers or response bodies detectable.
        self.send_header("X-Trace", self.server.key)
        self.end_headers()
        self.wfile.write(self.server.key.encode())


def verify(received):
    assert len(received) == 4
    for index, (path, content_type, authorized, message) in enumerate(received):
        assert path == "/v3/mail/send" and content_type == "application/json" and authorized
        expected = {"personalizations": [{"to": [{"email": "reader@example.test"}]}],
                    "from": {"email": "billing@example.test"}}
        if index == 0:
            expected.update(subject='Receipt "雪" \\ {assert(false)}', reply_to={"email": "help@example.test"},
                            content=[{"type": "text/plain", "value": "Tea,\r\nCoffee\t2"},
                                     {"type": "text/html", "value": '<p title="Tea">雪</p>'}])
        else:
            expected.update(subject=["Status 400", "Status 200", "Status 302"][index - 1],
                            content=[{"type": "text/plain", "value": "Body"}])
        assert message == expected


def exercise(root, cli, provider, server):
    app = root / "app"
    app.mkdir()
    private = root / "private"
    private.mkdir()
    (private / "mail.key").write_text(server.key, encoding="utf-8")
    service = root / ("kscript-services" + SUFFIX)
    shutil.copy2(provider, service)
    config = root / "kscript-services.json"
    config.touch(mode=0o600)
    origin = f"http://127.0.0.1:{server.server_port}"
    config.write_text(json.dumps({"jobs": str(root / "queue.db"), "origins": [origin]}), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def run(*args, error=None):
        proc = subprocess.run(args, cwd=app, env=env, capture_output=True, timeout=120)
        assert server.key.encode() not in proc.stdout + proc.stderr
        if error:
            assert proc.returncode and error.encode() in proc.stdout + proc.stderr, proc
        else:
            assert proc.returncode == 0, proc
        return proc.stdout.decode("utf-8")

    manifest = app / "kscript.json"
    entry = app / "main.test.kscript"
    readme = (LIBS / "kscript-mail/README.md").read_text(encoding="utf-8")
    data = json.loads(readme.split("```json\n")[1].split("\n```")[0])
    deps = data["dependencies"]
    for dep in deps.values():
        shutil.copytree(LIBS / dep["path"], app / dep["path"])
    example = readme.split("```kscript\n")[1].split("\n```")[0]
    entry.write_text(example, encoding="utf-8")
    for name in ("kscript/mail", "kscript/client"):
        del deps[name]["service"]
        manifest.write_text(json.dumps(data), encoding="utf-8")
        run(cli, "lock", entry.name, error="KS_GRANT")
        deps[name]["service"] = True
    manifest.write_text(json.dumps(data), encoding="utf-8")

    def programs(name, source):
        entry.write_text(source, encoding="utf-8")
        run(cli, "lock", entry.name)
        run(cli, "check", entry.name, "--locked")
        exe = app / (name + SUFFIX)
        run(cli, "build", entry.name, "--out", exe, "--locked")
        return [([cli, "run", entry.name], ["--locked"]), ([exe], [])]

    for cmd, flags in programs("fake", example):
        run(*cmd, *flags)
    for index, expression in enumerate(INVALID):
        for cmd, flags in programs(f"bad{index}", BASE + "echo " + expression):
            run(*cmd, *flags, error="KS_THROW")
    entry.write_text(BASE + r'echo mail.compose(from, "jo@example.test\r\nBcc: a@b.test", "Hi", "Tea")',
                     encoding="utf-8")
    run(cli, "check", entry.name, "--locked", error="KS_EMAIL")
    assert not server.received and not (root / "queue.db").exists()

    for name in ("io", "queue"):
        dep = deps["kscript/" + name] = {"path": "kscript-" + name}
        shutil.copytree(LIBS / dep["path"], app / dep["path"])
    deps["kscript/queue"]["service"] = True
    manifest.write_text(json.dumps(data), encoding="utf-8")
    source = Path(__file__).with_name("mail-send.test.kscript").read_text(encoding="utf-8")
    for cmd, flags in programs("submit", source.replace("TEST_PORT", str(server.server_port))):
        run(*cmd, "--read", private, *flags, error="KS_GRANT")
        run(*cmd, "--service", service, *flags, error="KS_GRANT")
        assert not server.received
        output = run(*cmd, "--service", service, "--read", private, *flags)
        assert (json.loads(output)["result"]["output"] if flags else output.strip()) == "checked"
        verify(server.received)
        server.received.clear()

    # Files go as they are, and only those that the mail names.
    invoice, large = b"%PDF-1.7\n\x00\xff", secrets.token_bytes(1 << 20)
    (private / "invoice.pdf").write_bytes(invoice)
    (private / "large.bin").write_bytes(large)
    source = Path(__file__).with_name("mail-files.test.kscript").read_text(encoding="utf-8")
    for cmd, flags in programs("files", source.replace("TEST_PORT", str(server.server_port))):
        run(*cmd, "--service", service, "--read", private, *flags)
        first, second = [message for _, _, _, message in server.received]
        assert [(file["filename"], file["type"], file["disposition"], base64.b64decode(file["content"], validate=True)) for file in first["attachments"]] == [
            ("Rechnung März 1.PDF", "application/pdf", "attachment", invoice),
            ("a.unknown", "application/octet-stream", "attachment", b"\x89PNG\r\n\x1a\n\x00\xff")]
        assert first["content"] == [{"type": "text/plain", "value": "Hi Ann"}] and first["subject"] == "Invoice 7"
        assert base64.b64decode(second["attachments"][0]["content"]) == large[:716_800] and len(second["content"][0]["value"]) == 20_000
        server.received.clear()

    # Mail through a queue: tried again, given up with a reason, and run again by an operator.
    source = Path(__file__).with_name("mail-queue.test.kscript").read_text(encoding="utf-8")
    for index, (cmd, flags) in enumerate(programs("queued", source.replace("TEST_PORT", str(server.server_port)))):
        store = root / f"background{index}.db"
        config.write_text(json.dumps({"jobs": str(store), "origins": [origin]}), encoding="utf-8")
        Receiver.seen.clear()
        run(*cmd, "--read", private, *flags, error="KS_GRANT")
        assert not server.received and not store.exists()
        run(*cmd, "--service", service, "--read", private, *flags)
        subjects = [message["subject"] for _, _, authorized, message in server.received if authorized]
        assert subjects == ["Recovers", "Recovers", "Busy", "Busy", "Busy", "Busy", "Large", "Once"], subjects
        assert len(server.received[6][3]["content"][1]["value"]) == 20000
        assert server.key.encode() not in b"".join(part.read_bytes() for part in root.glob(store.name + "*"))
        server.received.clear()
    print(f"Mail fake, files, queue, private HTTP receiver, grants and {len(INVALID)} invalid inputs passed on VM and standalone.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Receiver) as server:
        server.key = secrets.token_urlsafe(32)
        server.received = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            exercise(Path(tmp).resolve(), args.kscript.resolve(strict=True), args.provider.resolve(strict=True), server)
        finally:
            server.shutdown()
            thread.join()
