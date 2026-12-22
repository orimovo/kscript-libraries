"""kscript/redis against a loopback server: every request, and reads in `parallel`.

`ping`, `get` and `exists` may run in a block. Everything else can write.
"""

import json
import os
from pathlib import Path
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
IMPORT = 'import "kscript/redis" as redis\n'
QUIT = b"*1\r\n$4\r\nQUIT\r\n"


def parse(data):
    # Read by the lengths alone, as a server does.
    commands = []
    while data:
        head, data = data.split(b"\r\n", 1)
        assert head[:1] == b"*", head
        fields = []
        for _ in range(int(head[1:])):
            size, data = data.split(b"\r\n", 1)
            assert size[:1] == b"$", size
            end = int(size[1:])
            assert data[end:end + 2] == b"\r\n", data
            fields.append(data[:end])
            data = data[end + 2:]
        commands.append(fields)
    return commands


class Redis(socketserver.BaseRequestHandler):
    store, seen = {}, []

    def handle(self):
        data = b""
        while chunk := self.request.recv(65536):
            data += chunk
        assert data.endswith(QUIT)
        command, quit = parse(data)
        assert quit == [b"QUIT"]
        name, *args = command
        self.seen.append(name.decode())
        known = args and args[0] in self.store
        if name == b"PING":
            reply = b"+PONG"
        elif name == b"GET":
            value = self.store.get(args[0])
            reply = b"$-1" if value is None else b"$%d\r\n%s" % (len(value), value)
        elif name == b"SET":
            self.store[args[0]] = args[1]
            reply = b"+OK"
        elif name in (b"EXISTS", b"EXPIRE"):
            reply = b":%d" % known
        elif name == b"DEL":
            reply = b":%d" % (self.store.pop(args[0], None) is not None)
        elif name == b"INCR":
            self.store[args[0]] = b"%d" % (int(self.store.get(args[0], b"0")) + 1)
            reply = b":" + self.store[args[0]]
        else:
            reply = b"-ERR unknown"
        self.request.sendall(reply + b"\r\n+OK\r\n")


def check(cli, work, address):
    shutil.copytree(ROOT / "libraries/kscript-redis", work / "kscript-redis")
    deps = {"kscript/redis": {"path": "kscript-redis"}}
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    entry = work / "main.test.kscript"
    standalone = work / ("app.exe" if os.name == "nt" else "app")
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(work / "home"))

    def invoke(*args):
        return subprocess.run(args, cwd=work, env=env, capture_output=True, text=True, timeout=120)

    for call in ('set("k", "v")', 'delete("k")', 'expire("k", 1)', 'increment("k")'):
        entry.write_text(IMPORT + f"let r = parallel {{ a: redis.{call} }}\necho 1\n", encoding="utf-8")
        proc = invoke(cli, "lock", entry.name)
        assert proc.returncode and json.loads(proc.stdout)["diagnostics"][0]["code"] == "KS_PARALLEL", (call, proc)

    # The key looks like a second command. It must stay a key.
    entry.write_text(IMPORT + r"""
let key = "né\r\n*3\r\n$3\r\nSET\r\n$1\r\na\r\n$1\r\nb\r\n"
assert(redis.set(key, "Ann\r\n+OK\r\n"))
let r = parallel {
    up: redis.ping(),
    name: redis.get(key),
    none: redis.get("a"),
    there: redis.exists(key),
    absent: redis.exists("a")
}
assert(r.up and r.there and not r.absent)
assert(r.name == "Ann\r\n+OK\r\n")
assert(r.none == null)
assert(redis.expire(key, 60))
assert(redis.delete(key))
assert(redis.get(key) == null)
assert(redis.increment("n") == 1)
assert(redis.delete("n"))
echo "reads passed"
""", encoding="utf-8")
    locked = invoke(cli, "lock", entry.name)
    assert locked.returncode == 0, locked
    denied = invoke(cli, "run", entry.name, "--locked")
    assert denied.returncode and "KS_GRANT" in denied.stdout + denied.stderr, denied
    assert Redis.seen == []
    run = invoke(cli, "run", entry.name, "--connect", address, "--locked")
    assert run.returncode == 0 and json.loads(run.stdout)["result"]["output"] == "reads passed", run
    build = invoke(cli, "build", entry.name, "--out", standalone, "--locked")
    assert build.returncode == 0, build
    native = invoke(standalone, "--connect", address)
    assert native.returncode == 0 and native.stdout == "reads passed\n", native
    # The reads of the block start together, so only they arrive in any order.
    block = ["PING", "GET", "GET", "EXISTS", "EXISTS"]
    after = ["EXPIRE", "DEL", "GET", "INCR", "DEL"]
    size = 1 + len(block) + len(after)
    assert len(Redis.seen) == 2 * size, Redis.seen
    for once in (Redis.seen[:size], Redis.seen[size:]):
        assert once[0] == "SET" and once[1 + len(block):] == after, Redis.seen
        assert sorted(once[1:1 + len(block)]) == sorted(block), Redis.seen
    print("Redis reads in parallel blocks passed on locked VM and standalone")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Redis) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                check(Path(sys.argv[1]).resolve(strict=True), Path(tmp).resolve(),
                      f"127.0.0.1:{server.server_address[1]}")
        finally:
            server.shutdown()
