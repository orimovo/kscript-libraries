"""Makes the identity file that upgrades are tested with, using a released provider.

    python3 -B tests/fixtures/identity/make.py KSCRIPT_SERVICES VERSION

It drives the provider over its own frames, so the file is what an operator has. Two
made-up accounts, a bearer login, a signed-in browser, a guest and an unused reset code.
rc16.sqlite came from kscript-services 0.1.0-rc.16, built from the tag catalog/503.1.
"""
import json
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile

# PASSWORD in tests/accounts_service.rs, which reads the file.
PASSWORD = "fixture passphrase only"


def main(provider, version):
    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        for name in ("provider", "outbox"):
            (root / name).mkdir(mode=0o700)
        exe = shutil.copy2(provider, root / "provider/kscript-services")
        store = root / "identity.sqlite"
        config = root / "provider/kscript-services.json"
        config.touch(mode=0o600)
        config.write_text(json.dumps({"identity": str(store), "recoveryOutbox": str(root / "outbox")}))
        with subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            def call(*fields):
                body = b"".join(struct.pack("<I", len(f.encode())) + f.encode() for f in fields)
                process.stdin.write(struct.pack("<I", len(body)) + body)
                process.stdin.flush()
                data = process.stdout.read(struct.unpack("<I", process.stdout.read(4))[0])
                values = []
                while data:
                    size = struct.unpack("<I", data[:4])[0]
                    values.append(data[4:4 + size].decode())
                    data = data[4 + size:]
                assert values[0] == "", (fields[0], values)
                return values[1:]

            jo = call("auth.register", "Jo@example.test", PASSWORD)
            alex = call("auth.register", "alex@example.test", PASSWORD)
            bearer = call("auth.login", "jo@example.test", PASSWORD, "2592000")[1]
            guest = call("auth.beginBrowser")
            browser = call("auth.browserLogin", guest[0], guest[2], "jo@example.test", PASSWORD, "2592000")[0]
            guest = call("auth.beginBrowser")
            call("auth.requestRecovery", guest[0], guest[2], "alex@example.test")
            process.stdin.close()
        message, = (root / "outbox").glob("ks-reset-*.json")
        code = json.loads(message.read_text())["code"]
        # A clean copy without the write-ahead log.
        sqlite3.connect(store).execute("PRAGMA wal_checkpoint(TRUNCATE)")
        shutil.copyfile(store, here / f"{version}.sqlite")
    known = {"jo": jo, "alex": alex, "bearer": bearer, "browser": browser,
             "guest": guest[0], "reset": code}
    (here / f"{version}.json").write_text(json.dumps(known, indent=2) + "\n", encoding="utf-8")


main(Path(sys.argv[1]), sys.argv[2])
