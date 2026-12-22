"""Reads in `parallel` blocks: kscript, a provider and a loopback origin.

`sql.query`, `client.get` and `client.head` may run there. Everything else in
those packages reaches an operation that can write and must stay refused.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
IMPORTS = 'import "kscript/sql" as sql\nimport "kscript/client" as client\nimport "kscript/http" as http\n'


class Origin(BaseHTTPRequestHandler):
    seen = []

    def reply(self):
        self.seen.append(self.command)
        self.send_response(200)
        self.send_header("Content-Length", "5")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b"hello")

    do_GET = do_HEAD = do_POST = reply

    def log_message(self, *args):
        pass


def check(cli, provider, work, origin):
    deps = {}
    for slug in ("service", "sql", "client", "http"):
        shutil.copytree(ROOT / "libraries" / f"kscript-{slug}", work / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    deps["kscript/sql"]["service"] = deps["kscript/client"]["service"] = True
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"database": str(work / "reads.db"), "origins": [origin]}), encoding="utf-8")
    entry = work / "main.test.kscript"
    standalone = work / ("app.exe" if os.name == "nt" else "app")
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(work / "home"))

    def invoke(*args):
        return subprocess.run(args, cwd=work, env=env, capture_output=True, text=True, timeout=120)

    def refused(body, code):
        entry.write_text(IMPORTS + body, encoding="utf-8")
        proc = invoke(cli, "lock", entry.name)
        assert proc.returncode, (body, proc)
        assert json.loads(proc.stdout)["diagnostics"][0]["code"] == code, (body, proc)

    for call in (
        'sql.execute("DELETE FROM books")',
        'sql.executeReturning("DELETE FROM books RETURNING id")',
        'sql.transaction([sql.statement("DELETE FROM books")])',
        "sql.migrate([])",
        f'client.request(http.Method.POST, "{origin}")',
        # The method is a value, so the compiler cannot tell this is a read.
        f'client.request(http.Method.GET, "{origin}")',
        f'client.post("{origin}")',
    ):
        refused(f"let r = parallel {{ a: {call} }}\necho 1\n", "KS_PARALLEL")

    entry.write_text(IMPORTS + f"""
let plan = [sql.migration(1, ["CREATE TABLE books (id INTEGER, title TEXT)"], ["DROP TABLE books"])]
assert(sql.migrate(plan).ok)
sql.execute("DELETE FROM books")
sql.execute("INSERT INTO books VALUES ($1, $2)", params: [1, "Dune"])
let id = 1
let r = parallel {{
    one: sql.query("SELECT title FROM books WHERE id = $1", params: [id]),
    none: sql.query("SELECT title FROM books WHERE id = 2"),
    bad: sql.query("DELETE FROM books"),
    joined: sql.query("SELECT 1 AS n; DELETE FROM books"),
    page: client.get("{origin}/a"),
    head: client.head("{origin}/b"),
    other: client.get("https://unlisted.invalid/")
}}
assert(r.one.ok and r.one.rows[0].title == "Dune")
assert(r.none.ok and r.none.rows.length == 0)
assert(not r.bad.ok and not r.joined.ok)
assert(r.page.ok and r.page.body == "hello")
assert(r.head.ok and r.head.body == "")
assert(r.other.code == "denied")
assert(sql.query("SELECT id FROM books").rows.length == 1)
echo "reads passed"
""", encoding="utf-8")
    locked = invoke(cli, "lock", entry.name)
    assert locked.returncode == 0, locked
    # A read needs the same grant as any other service call.
    denied = invoke(cli, "run", entry.name, "--locked")
    assert denied.returncode and "KS_GRANT" in denied.stdout + denied.stderr, denied
    run = invoke(cli, "run", entry.name, "--service", service, "--locked")
    assert run.returncode == 0 and json.loads(run.stdout)["result"]["output"] == "reads passed", run
    build = invoke(cli, "build", entry.name, "--out", standalone, "--locked")
    assert build.returncode == 0, build
    native = invoke(standalone, "--service", service)
    assert native.returncode == 0 and native.stdout == "reads passed\n", native
    # Both requests of a run are in the block, whose reads start together.
    assert len(Origin.seen) == 4, Origin.seen
    for once in (Origin.seen[:2], Origin.seen[2:]):
        assert sorted(once) == ["GET", "HEAD"], Origin.seen

    # Without the delegation the package cannot read either.
    del deps["kscript/sql"]["service"]
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    refused('echo sql.query("SELECT 1 AS n").ok\n', "KS_GRANT")
    print("Service reads in parallel blocks passed on locked VM and standalone")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Origin)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            check(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True),
                  Path(tmp).resolve(), f"http://127.0.0.1:{server.server_port}")
    finally:
        server.shutdown()
