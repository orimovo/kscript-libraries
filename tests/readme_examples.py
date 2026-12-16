"""Check each package README against local sources with a host CLI and kscript-services.

Run with python3 -B tests/readme_examples.py /path/to/kscript /path/to/kscript-services.
JSON is parsed. Shell examples are checked with sh -n and never executed.
Examples requiring an external service, display or executable are checked in
context and must fail without a grant. No external resource is used.
"""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from web import HOST, listening, send, verify
from webstack import SCHEMA


ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = ROOT / "libraries"
# Make a disappeared fence or a new example that needs a fixture visible in CI.
INVENTORY = {
    0: "debug ide lsp mcp service",
    1: "auth backups cache caddy calendar chrome client convert crypto csv desktop fly graph i18n io json kubernetes latex "
       "lets-encrypt mailpit mariadb markdown mask meilisearch mysql nginx postgres redis-provider run "
       "rustfs server service-plan systemd valkey "
       "middleware net orm process query redis router search storage style test web xml",
    2: "ai docker html http mail openapi providers release routes sql",
    4: "live",
    5: "queue",
}
NEEDS_HOST = {
    "ai:2": "user's Ollama server",
    "client:1": "external HTTPS origin",
    "desktop:1": "interactive display",
    "mail:2": "mail submission",
    "net:1": "TCP echo service",
    "openapi:2": "client origin",
    "process:1": "trusted executable",
    "redis:1": "Redis server",
    "release:2": "deployed health endpoint",
}
DELEGATED = set("ai auth client crypto desktop mail orm queue sql".split())


def inventory():
    expected = {name: n for n, names in INVENTORY.items() for name in names.split()}
    found, totals = {}, Counter()
    for package in sorted(LIBRARIES.glob("kscript-*/kscript.json")):
        slug = package.parent.name.removeprefix("kscript-")
        readme = package.parent / "README.md"
        text = readme.read_text(encoding="utf-8") if readme.exists() else ""
        examples = []
        # Graph, mask, LaTeX and HTML literals contain their own triple backticks.
        for _, language, code in re.findall(r"^(`{3,}|~{3,})(\w+)\n(.*?)^\1$", text, re.M | re.S):
            totals[language] += 1
            if language == "json":
                json.loads(code)
            elif language == "kscript":
                examples.append(code)
            else:
                assert language == "sh", (readme, language)
                check = subprocess.run(["sh", "-n"], input=code.encode(), capture_output=True, timeout=5)
                assert check.returncode == 0, (readme, check.stderr)
        found[slug] = len(examples)
        for index, code in enumerate(examples, 1):
            yield f"{slug}:{index}", code, examples[0]
    assert found == expected, (found, expected)
    print(f"{len(found)} packages, {dict(totals)} fenced examples")


def project(app, sources):
    # Use only the imported packages and their shared dependencies.
    deps = {}
    pending = re.findall(r'^import "((?:kscript|example)/[^"]+)"', sources, re.M)
    while pending:
        name = pending.pop()
        if name in deps:
            continue
        slug = name.split("/")[1]
        path = ROOT / "examples/counter-model" if name == "example/counters" else LIBRARIES / ("kscript-" + slug)
        spec = json.loads((path / "kscript.json").read_text(encoding="utf-8"))
        assert spec["name"] == name
        shutil.copytree(path, app / path.name)
        deps[name] = {"path": path.name}
        if slug == "routes":
            deps[name]["listen"] = True
        if slug in DELEGATED or name == "example/counters":
            deps[name]["service"] = True
        pending.extend(spec["dependencies"])
    manifest = {"schemaVersion": 1, "dependencies": deps}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")


def context(case, code, first):
    # Supply the surrounding declarations documented for excerpts. Keep the
    # example text intact, including the replacement line in the AI guide.
    if case == "ai:2":
        return first.split("let reply =")[0] + code
    if case == "mail:2":
        return first + 'let apiKey = "fixture"\nlet origin = "https://api.sendgrid.com"\n' + code
    if case == "openapi:2":
        return 'import "kscript/client" as client\n' + first + 'let origin = "https://example.test"\n' + code
    if case == "sql:2":
        return first + code
    if case == "live:1":
        return code + '''
let ctx: web.Context = {
    request: {status: 200, method: "GET", path: "/counters", query: "", headers: {cookie: "session=fixture"}, body: ""},
    status: 200, name: "counters", params: {}, allow: ""
}
let result = counters(ctx, model.session(ctx.request))
assert(result.status == 200 and result.body->contains("left.increment"))
'''
    return code + {
        "auth:1": 'assert(not canRead({}, null))',
        "html:1": "assert(render('<Sam> & {name}')->contains('&lt;Sam&gt; &amp; {name}'))",
        "live:2": 'assert(dashboard()->contains("/live/right"))',
        "live:3": 'assert(page(0, 5, "a"->repeat(64))->contains("left.increment"))',
        "live:4": 'assert(render("<title>", "b"->repeat(64))->contains("&lt;title&gt;"))',
        "release:1": 'assert(rollout("stage").attempts == 2)',
    }.get(case, "") + "\n"


