"""Hashes, sealed values and ES256 and RS256 keys on the locked VM and standalone.

With `openssl` on the PATH it also checks that both sides read each other's keys,
signatures and certificate requests.
"""

import argparse
import base64
import json
import time
import hmac
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
SCRIPT = Path(__file__).with_suffix(".test.kscript").read_text(encoding="utf-8")


def quoted(pem):
    """A PEM as a settings file holds it, on one line."""
    return "'" + pem.strip().replace("\n", "\\n") + "'"


def check(kscript, service, root):
    app = root / "app"
    app.mkdir()
    provider = root / "provider"
    provider.mkdir(mode=0o700)
    binary = Path(shutil.copy2(service, provider / service.name))
    config = provider / "kscript-services.json"
    config.write_text('{"crypto":true}', encoding="utf-8")
    config.chmod(0o600)
    for name in ("service", "crypto"):
        shutil.copytree(LIBRARIES / ("kscript-" + name), app / ("kscript-" + name))
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
        "kscript/service": {"path": "kscript-service"},
        "kscript/crypto": {"path": "kscript-crypto", "service": True}}}), encoding="utf-8")
    source = app / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(root / "config"))

    def run(*args):
        proc = subprocess.run(args, cwd=app, capture_output=True, env=env, timeout=120)
        assert proc.returncode == 0, proc
        return proc.stdout.decode()

    def script(text):
        source.write_text(text, encoding="utf-8", newline="\n")
        run(kscript, "lock", source.name)
        result = run(kscript, "run", source.name, "--service", binary, "--locked")
        return json.loads(result)["result"]["output"]

    assert script(SCRIPT) == "crypto passed"
    executable = app / ("crypto.exe" if os.name == "nt" else "crypto")
    run(kscript, "build", source.name, "--out", executable, "--locked")
    assert run(executable, "--service", binary) == "crypto passed\n"

    # An error that nobody catches shows no key and no sealed value.
    marker = "SYNTHETICKEYMATERIAL"
    held = base64.urlsafe_b64encode(marker.encode().ljust(32, b"A")).decode().rstrip("=")
    for call in (f'crypto.decrypt("{held}", "v1.AAAA")',
                 f'crypto.decrypt(["{held}", "{marker}"], "v1.AAAA")',
                 f'crypto.encrypt("{marker}", "text")',
                 f'crypto.sign("{marker}", "text")'):
        source.write_text(f'import "kscript/crypto" as crypto\necho {call}\n', encoding="utf-8")
        run(kscript, "lock", source.name)
        proc = subprocess.run([kscript, "run", source.name, "--service", binary, "--locked"],
                              cwd=app, capture_output=True, env=env, timeout=120)
        said = proc.stdout + proc.stderr
        assert proc.returncode != 0 and marker.encode() not in said and held.encode() not in said, proc

    openssl = shutil.which("openssl")
    if openssl is None:
        return "openssl is not here, so no keys were exchanged with it"

    def ssl(*args):
        proc = subprocess.run([openssl, *args], cwd=app, capture_output=True, timeout=60)
        assert proc.returncode == 0, proc
        return proc.stdout

    message = "header.claims"
    (app / "message").write_text(message, encoding="utf-8", newline="\n")
    # RSA as PKCS #8, and the two shapes of an EC key that openssl writes.
    ssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", "rsa.pem")
    ssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", "ec.pem")
    for name in ("rsa", "ec"):
        private = (app / f"{name}.pem").read_text(encoding="utf-8")
        ssl("pkey", "-in", f"{name}.pem", "-pubout", "-out", f"{name}.pub")
        public = (app / f"{name}.pub").read_text(encoding="utf-8")
        text = ('import "kscript/crypto" as crypto\n'
                f"let private = {quoted(private)}\n"
                f"let public = {quoted(public)}\n"
                "assert(crypto.thumbprint(crypto.publicKey(private)) == crypto.thumbprint(public))\n")
        if name == "rsa":
            ssl("dgst", "-sha256", "-sign", "rsa.pem", "-out", "signature", "message")
            given = base64.urlsafe_b64encode((app / "signature").read_bytes()).decode().rstrip("=")
            text += f'assert(crypto.verify(public, "{message}", "{given}"))\n'
        text += f'echo crypto.sign(private, "{message}")\n'
        text += 'echo crypto.certificateRequest(private, ["shop.example", "www.shop.example"])\n'
        text += "echo crypto.thumbprint(public)\n"
        output = script(text).split("\n")
        signature, request = output[0], "\n".join(output[1:-1]).strip() + "\n"
        signature = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        if name == "ec":
            signature = der(signature)
        (app / "signature").write_bytes(signature)
        ssl("dgst", "-sha256", "-verify", f"{name}.pub", "-signature", "signature", "message")
        (app / "request.pem").write_text(request, encoding="utf-8", newline="\n")
        ssl("req", "-in", "request.pem", "-noout", "-verify")
        shown = ssl("req", "-in", "request.pem", "-noout", "-text")
        assert b"DNS:shop.example, DNS:www.shop.example" in shown, shown
    tokens(script, ssl, app)
    # Keys of other kinds and signatures of other people.
    ssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:1024", "-out", "short.pem")
    ssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", "other.pem")
    ssl("ecparam", "-name", "secp384r1", "-genkey", "-noout", "-out", "p384.pem")
    ssl("genpkey", "-algorithm", "ED25519", "-out", "ed.pem")
    text = 'import "kscript/crypto" as crypto\n'
    for name in ("short", "p384", "ed"):
        ssl("pkey", "-in", f"{name}.pem", "-pubout", "-out", f"{name}.pub")
        private = quoted((app / f"{name}.pem").read_text(encoding="utf-8"))
        public = quoted((app / f"{name}.pub").read_text(encoding="utf-8"))
        for number, call in enumerate((f"crypto.sign({private}, 'm')", f"crypto.publicKey({private})",
                                       f"crypto.jwk({public})", f"crypto.verify({public}, 'm', 'AAAA')",
                                       f"crypto.certificateRequest({private}, ['a.test'])")):
            text += (f'let {name}{number} = "{{{call}}}" catch CryptoService => "refused"\n'
                     f'assert({name}{number} == "refused")\n')
    ssl("pkey", "-in", "other.pem", "-pubout", "-out", "other.pub")
    ssl("dgst", "-sha256", "-sign", "rsa.pem", "-out", "signature", "message")
    signature = (app / "signature").read_bytes()
    changed = signature[:-1] + bytes([signature[-1] ^ 1])
    keys = {name: quoted((app / f"{name}.pub").read_text(encoding="utf-8"))
            for name in ("rsa", "other", "ec")}
    for number, (key, given, message_) in enumerate((
            ("other", signature, message), ("ec", signature, message), ("rsa", changed, message),
            ("rsa", signature, message + " "), ("rsa", signature[:-1], message),
            ("rsa", signature + b"\0", message), ("rsa", b"", message))):
        encoded = base64.urlsafe_b64encode(given).decode().rstrip("=")
        text += f'assert(not crypto.verify({keys[key]}, "{message_}", "{encoded}"))\n'
    text += 'echo "refused"\n'
    assert script(text) == "refused"
    return "keys, signatures and certificate requests agree with openssl"


