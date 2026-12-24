"""Exercise locked auth, crypto and queue packages on the VM and standalone."""

import argparse
import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
SCRIPT = Path(__file__).with_suffix(".test.kscript").read_text(encoding="utf-8")
INVALID = [
    ('auth.login("invalid", "x")', "KS_EMAIL"),
    ("auth.authenticate(42)", "KS_TYPE"),
    ("auth.isSignedIn({})", "KS_FIELD"),
    ("auth.owns(auth.authenticate(null), 1)", "KS_TYPE"),
    ('auth.bearer("ignored")', "KS_PRIVATE"),
    ('auth.accounts("x").key', "KS_PRIVATE"),
    ('auth.accounts("x")->list(limit: 101)', "KS_REFINEMENT"),
    ('auth.browserLogin({status: 200, method: "POST", headers: {}}, "x", "x", "j@x.test", "x", idleSeconds: 299)', "KS_REFINEMENT"),
    ('auth.verified({id: 1, address: "j@x.test", subject: "x"})', "KS_FIELD"),
    ('auth.session({status: 200, method: "GET", headers: {}}, "x").secret', "KS_PRIVATE"),
    ('auth.browser({status: 200, method: "GET", headers: {}}, "x", guestSeconds: 2592001)', "KS_REFINEMENT"),
    ('auth.token("j@x.test", "x", "name", ttlSeconds: 0)', "KS_REFINEMENT"),
    ('queue.reserve("BAD NAME")', "KS_SLUG"),
    ('auth.login("j@x.test", "foo", 0)', "KS_REFINEMENT"),
    ('queue.enqueue("q", "x", maxAttempts: 0)', "KS_REFINEMENT"),
    ('queue.reserve("work", 86401)', "KS_REFINEMENT"),
    ('queue.ack({id: 1})', "KS_FIELD"),
    ('hostService(["auth.user", "x"])', "KS_CALL"),
    ("auth.readUser({})", "KS_PRIVATE"),
    ('crypto.signEd25519("short", "r")', "KS_REFINEMENT"),
    ('crypto.verifyEd25519("short", "r", "x")', "KS_REFINEMENT"),
    ('crypto.verifyEd25519(1, "r", "x")', "KS_TYPE"),
]


def encoding(kscript, root):
    """The hex to base64url step of randomUrlToken against known bytes, without a service."""
    app = root / "encoding"
    for name in ("service", "crypto"):
        shutil.copytree(LIBRARIES / ("kscript-" + name), app / ("kscript-" + name))
    with (app / "kscript-crypto/src/index.kscript").open("a", encoding="utf-8") as package:
        package.write("\nexport fn encoded(hex: string): string => base64Url(hex)\n")
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
        "kscript/service": {"path": "kscript-service"},
        "kscript/crypto": {"path": "kscript-crypto", "service": True}}}), encoding="utf-8")
    source = 'import "kscript/crypto" as crypto\n'
    for raw in (bytes(32), b"\xff" * 32, bytes(range(32)), bytes(range(224, 256)), hashlib.sha256(b"x").digest()):
        text = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
        source += f'assert(crypto.encoded("{raw.hex()}") == "{text}")\n'
    for i, bad in enumerate(("", "a" * 63, "a" * 65, "A" * 64, "g" * 64)):
        source += f'let bad{i} = crypto.encoded("{bad}") catch CryptoService => "refused"\nassert(bad{i} == "refused")\n'
    (app / "main.test.kscript").write_text(source, encoding="utf-8", newline="\n")
    exe = app / ("encoding.exe" if os.name == "nt" else "encoding")
    for command in (["lock"], ["run", "--locked"], ["build", "--out", exe, "--locked"]):
        subprocess.run([kscript, command[0], "main.test.kscript", *command[1:]], cwd=app, check=True,
                       capture_output=True, timeout=120)
    subprocess.run([exe], cwd=app, check=True, capture_output=True, timeout=30)