def prepare(case):
    # Seed a fresh store through its owner. Keep the worker and scheduler
    # examples at their documented limits, exercising the immediate stop path.
    if case in ("queue:2", "queue:3"):
        return 'import "kscript/queue" as queue\nassert(queue.stop("reports"))\n'
    if case == "orm:1":
        return '''import "kscript/sql" as sql
assert(sql.migrate([sql.migration(1, [
    "CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT NOT NULL)"
], ["DROP TABLE books"])]).ok)
'''
    if case == "live:1":
        return f'''import "kscript/sql" as sql
assert(sql.migrate([sql.migration(1, {json.dumps(SCHEMA)}, ["DROP TABLE counters", "DROP TABLE sessions"])]).ok)
let token = "a"->repeat(64)
assert(sql.execute("INSERT INTO sessions VALUES ($1,1,$2)", ["session=fixture", token]).ok)
assert(sql.execute("INSERT INTO counters VALUES (1,'left','Tea',0,1,0,$1)", [token]).ok)
'''


def exercise(cli, service, root, case, code, first):
    app = root / case.replace(":", "-")
    app.mkdir()
    source = context(case, code, first)
    if case == "release:2":
        (app / "environments.kscript").write_text(first, encoding="utf-8")
    project(app, source + (first if case == "release:2" else ""))
    entry = "math.test.kscript" if case == "test:1" else "main.kscript"
    grants = []
    if case.startswith(("crypto:", "queue:", "sql:", "orm:")) or case == "live:1":
        db = app / "data.sqlite"
        config = {"database": str(db)}
        if case == "crypto:1":
            config = {"crypto": True}
        if case.startswith("queue:"):
            config = {"jobs": str(db)}
        (root / "kscript-services.json").write_text(json.dumps(config), encoding="utf-8")
        grants = ["--service", service]
    if case in ("io:1", "storage:1"):
        data = app / "data"
        folder = data / "notes" if case == "storage:1" else data
        folder.mkdir(parents=True)
        (folder / ("first.txt" if case == "storage:1" else "name.txt")).write_text("tea", encoding="utf-8")
        grants = ["--read", data, "--write", data]
    (app / entry).write_text(source, encoding="utf-8")

    def run(*args, denied=False):
        proc = subprocess.run([cli, *args], cwd=app, capture_output=True, timeout=30)
        if denied:
            assert proc.returncode and json.loads(proc.stdout)["diagnostics"][0]["code"] == "KS_GRANT", (case, proc)
        else:
            assert proc.returncode == 0, (case, proc)

    setup = prepare(case)
    if setup:
        (app / "setup.kscript").write_text(setup, encoding="utf-8")
        run("lock", "setup.kscript")
        run("run", "setup.kscript", *grants, "--locked")
    run("lock", entry)
    run("check", entry, "--locked")
    if case in NEEDS_HOST:
        run("run", entry, "--locked", denied=True)
        print(f"Checked {case} and verified grant denial ({NEEDS_HOST[case]})")
    elif case == "test:1":
        run("test", entry)
    elif case.startswith(("http:", "web:", "routes:")):
        with listening([cli, "serve", "--port", "0", "--locked"], app) as (_, address):
            if case == "routes:1":
                verify(send(address, b"GET /status HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"ready")
                request = b"POST /echo HTTP/1.1\r\n" + HOST
                verify(send(address, request + b"Content-Length: 3\r\n\r\ntea"), 200, b"tea")
                verify(send(address, request + b"\r\n"), 422)
            elif case == "routes:2":
                verify(send(address, b"GET /ping HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"pong")
                verify(send(address, b"POST /ping HTTP/1.1\r\n" + HOST + b"\r\n"), 405, allow=b"GET, HEAD")
            elif case == "http:2":
                request = b"POST /message HTTP/1.1\r\n" + HOST + b"Content-Length: 3\r\n\r\ntea"
                verify(send(address, request), 201, b"tea")
                verify(send(address, b"POST /message HTTP/1.1\r\n" + HOST + b"\r\n"), 422, b"A message is required")
            elif case == "web:1":
                for query, status, body in [(b"", 200, b"Note 7, page 1"), (b"?page=2", 200, b"Note 7, page 2"),
                                            (b"?page=0", 422, None)]:
                    request = b"GET /notes/7" + query + b" HTTP/1.1\r\n" + HOST + b"\r\n"
                    verify(send(address, request), status, body)
            else:
                verify(send(address, b"GET /status HTTP/1.1\r\n" + HOST + b"\r\n"), 200, b"ready")
    else:
        run("run", entry, *grants, "--locked")
        if case in ("io:1", "storage:1"):
            name, expected = ("reply.txt", "Copied tea") if case == "storage:1" else ("copy.txt", "tea")
            assert (folder / name).read_text(encoding="utf-8") == expected


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        os.environ.update(KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci")
        service = shutil.copy2(args.provider, root)
        (root / "kscript-services.json").touch(mode=0o600)
        cases = list(inventory())
        for case, code, first in cases:
            exercise(args.kscript.resolve(strict=True), service, root, case, code, first)
        print(f"Checked {len(cases)} KScript examples, ran {len(cases) - len(NEEDS_HOST)} to completion, "
              f"verified {len(NEEDS_HOST)} grant denials")