def url(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def token(claims, sign, **header):
    signed = url(json.dumps(header).encode()) + "." + url(json.dumps(claims).encode())
    return signed + "." + sign(signed.encode())


def hs256(secret):
    return lambda signed: url(hmac.new(secret.encode(), signed, hashlib.sha256).digest())


def tokens(script, ssl, app):
    """`readJwt` on tokens that Python and openssl signed."""
    secret, now = "a-shared-secret-of-enough-length!", int(time.time())
    public = (app / "rsa.pub").read_text(encoding="utf-8")
    ec = (app / "ec.pub").read_text(encoding="utf-8")

    def by_rsa(signed):
        (app / "signed").write_bytes(signed)
        ssl("dgst", "-sha256", "-sign", "rsa.pem", "-out", "signature", "signed")
        return url((app / "signature").read_bytes())

    claims = {"sub": "a1", "iss": "https://id.test", "aud": ["shop", "other"], "exp": now + 600}
    good = token(claims, hs256(secret), alg="HS256", typ="JWT")
    head, body, mac = good.split(".")
    rsa = token(claims, by_rsa, alg="RS256")
    refused = [
        head + "." + url(json.dumps({**claims, "sub": "a2"}).encode()) + "." + mac,
        head + "." + body + "." + url(b"0" * 32),
        head + "." + body + ".", good + "=", good + ".x", head + "." + body, "", "a.b.c",
        token(claims, lambda signed: "", alg="none"),
        token(claims, hs256(secret), alg="HS512"),
        token(claims, hs256(secret), alg="HS256", crit=["x"]),
        token(claims, hs256(secret + "x"), alg="HS256"),
        token({**claims, "exp": now - 600}, hs256(secret), alg="HS256"),
        token({**claims, "exp": str(now + 600)}, hs256(secret), alg="HS256"),
        token({**claims, "nbf": now + 600}, hs256(secret), alg="HS256"),
        token([1], hs256(secret), alg="HS256"),
        token({**claims, "pad": "p" * 9000}, hs256(secret), alg="HS256"),
    ]
    text = 'import "kscript/crypto" as crypto\n'
    text += f'let secret = "{secret}"\nlet public = {quoted(public)}\nlet ec = {quoted(ec)}\n'
    text += ('fn read(token: string, key: string, how: crypto.JwtAlgorithm = crypto.JwtAlgorithm.hs256): crypto.Jwt? => '
             'crypto.readJwt(token, key, how)\n'
             'fn who(found: crypto.Jwt?): string => "{(found?.claims ?? {})->get("sub", "")}"\n'
             f'let found = read("{good}", secret)\n'
             f'assert(who(found) == "a1" and found?.expiresAt == {now + 600} and found?.expired == false)\n'
             f'assert(crypto.readJwt("{good}", secret, crypto.JwtAlgorithm.hs256, issuer: "https://id.test", audience: "other") != null)\n'
             f'assert(crypto.readJwt("{good}", secret, crypto.JwtAlgorithm.hs256, issuer: "https://id.test/") == null)\n'
             f'assert(crypto.readJwt("{good}", secret, crypto.JwtAlgorithm.hs256, audience: "sho") == null)\n'
             f'assert(who(read("{rsa}", public, crypto.JwtAlgorithm.rs256)) == "a1")\n'
             # A token signed with the public key as a secret does not pass for RS256.
             f'assert(read("{token(claims, hs256(public), alg="HS256")}", public, crypto.JwtAlgorithm.rs256) == null)\n'
             f'assert(read("{rsa}", secret) == null)\n')
    old = token({"exp": now - 600}, hs256(secret), alg="HS256")
    text += (f'let ended = crypto.readJwt("{old}", secret, crypto.JwtAlgorithm.hs256, allowExpired: true)\n'
             f'assert(ended?.expired == true and ended?.expiresAt == {now - 600})\n'
             f'assert(read("{token({}, hs256(secret), alg="HS256")}", secret)?.expired == false)\n')
    for given in refused:
        text += f'assert(read("{given}", secret) == null)\n'
    # A key that cannot be right stops the program, whatever the token says.
    for number, (key, how) in enumerate((('"short"', "hs256"), ("public", "hs256"), ("ec", "rs256"),
                                         ("public", "es256"), ("secret", "rs256"))):
        text += (f'let wrong{number} = "{{crypto.readJwt("{good}", {key}, crypto.JwtAlgorithm.{how})}}" '
                 f'catch CryptoService => "refused"\nassert(wrong{number} == "refused")\n')
    # And one that the service itself signed with ES256.
    signed = url(b'{"alg":"ES256"}') + "." + url(b'{"sub":"a1"}')
    private = quoted((app / "ec.pem").read_text(encoding="utf-8"))
    text += (f'let made = "{signed}." + crypto.sign({private}, "{signed}")\n'
             'assert(who(read(made, ec, crypto.JwtAlgorithm.es256)) == "a1")\n'
             'echo "tokens"\n')
    assert script(text) == "tokens"


def der(signature):
    """The two numbers of an ES256 signature as openssl reads them."""
    def number(part):
        part = part.lstrip(b"\0") or b"\0"
        part = (b"\0" if part[0] & 0x80 else b"") + part
        return bytes([2, len(part)]) + part
    body = number(signature[:32]) + number(signature[32:])
    return bytes([0x30, len(body)]) + body


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("service", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        said = check(options.kscript.resolve(), options.service.resolve(), Path(tmp).resolve())
    print(f"Hashes, sealed values and keys passed on locked VM and standalone; {said}.")