def check(kscript, service, root):
    app = root / "app"
    app.mkdir()
    provider = root / "provider"
    provider.mkdir(mode=0o700)
    binary = Path(shutil.copy2(service, provider / service.name))
    config = provider / "kscript-services.json"
    deps = {}
    for name in ("service", "http", "auth", "crypto", "queue"):
        package = "kscript-" + name
        shutil.copytree(LIBRARIES / package, app / package)
        entry = {"path": package}
        if name not in ("service", "http"):
            entry["service"] = True
        deps["kscript/" + name] = entry
    manifest = app / "kscript.json"
    manifest.write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    source = app / "main.test.kscript"
    source.write_text(SCRIPT, encoding="utf-8", newline="\n")
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(root / "config"))

    def run(*args):
        p = subprocess.run(args, cwd=app, capture_output=True, env=env, timeout=120)
        assert b"fixture passphrase" not in p.stdout + p.stderr
        if args[0] != kscript or args[1] == "run":
            assert not re.search(rb"[a-f0-9]{64}|\$argon2id\$", p.stdout + p.stderr)
        return p

    def cli(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        proc = run(kscript, command, source.name, *args, *flags)
        assert (proc.returncode == 0) == (error is None), proc
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, doc
        else:
            return doc["result"]

    def configure(backend):
        paths = {name: str(provider / f"{backend}-{name}.db") for name in ("jobs", "identity")}
        config.write_text(json.dumps(dict(paths, crypto=True)), encoding="utf-8")
        config.chmod(0o600)
        return paths

    def inspect(paths):
        with closing(sqlite3.connect(paths["identity"])) as db:
            rows = db.execute("SELECT address,password_hash FROM users ORDER BY id").fetchall()
            assert [row[0] for row in rows] == ["Jo@example.test", "alex@example.test"]
            assert all(row[1].startswith("$argon2id$v=19$m=19456,t=2,p=1$") for row in rows)
            assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
        with closing(sqlite3.connect(paths["jobs"])) as db:
            assert db.execute("SELECT count(*) FROM jobs").fetchone() == (0,)

    cli("lock")
    cli("check")
    executable = app / ("main.exe" if os.name == "nt" else "main")
    cli("build", "--out", executable)
    for flags in ([], ["--exec", binary], ["--service", "relative"]):
        cli("run", *flags, error="KS_GRANT")
        proc = run(executable, *flags)
        assert proc.returncode and proc.stderr.startswith(b"KS_GRANT"), proc
    throttle = {"maxAttempts": 2, "windowSeconds": 120}
    invalid = [None, [2, 120], {}, dict(throttle, maxAttempts=0), dict(throttle, maxAttempts=101),
               dict(throttle, windowSeconds=0), dict(throttle, windowSeconds=3601),
               dict(throttle, maxAttempts="2"), dict(throttle, enabled=False)]
    invalid_settings = [{"identity": str(provider / "invalid.db"), "authThrottle": value}
                        for value in invalid]
    for settings in [{"authThrottle": throttle}, *invalid_settings]:
        config.write_text(json.dumps(settings), encoding="utf-8")
        config.chmod(0o600)
        proc = subprocess.run([binary], input=b"", capture_output=True, timeout=10)
        assert proc.returncode and b"(configuration)" in proc.stderr and not proc.stdout
    assert not list(provider.glob("*.db"))
    vm_paths = configure("vm")
    assert cli("run", "--service", binary)["output"] == "identity passed"
    inspect(vm_paths)
    paths = configure("native")
    proc = run(executable, "--service", binary)
    assert proc.returncode == 0 and proc.stdout == b"identity passed\n", proc
    inspect(paths)

    # Reopen a pre-throttle database. A valid bearer survives migration.
    # An account can reach its limit without locking a second account out.
    source.write_text('''import "kscript/auth" as auth
let password = "fixture passphrase only"
let old = "f"->repeat(64)
assert(auth.user(old)?.address == "Jo@example.test")
assert(auth.login("JO@example.test", "wrong") == null)
assert(auth.login("jo@example.test", "wrong") == null)
assert(auth.login("Jo@example.test", password) == null)
assert(auth.user(old)?.address == "Jo@example.test" and auth.logout(old))
let other = auth.login("alex@example.test", password)
assert(other != null and auth.logout(other?.token ?? ""))
echo "throttled"
''', encoding="utf-8")
    cli("lock")
    limited = app / ("limited.exe" if os.name == "nt" else "limited")
    cli("build", "--out", limited)
    for backend, store in (("vm", vm_paths), ("native", paths)):
        with closing(sqlite3.connect(store["identity"])) as db:
            db.execute("DROP TABLE auth_attempts")
            db.execute("INSERT INTO sessions(digest,user_id,expires_at) SELECT ?, min(id), "
                       "CAST(strftime('%s','now') AS INTEGER)+600 FROM users",
                       (hashlib.sha256(b"f" * 64).hexdigest(),))
            db.commit()
        config.write_text(json.dumps({"identity": store["identity"], "authThrottle": throttle}),
                          encoding="utf-8")
        if backend == "vm":
            assert cli("run", "--service", binary)["output"] == "throttled"
        else:
            proc = run(limited, "--service", binary)
            assert proc.returncode == 0 and proc.stdout == b"throttled\n", proc
        inspect(store)
        with closing(sqlite3.connect(store["identity"])) as db:
            records = db.execute("SELECT digest FROM auth_attempts WHERE expires_at > "
                                 "CAST(strftime('%s','now') AS INTEGER)+90").fetchall()
            assert len(records) == 2 and records[0] == records[1]
            assert re.fullmatch(r"[a-f0-9]{64}", records[0][0])

    # Expiry and provider denial must never grant guest access. Use a digest
    # for a synthetic session in the disposable database instead of sleeping.
    with closing(sqlite3.connect(paths["identity"])) as db:
        db.execute("INSERT INTO sessions(digest,user_id,expires_at) SELECT ?,min(id),0 FROM users",
                   (hashlib.sha256(b"e" * 64).hexdigest(),))
        db.commit()
    source.write_text('import "kscript/auth" as auth\n'
                      'let malformed = auth.authenticate("Bearer " + "x"->repeat(64))\n'
                      'assert(malformed.state == auth.State.invalid)\n'
                      'let header = "Bearer " + "e"->repeat(64)\n'
                      'let who = auth.authenticate(header)\n'
                      'echo "{who.state} {who->isGuest()} {who->isSignedIn()} {auth.signOut(header)}"\n',
                      encoding="utf-8")
    cli("lock")
    assert cli("run", "--service", binary)["output"] == "invalid false false false"
    executable = app / ("expiry.exe" if os.name == "nt" else "expiry")
    cli("build", "--out", executable)
    proc = run(executable, "--service", binary)
    assert proc.returncode == 0 and proc.stdout == b"invalid false false false\n", proc
    config.write_text('{"crypto":true}', encoding="utf-8")
    cli("run", "--service", binary, error="KS_THROW")
    proc = run(executable, "--service", binary)
    assert proc.returncode and proc.stderr.startswith(b"KS_THROW"), proc

    # Configured auth never grants the separate general-purpose crypto API.
    config.write_text(json.dumps({"identity": paths["identity"]}), encoding="utf-8")
    source.write_text('import "kscript/service" as service\n'
                      'let reply = service.call(["crypto.randomToken"])\n'
                      'assert(not reply.ok and reply.code == "denied" and reply.values.length == 0)\n'
                      'echo "denied"\n', encoding="utf-8")
    cli("lock")
    assert cli("run", "--service", binary)["output"] == "denied"
    source.write_text(SCRIPT, encoding="utf-8", newline="\n")
    cli("lock")

    imports = SCRIPT.split("\n\n", 1)[0] + "\n"
    for expression, code in INVALID:
        source.write_text(imports + "echo " + expression + "\n", encoding="utf-8")
        cli("check", error=code)
    source.write_text(SCRIPT, encoding="utf-8", newline="\n")
    # A refused key or seed must not appear in the diagnostic, stdout or stderr.
    # The markers are synthetic and built at run time, as literals fail at compile time.
    marker = "SYNTHETICKEYMATERIAL"
    for call in (f'crypto.verifyEd25519("{marker}"->repeat(3), "r", "x")',
                 f'crypto.signEd25519("{marker}"->repeat(3), "r")',
                 f'crypto.signEd25519("{marker}"->repeat(2) + "AAAA", "r")',
                 f'crypto.verifyEd25519("ssh-ed25519 " + "{marker}"->repeat(3), "r", "x")'):
        source.write_text(imports + "echo " + call + "\n", encoding="utf-8")
        cli("lock")
        proc = run(kscript, "run", source.name, "--service", binary, "--locked")
        assert proc.returncode != 0 and marker.encode() not in proc.stdout + proc.stderr, proc
    source.write_text(SCRIPT, encoding="utf-8", newline="\n")
    cli("lock")

    types = app / "kscript-auth" / "src" / "types.kscript"
    original = types.read_bytes()
    types.write_bytes(original + b"\n// edited after lock\n")
    cli("check", error="KS_LOCK_DRIFT")
    types.write_bytes(original)
    del deps["kscript/auth"]["service"]
    manifest.write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    cli("lock", error="KS_GRANT")

    print(f"Auth, throttling, migration, crypto and queue passed on locked VM and standalone. "
          f"Rejected {len(INVALID)} invalid calls, undeclared grants and changed type declarations.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("service", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        encoding(options.kscript.resolve(strict=True), Path(tmp).resolve())
        check(options.kscript.resolve(strict=True), options.service.resolve(strict=True), Path(tmp).resolve())
