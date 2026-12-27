"""Shared cache, locks and limits across server workers, restarts and backends."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
from itertools import product
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from provider_store import Store, places


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
SUFFIX = ".exe" if os.name == "nt" else ""
APP = '''
import "kscript/http" as http
import "kscript/shared" as shared

fn increment(): string {
    let held = shared.lock("counter", ttl: 5s, wait: 2s)
    if held == null { return "busy" }
    let next = (shared.get("count") ?? "0")->toInt(0) + 1
    let saved = held->save("count", "{next}", ttl: 1h)
    let released = held->unlock()
    return saved and released ? "ok" : "lost"
}

fn stale(): string {
    let old = shared.lock("stale", ttl: 100ms)
    let new = shared.lock("stale", ttl: 5s, wait: 1s)
    if old == null or new == null { return "busy" }
    let written = old->save("stale-value", "old", ttl: 1m)
    let extended = old->extend(1s)
    let released = old->unlock()
    new->unlock()
    return written or extended or released or shared.get("stale-value") != null ? "leaked" : "ok"
}

fn crash(): string {
    let held = shared.lock("crash", ttl: 1s)
    var total = 0
    for i in 0..1000000000 { total = total + i }
    if held != null { held->unlock() }
    return "{total}"
}

fn attempt(key: shared.Key): string {
    let held = shared.lock(key)
    if held == null { return "busy" }
    held->unlock()
    return "ok"
}

fn blocked(): string {
    let first = shared.lock("held", ttl: 30s)
    let second = shared.lock("held", wait: 2s)
    if first != null { first->unlock() }
    return first != null and second == null ? "ok" : "wrong"
}

let req = http.receive()
var body = "missing"
var headers: map = {}
var status = http.ok
if req.path == "/limited" {
    let limit = shared.take("visitor", limit: 2, per: 1m)
    status = limit.allowed ? http.ok : http.tooManyRequests
    headers = limit->headers()
    body = ""
} else if req.path == "/incr" {
    body = increment()
} else if req.path == "/count" {
    body = shared.get("count") ?? "0"
} else if req.path == "/take" {
    body = shared.take("caller", limit: 20, per: 1m).allowed ? "ok" : "no"
} else if req.path == "/peek" {
    let seen = shared.peek("caller", limit: 20, per: 1m)
    body = "{seen.remaining} {seen.resetAfter}"
} else if req.path == "/stale" {
    body = stale()
} else if req.path == "/crash" {
    body = crash()
} else if req.path == "/after-crash" {
    body = attempt("crash")
} else if req.path == "/blocked" {
    body = blocked()
}
assert(http.respond(req, status, body, headers: headers))
'''


def run(args, root, env, error=None):
    result = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=60)
    if error:
        assert result.returncode and error.encode() in result.stdout + result.stderr, result
    else:
        assert not result.returncode, result
    return result


@contextmanager
def listening(command, cwd, env):
    with subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as server:
        try:
            line = server.stderr.readline().strip()
            match = re.fullmatch(rb"LISTENING 127\.0\.0\.1:(\d+)", line)
            assert match, (line, server.communicate(timeout=8))
            yield int(match[1])
        finally:
            server.kill()
            server.communicate(timeout=8)


def get(port, path):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        connection.request("GET", path)
        return connection.getresponse().read().decode()
    finally:
        connection.close()


def many(ports, path, count):
    with ThreadPoolExecutor(max_workers=16) as pool:
        return list(pool.map(lambda i: get(ports[i % len(ports)], path), range(count)))


def limited(port):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        connection.request("GET", "/limited")
        answer = connection.getresponse()
        answer.read()
        names = ("RateLimit-Limit", "RateLimit-Remaining", "RateLimit-Reset", "Retry-After")
        return [answer.status, *(answer.getheader(name) for name in names)]
    finally:
        connection.close()


def serve_checks(command, cwd, env):
    with listening(command, cwd, env) as first, listening(command, cwd, env) as second:
        ports = [first, second]
        # The headers of a limit, counted once over both servers.
        for port, status, remaining in ((first, 200, "1"), (second, 200, "0"), (first, 429, "0")):
            found = limited(port)
            assert found[:3] == [status, "2", remaining] and 1 <= int(found[3]) <= 60, found
            assert found[4] == (found[3] if status == 429 else None), found
        # Busy replies are retried; every admitted increment must be counted.
        done = 0
        for _ in range(20):
            replies = many(ports, "/incr", 200 - done)
            assert set(replies) <= {"ok", "busy"}, set(replies)
            done += replies.count("ok")
            if done == 200:
                break
        assert done == 200 and get(second, "/count") == "200", done
        assert get(first, "/peek").split()[0] == "20"
        replies = many(ports, "/take", 100)
        assert replies.count("ok") == 20 and replies.count("no") == 80, replies
        remaining, reset = map(int, get(second, "/peek").split())
        assert remaining == 0 and 1 <= reset <= 60
        assert get(first, "/stale") == "ok"
        started = time.monotonic()
        assert get(first, "/blocked") == "ok"
        assert 1.9 <= time.monotonic() - started < 4
        # The handler dies holding the lock and never reaches its release.
        started = time.monotonic()
        try:
            assert not get(first, "/crash").isdigit()
        except (http.client.HTTPException, OSError):
            pass
        deadline = started + 15
        while get(second, "/after-crash") != "ok":
            assert time.monotonic() < deadline
            time.sleep(0.05)
    with listening(command, cwd, env) as port:
        assert get(port, "/count") == "200"
        assert get(port, "/take") == "no"


def exercise(cli, provider, root, stores):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    app = root / "app"
    app.mkdir()
    deps = {}
    for name in ("http", "service", "shared"):
        package = "kscript-" + name
        shutil.copytree(LIBRARIES / package, app / package)
        deps["kscript/" + name] = {"path": package}

    def manifest():
        spec = {"schemaVersion": 1, "dependencies": deps}
        (app / "kscript.json").write_text(json.dumps(spec), encoding="utf-8")

    source = app / "main.test.kscript"
    source.write_text(APP, encoding="utf-8")
    manifest()
    run([cli, "lock", source], app, env, "KS_GRANT")
    deps["kscript/shared"]["service"] = True
    manifest()
    run([cli, "lock", source], app, env)
    binary = root / ("server" + SUFFIX)
    run([cli, "build", source, "--out", binary, "--locked"], app, env)
    # A project has one lock, so the probe script needs its own.
    probes = root / "probes"
    shutil.copytree(app, probes, ignore=shutil.ignore_patterns("main.test.kscript", "kscript.lock"))
    probe = probes / "probe.test.kscript"
    probe.write_text('import "kscript/shared" as shared\necho shared.get("k")\n', encoding="utf-8")
    run([cli, "lock", probe], probes, env)
    probe_binary = root / ("probe" + SUFFIX)
    run([cli, "build", probe, "--out", probe_binary, "--locked"], probes, env)

    def one(numbered):
        index, (place, native) = numbered
        # It rewrites its probe, so each run has a copy of the project of the probes.
        own = Path(shutil.copytree(probes, root / f"probes-{index}"))
        probe = own / "probe.test.kscript"
        private = root / f"private-{index}"
        private.mkdir(mode=0o700)
        service = Path(shutil.copy2(provider, private / ("kscript-services" + SUFFIX)))
        config = private / "kscript-services.json"
        config.touch(mode=0o600)
        store = Store(place or private, "shared")
        granted = ["--service", str(service)]
        probing = [str(probe_binary)] if native else [cli, "run", probe]
        serving = [str(binary)] if native else [cli, "run", source]
        flags = [] if native else ["--locked"]
        listen = ["--serve", "--workers", "4", "--listen", "127.0.0.1:0"]

        run([*probing, *flags], own, env, "KS_GRANT")
        config.write_text("{}", encoding="utf-8")
        run([*probing, *granted, *flags], own, env, "KS_THROW")
        store.write(config)
        run([*probing, *granted, *flags], own, env)
        # With several workers nothing reaches the provider before a request.
        run([*probing, *listen, *granted, *flags], own, env, "KS_GRANT")
        serve_checks([*serving, *listen, *granted, *flags], app, env)
        assert store.rows("SELECT count(*) FROM entries") != [("0",)]
        limits_checks(cli, service, probe, own, env)
        store.drop()

    # Each run has a provider, a store and servers of its own, so their waits overlap.
    cases = list(enumerate(product(stores, (False, True))))
    with ThreadPoolExecutor(len(cases)) as pool:
        list(pool.map(one, cases))


def limits_checks(cli, service, probe, probes, env):
    before = probe.read_bytes()
    # The largest value crosses the runtime bridge both ways; one byte more is refused.
    probe.write_text('import "kscript/shared" as shared\nlet large = "v"->repeat(1000000)\n'
                     'shared.put("large", large, ttl: 1m)\necho (shared.get("large") ?? "").length\n',
                     encoding="utf-8")
    result = run([cli, "run", probe, "--service", str(service)], probes, env)
    assert json.loads(result.stdout)["result"]["output"] == "1000000"

    for code, error in [
        ('shared.put("k", "v"->repeat(1000001), ttl: 1m)', "KS_THROW"),
        ('shared.lock("k", wait: 2h)', "KS_THROW"),
        ('shared.lock("k", ttl: 2d)', "KS_THROW"),
        ('shared.put("k", "v", ttl: 8d)', "KS_THROW"),
        ('shared.take("k", limit: 0, per: 1s)', "KS_REFINEMENT"),
        ('shared.get("")', "KS_REFINEMENT"),
    ]:
        probe.write_text(f'import "kscript/shared" as shared\necho {code}\n', encoding="utf-8")
        run([cli, "run", probe, "--service", str(service)], probes, env, error)

    # A lease of an hour, a wait longer than one call of the service, and the way
    # out when a holder died.
    probe.write_text('''import "kscript/shared" as shared
let held = shared.lock("report", ttl: 1h)
echo shared.lock("report", wait: 5s) == null
echo shared.free("report")
echo shared.free("report")
if held != null { echo held->extend(1s) }
echo shared.lock("report", ttl: 1d) != null
echo shared.timeLeft("nothing") == null
shared.put("seen", "yes", ttl: 1h)
let left = shared.timeLeft("seen") ?? 0s
echo left > 59m and left <= 1h
shared.put("book:2", "two", ttl: 1h, group: "books")
let first = shared.add("book:1", "one", ttl: 1h, group: "books")
echo shared.keys("books") == ["book:1", "book:2"] and shared.keys("books", after: "book:1", limit: 1) == ["book:2"]
shared.put("book:1", "one", ttl: 1h)
echo shared.keys("books") == ["book:2"] and shared.keys("seen") == []
''', encoding="utf-8")
    result = run([cli, "run", probe, "--service", str(service)], probes, env)
    assert json.loads(result.stdout)["result"]["output"].split() == ["true", "true", "false", "false", "true", "true", "true", "true", "true"]
    probe.write_bytes(before)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        # A file for each run, then the PostgreSQL database named as a third argument, then Redis.
        exercise(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory).resolve(), places(None, sys.argv[3:]))
    print("Shared state passed locks, limits, faults, restart and grant checks on VM and standalone")
