"""kscript/redis, and what a queue and a shared state say about their Redis, on the VM and standalone.

Run with python3 -B tests/redis.py /path/to/kscript /path/to/kscript-services.
It starts its own server, see redis_server.py.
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
import time
from urllib.parse import quote

from redis_server import Client, Server


ROOT = Path(__file__).resolve().parents[1]
NAMES = ("redis", "queue", "shared", "service")
GRANTED = ("redis", "queue", "shared")
HEAD = 'import "kscript/redis" as redis\n'
EVERYDAY = HEAD + r'''
assert(redis.ping())
assert(redis.set("greeting", "hello", ttl: 10m))
let left = redis.timeLeft("greeting") ?? 0s
assert(left > 9m and left <= 10m)
assert(redis.get("greeting") == "hello")

// The key looks like a command. It must stay a key.
let odd = "né\r\n*3\r\n$3\r\nSET\r\n$1\r\na\r\n$1\r\nb\r\n"
assert(redis.set(odd, "Ann\r\n+OK\r\n"))
assert(redis.get(odd) == "Ann\r\n+OK\r\n" and redis.get("a") == null)
assert(redis.timeLeft(odd) == null and redis.expire(odd, 1h) and redis.timeLeft(odd) != null)
assert(redis.set(odd, "") and redis.timeLeft(odd) == null and redis.get(odd) == "")
let many = redis.getMany(["greeting", "none", odd])
assert(many->keys().length == 2 and many->get("greeting", "") == "hello" and many->get(odd, "none") == "")
assert(redis.getMany([]) == {})
assert(redis.delete(odd) and not redis.delete(odd) and not redis.exists(odd) and not redis.expire(odd, 1s))

assert(redis.set("lock:report", "1", ttl: 5m, ifAbsent: true))
assert(not redis.set("lock:report", "2", ttl: 5m, ifAbsent: true) and redis.get("lock:report") == "1")

assert(redis.increment("visits") == 1 and redis.increment("visits", by: 5) == 6 and redis.increment("visits", by: -7) == -1)
assert(redis.append("recent", "order-7") == 1 and redis.append("recent", "order-8") == 2 and redis.append("recent", "") == 3)
assert(redis.items("recent") == ["order-7", "order-8", ""] and redis.items("recent", from: 1, limit: 1) == ["order-8"])
assert(redis.takeFirst("recent") == "order-7" and redis.takeFirst("nothing") == null)

let large = "é"->repeat(500000)
assert(redis.set("large", large, ttl: 1m) and redis.get("large") == large)
fn code(work: fn(): any): string {
    try { let result = work() } catch redis.RedisError as err { return err.code }
    return "none"
}
assert(code(fn() => redis.get("recent")) == "wrong_type")
assert(code(fn() => redis.increment("greeting")) == "wrong_type")
assert(code(fn() => redis.set("larger", large + "x")) == "limit")
assert(code(fn() => redis.set("k", "v", ttl: 0s)) == "limit")
assert(code(fn() => redis.get("\{kscript_jobs}:payloads")) == "none")
for key in ["greeting", "lock:report", "visits", "recent", "large"] { assert(redis.delete(key)) }
echo "passed"
'''
# A further server of `redisNamed` is reached by name, and only by name.
NAMED = HEAD + r'''
let stats = redis.on("stats")
assert(stats->set("greeting", "named", ttl: 1m))
assert(stats->get("greeting") == "named" and redis.get("greeting") == null)
assert(stats->getMany(["greeting"])->get("greeting", "") == "named")
assert(stats->increment("visits") == 1 and stats->append("recent", "a") == 1 and stats->items("recent") == ["a"])
assert(not redis.exists("visits") and not redis.exists("recent"))
assert(stats->delete("greeting") and stats->delete("visits") and stats->delete("recent"))
assert(stats->set("lock", "x") and stats->exists("lock") and stats->timeLeft("lock") == null)
assert(not stats->set("lock", "y", ifAbsent: true) and stats->expire("lock", 1m))
assert((stats->timeLeft("lock") ?? 0s) > 50s and stats->delete("lock") and not stats->exists("lock"))
assert(stats->append("turns", "a") == 1 and stats->takeFirst("turns") == "a" and stats->takeFirst("turns") == null)
var code = ""
try { let answered = redis.on("other")->ping() } catch redis.RedisError as err { code = err.code }
assert(code == "no_connection")
echo "passed"
'''
KEEP = HEAD + 'echo redis.set("kept", "still here")\n'
ASK = HEAD + 'echo redis.get("kept") catch redis.RedisError => "{err.code}"\n'
LOUD = HEAD + 'echo redis.get("kept")\n'
OWN = HEAD + 'echo redis.get("\\{kscript_jobs}:payloads") catch redis.RedisError => err.code\n'
COUNT = HEAD + 'echo redis.increment("n") catch redis.RedisError => err.code\n'
# A script of the application's own, with the settings' switch and without it.
SCRIPT = HEAD + '''
fn code(work: fn(): any): string {
    try { let result = work() } catch redis.RedisError as err { return err.code }
    return "none"
}
fn stock(): any => redis.run("return redis.call('DECRBY', KEYS[1], ARGV[1])", keys: ["stock"], args: ["2"])
if code(fn() => stock()) == "denied" { echo "off" } else {
    assert(redis.set("stock", "5"))
    assert(stock() == 3 and redis.get("stock") == "3")
    assert(redis.run("return \\{ARGV[1], 7, false, \\{KEYS[1]}}", keys: ["stock"], args: ["a"])->toJson() == ["a", 7, null, ["shop:stock"]]->toJson())
    assert(redis.run("return nil") == null)
    assert(code(fn() => redis.run("return redis.call('NOPE')")) == "script")
    assert(code(fn() => redis.run("return syntax (")) == "script")
    assert(code(fn() => redis.run("return string.rep('x', 2000000)")) == "limit")
    assert(code(fn() => redis.run("")) == "limit")
    assert(redis.delete("stock"))
    echo "on"
}
'''
# Without a name of its own, a key of the queue or the shared state is still refused.
INSIDE = HEAD + 'echo redis.run("return 1", keys: ["\\{kscript_jobs}:payloads"]) catch redis.RedisError => err.code\n'
RACE = HEAD + '''
var got = 0
while redis.takeFirst("tickets") != null { got = redis.increment("sold") }
echo got
'''
QUEUED = '''import "kscript/queue" as queue
let id = queue.enqueue("work", "x") catch QueueError => err.code
echo id
'''
# What still has to work when the server has no memory left: whoever takes jobs away makes room.
DRAIN = '''import "kscript/queue" as queue
import "kscript/shared" as shared
let first = queue.reserve("work")
let back = first != null and first->retry()
let stopped = queue.stop("work") and queue.resume("work")
var done = 0
while true {
    let work = queue.reserve("work")
    if work == null { break }
    if work->ack() { done += 1 }
}
echo "{back} {stopped} {done}"
'''
SHARED = '''import "kscript/shared" as shared
echo shared.put("k", "v", ttl: 1m) catch SharedError => "refused"
'''
# One worker and one page that go on while their store is away.
STEADY = HEAD + '''import "kscript/queue" as queue
import "kscript/shared" as shared
var last = ""
var changes = 0
while changes < 3 {
    let work = queue.reserve("steady") catch QueueError => {id: 0}
    let value = redis.get("none") catch redis.RedisError => "away"
    let kept = shared.get("none") catch SharedError => "away"
    let now = work?.id == 0 and value == "away" and kept == "away" ? "away" : "there"
    if now != last {
        last = now
        changes += 1
        echo now
    }
}
'''


class Fake(socketserver.ThreadingTCPServer):
    """A server that answers every command the same, or not at all."""
    allow_reuse_address = daemon_threads = True

    def __init__(self, reply):
        self.reply, self.seen = reply, []
        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def __exit__(self, *_):
        self.shutdown()
        self.server_close()


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        while head := self.rfile.readline():
            parts = []
            for _ in range(int(head[1:])):
                parts.append(self.rfile.read(int(self.rfile.readline()[1:]) + 2)[:-2])
            self.server.seen.append(parts)
            if not self.server.reply:
                return
            self.wfile.write(self.server.reply)


def exercise(cli, provider, root, server):
    private = root / "provider"
    private.mkdir(mode=0o700)
    service = Path(shutil.copy2(provider, private))
    # macOS checks a fresh copy at its first start, which can take longer than a host call may.
    subprocess.run([service], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    settings = private / "kscript-services.json"
    settings.touch(mode=0o600)
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    commands, printed = {}, []
    secrets = [server.password, quote(server.password, safe=""), server.password[5:]]

    def run(args, error=None):
        done = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=120)
        printed.append(done.stdout + done.stderr)
        if error:
            assert done.returncode and error.encode() in printed[-1], (args, done)
        else:
            assert not done.returncode, (args, done)
        return done.stdout.decode("utf-8")

    for name, text in {"everyday": EVERYDAY, "named": NAMED, "keep": KEEP, "ask": ASK, "loud": LOUD, "own": OWN, "count": COUNT, "race": RACE, "script": SCRIPT, "inside": INSIDE,
                       "steady": STEADY, "queued": QUEUED, "drain": DRAIN, "shared": SHARED}.items():
        folder = root / name
        folder.mkdir()
        for lib in NAMES:
            shutil.copytree(ROOT / "libraries" / f"kscript-{lib}", folder / f"kscript-{lib}")
        (folder / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
            f"kscript/{lib}": {"path": f"kscript-{lib}", **({"service": True} if lib in GRANTED else {})} for lib in NAMES}}), encoding="utf-8")
        source = folder / "main.test.kscript"
        source.write_text(text, encoding="utf-8")
        binary = folder / ("run.exe" if os.name == "nt" else "run")
        run([cli, "lock", source])
        run([cli, "build", source, "--out", binary, "--locked"])
        commands[name] = ([cli, "run", source], [binary])

    # A further server is reached with the same right: without it the program does not lock.
    manifest = root / "named" / "kscript.json"
    granted = manifest.read_text(encoding="utf-8")
    spec = json.loads(granted)
    del spec["dependencies"]["kscript/redis"]["service"]
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    run([cli, "lock", root / "named" / "main.test.kscript"], error="KS_GRANT")
    manifest.write_text(granted, encoding="utf-8")
    run([cli, "lock", root / "named" / "main.test.kscript"])

    # A script is written in the program, so data never becomes part of one.
    built = root / "script" / "built.test.kscript"
    built.write_text(HEAD + 'echo redis.run(redis.get("x") ?? "return 1")\n', encoding="utf-8")
    run([cli, "check", built], error="KS_SQL")

    def config(**chosen):
        settings.write_text(json.dumps(chosen), encoding="utf-8")

    def command(name, native):
        return [*commands[name][native], "--service", service, *([] if native else ["--locked"])]

    def ask(name, native):
        text = run(command(name, native))
        return (text if native else json.loads(text)["result"]["output"]).strip()

    def look():
        """What the person who runs the server sees."""
        done = subprocess.run([service, "check"], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        printed.append(done.stdout + done.stderr)
        lines = dict(line.split(": ", 1) for line in done.stdout.decode("utf-8").splitlines())
        found = {part: text.split(".")[0] for part, text in lines.items()}
        assert done.returncode == int(set(found.values()) != {"ok"}), done
        return found

    ca, wrong = server.ca, root / "other.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                    "-subj", "/CN=Unrelated CA", "-keyout", root / "other.key", "-out", wrong], check=True, capture_output=True, timeout=30)
    wrong.chmod(0o600)
    for native in (False, True):
        run([*commands["everyday"][native], *([] if native else ["--locked"])], error="KS_GRANT")
        config()
        assert ask("ask", native) == "denied"

        # A user, a password with signs that an address uses itself, and a database.
        plain = {"url": server.url("keys"), "name": "shop"}
        safe = {"url": server.url("keys", scheme="rediss"), "name": "shop", "ca": ca}
        for chosen in (plain, safe):
            config(redis=chosen)
            assert ask("everyday", native) == "passed"
            assert look() == {"redis": "ok"}
        config(redis=server.url(), redisNamed={"stats": server.url("test", 3)})
        assert ask("named", native) == "passed"
        with_password = server.url("", 0)
        config(redis=with_password)
        assert ask("own", native) == "denied"

        # Scripts are off until the settings turn them on.
        config(redis={"url": with_password, "name": "shop"})
        assert ask("script", native) == "off"
        config(redis={"url": with_password, "name": "shop", "scripts": True})
        assert ask("script", native) == "on"
        config(redis={"url": with_password, "scripts": True})
        assert ask("inside", native) == "denied"

        # Many programs share one list and one counter.
        config(redis=with_password, privateNetwork=True)
        admin = server.client(user="", database=0)
        admin.ask("DEL", "tickets", "sold", "n", "kept")
        admin.ask("RPUSH", "tickets", *range(200))
        racing = [subprocess.Popen(command("race", native), cwd=root, env=env, stdout=subprocess.DEVNULL) for _ in range(6)]
        assert [each.wait(timeout=60) for each in racing] == [0] * 6
        assert admin.ask("GET", "sold") == b"200"
        assert ask("keep", native) == "true"
        assert admin.ask("GET", "kept") == b"still here"
        admin.close()

        # What is wrong has a code, and nothing shows the password or the address.
        local = f"127.0.0.1:{server.port}"
        for chosen, code in (
                ({"url": f"redis://keys:{secrets[1]}x@{local}"}, "login"),
                ({"url": f"redis://nobody:{secrets[1]}@{local}"}, "login"),
                ({"url": f"redis://{local}"}, "login"),
                ({"url": server.url(database=99)}, "configuration"),
                ({"url": server.url("keys"), "name": "other"}, "denied"),
                ({**safe, "ca": str(wrong)}, "tls"),
                ({"url": safe["url"]}, "tls"),
                ({**safe, "url": server.url(scheme="rediss", host="127.0.0.1")}, "tls"),
                # Redis without TLS waits for the rest of what it takes for a command.
                ({**safe, "url": server.url(scheme="rediss").replace(str(server.tls_port), str(server.port))}, "unavailable tls")):
            config(redis=chosen)
            assert ask("ask", native) in code.split(), (code, chosen["url"].split("@")[-1])
        config(redis=server.url().replace(secrets[1], "wrong"))
        run(command("loud", native), error="KS_THROW")
        # No login goes to a public address in the open: the service does not start.
        config(redis=f"redis://keys:{secrets[1]}@203.0.113.9", privateNetwork=True)
        run(command("ask", native), error="KS_SERVICE")
        run([service, "check"], error="configuration")
        for reply, name, code in ((b"-MOVED 866 10.9.8.7:6379\r\n", "ask", "cluster"), (b"", "count", "unavailable")):
            with Fake(reply) as fake:
                config(redis=f"redis://127.0.0.1:{fake.server_address[1]}")
                assert ask(name, native) == code
                # Nobody knows whether the server counted, so it is asked once.
                assert len(fake.seen) == 1, fake.seen

        # A crash, and back again.
        stores = {"jobs": server.url("stores"), "shared": {"url": server.url("stores", scheme="rediss"), "ca": ca}}
        config(redis=with_password, **stores)
        assert look() == {"jobs": "ok", "shared": "ok", "redis": "ok"}
        assert int(ask("queued", native)) > 0 and ask("shared", native) == "v"
        # `kscript FILE` prints at once, as a built program does.
        steady = [arg for arg in command("steady", native) if arg != "run"]
        with subprocess.Popen(steady, cwd=root, env=env, stdout=subprocess.PIPE) as going:
            try:
                assert going.stdout.readline() == b"there\n"
                server.kill()
                assert going.stdout.readline() == b"away\n"
                server.start()
                assert going.stdout.readline() == b"there\n"
                assert going.wait(timeout=20) == 0
            finally:
                going.kill()
        server.kill()
        started = time.monotonic()
        assert ask("ask", native) == "unavailable"
        assert time.monotonic() - started < 10
        assert ask("queued", native) == "unavailable" and ask("shared", native) == "refused"
        assert look() == dict.fromkeys(("jobs", "shared", "redis"), "unavailable")
        server.start()
        assert ask("ask", native) == "still here"
        assert int(ask("queued", native)) > 0

        # A server that drops what it likes keeps no queue.
        admin = server.client()
        admin.ask("CONFIG", "SET", "maxmemory-policy", "allkeys-lru")
        assert ask("queued", native) == "store_eviction" and ask("shared", native) == "refused"
        assert look() == {"jobs": "store_eviction", "shared": "store_eviction", "redis": "ok"}
        admin.ask("CONFIG", "SET", "maxmemory-policy", "noeviction")
        admin.ask("ACL", "SETUSER", "stores", "-info")
        assert look()["jobs"] == "store_info"
        admin.ask("ACL", "SETUSER", "stores", "+info")
        # A right that only the script misses is found by a call, and it says so.
        admin.ask("ACL", "SETUSER", "stores", "-time")
        assert look() == {"jobs": "permission", "shared": "permission", "redis": "ok"}
        admin.ask("ACL", "SETUSER", "stores", "+time")
        waiting = admin.ask("HLEN", "{kscript_jobs}:jobs")
        admin.ask("CONFIG", "SET", "maxmemory", "1")
        assert ask("queued", native) == "store_full"
        assert waiting > 1 and ask("drain", native) == f"true true {waiting}"
        admin.ask("CONFIG", "SET", "maxmemory", "0")
        admin.ask("HSET", "{kscript_jobs}:meta", "format", "2")
        assert ask("queued", native) == "store_format"
        admin.ask("FLUSHALL")
        admin.close()
        with Fake(b"-CROSSSLOT Keys in request don't hash to the same slot\r\n") as fake:
            config(jobs=f"redis://127.0.0.1:{fake.server_address[1]}")
            assert ask("queued", native) == "cluster"

    for text in printed:
        for secret in secrets:
            assert secret.encode() not in text and b"10.9.8.7" not in text and b"203.0.113.9" not in text, "a secret was printed"
    kept = [path for path in root.rglob("*") if path.is_file() and path != settings]
    assert not [path for path in kept if server.password[5:].encode() in path.read_bytes()], "a secret was kept"
    print("Redis passed values, logins, databases, TLS, a crash and refused servers on the VM and standalone")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
        with Server(two) as server:
            exercise(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), Path(one).resolve(), server)
