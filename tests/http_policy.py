"""Run with python3 -B tests/http_policy.py /path/to/kscript. Loopback only.

Checks response headers, typed cookies, declared redirect origins and explicit
failure bodies on the locked VM and a standalone build.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from web import HOST, SOURCE, listening, send


FIXTURE = Path(__file__).resolve().parent / "fixtures/routes/http-policy.test.kscript"
POLICY = {
    "contentSecurityPolicy": ["default-src 'self'"],
    "cacheControl": ["public, max-age=60"],
    "referrerPolicy": ["strict-origin-when-cross-origin"],
    "openerPolicy": ["same-origin-allow-popups"],
    "permissionsPolicy": ["camera=(self)"],
    "cookieDomains": ["outcoded.test"],
    "redirectOrigins": ["https://git.outcoded.test", "https://outcoded.test:8443"],
    "sessionSameSite": ["Strict"],
}
BAD_HEADERS = ("cors", "server", "refresh", "sniff", "letters", "empty", "cookie", "length", "encoding", "connection", "type", "frame", "location", "crlf", "lf",
               "nul", "name", "oversize", "csp", "cache", "referrer", "opener", "permissions", "wrong-key",
               "challenge-status", "challenge", "duplicate")
BAD_COOKIES = ("name", "reserved", "reserved-case", "value", "crlf", "domain", "subdomain", "host-domain", "twice", "many",
               "none-sign-in", "path", "path-attribute", "path-host")
BAD_SESSIONS = ("none", "lower", "upper", "missing", "twice", "crlf", "space")
BAD_REDIRECTS = ("host", "suffix", "userinfo", "port", "query", "crlf", "http", "relative")


def get(address, path, denied=False):
    raw = send(address, b"GET " + path.encode() + b" HTTP/1.1\r\n" + HOST + b"\r\n", denied=denied)
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    status = int(lines[0].split()[1]) if len(lines[0].split()) > 1 else None
    fields = [line.split(b": ", 1) for line in lines[1:]]
    return status, [(name.decode().lower(), value.decode()) for name, value in fields], body


def one(fields, name):
    values = [value for key, value in fields if key == name]
    assert len(values) == 1, (name, fields)
    return values[0]


def none(fields, *names):
    assert not [key for key, _ in fields if key in names], fields


def rejected(address, path):
    """A refused reply is a bare server error or a closed connection."""
    status, fields, body = get(address, path, denied=True)
    assert status in (None, 500), (path, status, fields)
    none(fields, "set-cookie", "x-injected", "location")
    assert b"evil" not in body and b"Injected" not in body, (path, body)


def sites(address):
    """The SameSite of each cookie the sign-in route sends."""
    status, fields, _ = get(address, "/sign-in")
    assert status == 200
    found = {}
    for key, value in fields:
        if key == "set-cookie":
            first, *attributes = value.split("; ")
            found[first.partition("=")[0]] = [a for a in attributes if a.startswith("SameSite=")]
    return found


def exercise(command, cwd):
    with listening(command, cwd) as (server, address):
        status, fields, _ = get(address, "/")
        assert status == 200
        assert one(fields, "cache-control") == "no-store"
        assert one(fields, "referrer-policy") == "same-origin"
        assert one(fields, "cross-origin-opener-policy") == "same-origin"
        assert one(fields, "content-security-policy").startswith("default-src 'none'")
        none(fields, "set-cookie", "retry-after")

        status, _, body = get(address, "/account")
        assert status == 200 and json.loads(body) == {"name": "ann"}, (status, body)

        status, fields, _ = get(address, "/policies")
        assert status == 200
        for name, key in (("content-security-policy", "contentSecurityPolicy"), ("cache-control", "cacheControl"),
                          ("referrer-policy", "referrerPolicy"), ("cross-origin-opener-policy", "openerPolicy"),
                          ("permissions-policy", "permissionsPolicy")):
            assert one(fields, name) == POLICY[key][0], fields
        assert one(fields, "x-frame-options") == "DENY"
        status, fields, _ = get(address, "/strict")
        assert status == 200 and one(fields, "content-security-policy") == "default-src 'none'"

        status, fields, _ = get(address, "/limits")
        assert status == 429
        assert [one(fields, n) for n in ("retry-after", "ratelimit-limit", "ratelimit-remaining",
                                         "ratelimit-reset", "ratelimit-policy")] == ["30", "10", "0", "30", "10;w=60"]
        status, fields, _ = get(address, "/login")
        assert status == 401 and one(fields, "www-authenticate") == 'Bearer realm="api"'

        status, fields, _ = get(address, "/cookies")
        assert status == 200
        sent = {}
        for key, value in fields:
            if key == "set-cookie":
                first, *attributes = value.split("; ")
                name, _, text = first.partition("=")
                sent[name] = (text, set(attributes))
        assert sent == {
            "__Host-kscript": ("a" * 64, {"Path=/", "Max-Age=60", "Secure", "HttpOnly", "SameSite=Strict"}),
            "theme": ("dark", {"Path=/", "Max-Age=31536000", "Secure", "SameSite=Lax"}),
            "visitor": ("v1", {"Path=/", "Max-Age=0", "Secure", "HttpOnly", "SameSite=Strict",
                               "Domain=outcoded.test"}),
        }, sent
        assert sites(address) == {"__Host-kscript": ["SameSite=Strict"], "__Host-oidc-session": ["SameSite=Strict"],
                                  "__Host-oidc-login": ["SameSite=Lax"]}
        for kind in BAD_SESSIONS:
            rejected(address, "/session/" + kind)
        status, fields, _ = get(address, "/redirect-cookies")
        assert status == 303 and one(fields, "location") == "/" and one(fields, "set-cookie").startswith("theme=dark")

        for kind in BAD_HEADERS:
            rejected(address, "/header/" + kind)
        for kind in BAD_COOKIES:
            rejected(address, "/cookie/" + kind)
        status, fields, _ = get(address, "/cookie-text")
        assert status == 200 and one(fields, "set-cookie").startswith("a=1%3B%20Domain=evil.test%2C%20%C3%A9; Path=/;")
        rejected(address, "/age")
        rejected(address, "/cached-cookie")
        rejected(address, "/cached-session")

        status, fields, body = get(address, "/unavailable")
        assert status == 503 and json.loads(body) == {"error": "busy"}
        assert one(fields, "retry-after") == "5" and one(fields, "content-type") == "application/json"
        assert one(fields, "cache-control") == "no-store"
        status, fields, body = get(address, "/broken")
        assert status == 500 and json.loads(body) == {"error": "down"}
        none(fields, "retry-after")
        for path, code in (("/hidden", 503), ("/masked", 500), ("/thrown", 500)):
            status, fields, body = get(address, path)
            assert status == code and b"secret" not in body and b"{" not in body, (path, status, body)
            assert one(fields, "content-type").startswith("text/plain")
            assert one(fields, "cache-control") == "no-store"
            assert one(fields, "content-security-policy") == "default-src 'none'"
            none(fields, "set-cookie")
        assert one(get(address, "/masked")[1], "retry-after") == "7"
        rejected(address, "/crash")
        status, fields, _ = get(address, "/failed-cookies")
        assert status == 503
        none(fields, "set-cookie")
        rejected(address, "/exposed")

        status, fields, _ = get(address, "/away")
        assert status == 303 and one(fields, "location") == "https://git.outcoded.test/orimovo?tab=a"
        status, fields, _ = get(address, "/away-port")
        assert status == 303 and one(fields, "location") == "https://outcoded.test:8443"
        for kind in BAD_REDIRECTS:
            rejected(address, "/elsewhere/" + kind)
        assert server.poll() is None


def run(kscript, root):
    app = root / "app"
    deps = {}
    for slug in ("routes", "http", "middleware", "policy", "router", "web", "query", "json", "component", "view", "html"):
        shutil.copytree(SOURCE / ("kscript-" + slug), app / ("kscript-" + slug))
        deps["kscript/" + slug] = {"path": "kscript-" + slug}
    deps["kscript/routes"]["listen"] = True
    entry = app / "main.test.kscript"
    shutil.copyfile(FIXTURE, entry)
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def manifest(policy):
        data = {"schemaVersion": 1, "dependencies": deps}
        if policy is not None:
            data["http"] = policy
        (app / "kscript.json").write_text(json.dumps(data), encoding="utf-8")

    def cli(action, *args, error=None):
        flags = [] if action == "lock" else ["--locked"]
        result = subprocess.run([kscript, action, entry.name, *args, *flags], cwd=app,
                                capture_output=True, timeout=180)
        assert (result.returncode == 0) == (error is None), result
        doc = json.loads(result.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, doc

    manifest(POLICY)
    cli("lock")
    cli("check")
    exe = root / ("site.exe" if os.name == "nt" else "site")
    cli("build", "--out", exe)
    exercise([kscript, "serve", entry.name, "--port", "0", "--locked"], app)
    exercise([exe, "--serve", "--listen", "127.0.0.1:0"], root)
    print("Verified headers, cookies, redirects and failures on the VM and standalone", flush=True)

    # Without the manifest entries every loosening value and origin is refused.
    manifest(None)
    cli("lock")
    with listening([kscript, "serve", entry.name, "--port", "0", "--locked"], app) as (_, address):
        for path in ("/policies", "/cookies", "/away", "/away-port"):
            rejected(address, path)
        assert get(address, "/strict")[0] == 200
        assert set(map(tuple, sites(address).values())) == {("SameSite=Lax",)}
    print("Verified undeclared policy is refused", flush=True)

    for value in (["None"], ["lax"], ["Lax\r\nX-Injected: 1"], ["Lax", "Strict"], "Strict"):
        manifest({"sessionSameSite": value})
        cli("lock", error="KS_MANIFEST")
    manifest(None)

    # A widened policy needs a new lock under --locked.
    cli("lock")
    manifest(POLICY)
    cli("check", error="KS_LOCK_DRIFT")

    # A dependency cannot declare policy, or read it through the raw primitive.
    library = app / "kscript-web" / "kscript.json"
    original = library.read_text(encoding="utf-8")
    data = json.loads(original)
    data["http"] = {"redirectOrigins": ["https://evil.test"]}
    library.write_text(json.dumps(data), encoding="utf-8")
    cli("lock", error="KS_MANIFEST")
    library.write_text(original, encoding="utf-8")
    source = app / "kscript-web" / "src" / "index.kscript"
    original = source.read_text(encoding="utf-8")
    source.write_text(original + "\nfn widen(): string => hostPolicy()\n", encoding="utf-8")
    cli("lock", error="KS_CALL")
    source.write_text(original, encoding="utf-8")
    print("Verified a dependency cannot widen the policy", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory(prefix="kscript-http-policy-") as temporary:
        run(str(parser.parse_args().kscript.resolve()), Path(temporary).resolve())
