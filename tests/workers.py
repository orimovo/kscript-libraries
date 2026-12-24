"""Run a locked handler, scheduler and operator against a private queue.

Run with python3 -B tests/workers.py /path/to/kscript /path/to/kscript-services [postgresql://...].
"""

from contextlib import ExitStack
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
IMPORT = 'import "kscript/queue" as queue\n'
WORKER = '''
fn handle(id: int, payload: string, attempt: int): bool {
    if payload == "fail" or attempt == 1 { return false }
    // Commit the work once. The second occurrence then waits for an
    // operator signal so the test can stop the worker inside its handler.
    let sent = queue.enqueue("handled", payload, key: "{id}")
    assert(sent > 0)
    let gate = queue.worker("gate", pollMilliseconds: 25, maxIdlePolls: 600)
    let permit = queue.next(gate)
    if permit != null { return queue.ack(permit) }
    return false
}

fn process(job: queue.Job) {
    let ok = handle(job.id, job.payload, job.attempts)
    assert(queue.finish(job, ok, retrySeconds: 1))
}

let worker = queue.worker("reports", pollMilliseconds: 25, maxIdlePolls: 600)
assert(queue.enqueue("events", "ready") > 0)
for turn in 0..20 {
    let job = queue.next(worker)
    if job != null { process(job) } else { break }
}
echo "finished"
'''
SCHEDULER = '''
let payload = '$(echo "data") ; queue.stop("reports") 雪'
let added = queue.runSchedule("reports", "daily", payload, everySeconds: 1, maxAttempts: 3, pollMilliseconds: 25, maxTicks: 600)
echo added
'''
PRODUCER = '''
assert(queue.enqueue("reports", "fail", maxAttempts: 2) > 0)
assert(queue.enqueue("gate", "first") > 0)
'''
STOP = '''
assert(queue.stop("reports") and not queue.stop("reports"))
assert(queue.enqueue("reports", "pending") > 0)
let stopped = queue.worker("reports", maxIdlePolls: 1)
assert(queue.next(stopped) == null)
assert(queue.runSchedule("reports", "other", "blocked", 1, maxTicks: 1) == 0)
assert(queue.resume("reports") and not queue.resume("reports"))
assert(queue.next(stopped) == null)
assert(queue.stop("paused"))
assert(queue.enqueue("paused", "held") > 0)
assert(queue.enqueue("gate", "second") > 0)
'''
CHECK = '''
import "kscript/service" as service
let paused = queue.worker("paused", maxIdlePolls: 1)
assert(queue.next(paused) == null)
assert(queue.resume("paused"))
assert(queue.next(paused) == null)
let ids = queue.failedIds("reports")
assert(ids.length == 1)
let failure = queue.inspectFailed("reports", ids[0])
assert(failure?.payload == "fail" and failure?.attempts == 2)
let worker = queue.worker("reports", maxIdlePolls: 1)
let pending = queue.next(worker)
assert(pending?.payload == "pending" and pending?.attempts == 1)
if pending != null {
    assert(queue.finish(pending, true))
    assert(not queue.finish(pending, false))
}
let idle = queue.worker("empty", pollMilliseconds: 50, maxIdlePolls: 3)
assert(queue.next(idle) == null)
assert(queue.runSchedule("bounded", "test", "one", 60, pollMilliseconds: 10, maxTicks: 2) == 1)
assert(service.call(["queue.wait", "9"]).code == "input")
assert(service.call(["queue.wait", "1001"]).code == "input")
assert(service.call(["queue.poll", "reports", "0", "0"]).code == "input")
assert(service.call(["queue.poll", "reports", "60", "-1"]).code == "input")
assert(service.call(["queue.stop", "bad name"]).code == "input")
assert(service.call(["queue.tick", "x", "bad task", "x", "1", "1", "0"]).code == "input")
assert(service.call(["queue.tick", "x", "task", "x", "1", "1"]).code == "operation")
'''


def exercise(cli, provider, root, addresses):
    private = root / "provider"
    private.mkdir(mode=0o700)
    service = Path(shutil.copy2(provider, private))
    config = private / "kscript-services.json"
    config.touch(mode=0o600)
    env = dict(os.environ, PATH="", KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    commands = {}

    def run(args, error=None):
        result = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=30)
        if error:
            assert result.returncode and error.encode() in result.stdout + result.stderr, result
        else:
            assert not result.returncode, result
        return result

    for name, code in (("worker", WORKER), ("scheduler", SCHEDULER), ("produce", PRODUCER),
                       ("stop", STOP), ("check", CHECK)):
        app = root / name
        app.mkdir()
        deps = {}
        for lib in ("service", "queue"):
            package = "kscript-" + lib
            shutil.copytree(LIBRARIES / package, app / package)
            deps["kscript/" + lib] = {"path": package}
        manifest = app / "kscript.json"
        spec = {"schemaVersion": 1, "dependencies": deps}
        manifest.write_text(json.dumps(spec), encoding="utf-8")
        source = app / "main.test.kscript"
        source.write_text(IMPORT + code, encoding="utf-8")
        run([cli, "lock", source], error="KS_GRANT")
        deps["kscript/queue"]["service"] = True
        manifest.write_text(json.dumps(spec), encoding="utf-8")
        run([cli, "lock", source])
        if name == "worker":
            for expression, error in [
                ('queue.worker("q", pollMilliseconds: 9)', "KS_REFINEMENT"),
                ('queue.worker("q", pollMilliseconds: 1001)', "KS_REFINEMENT"),
                ('queue.worker("q", maxIdlePolls: 0)', "KS_REFINEMENT"),
                ('queue.worker("q", leaseSeconds: 0)', "KS_REFINEMENT"),
                ('queue.stop("bad name")', "KS_SLUG"),
                ('queue.runSchedule("q", "task", "x", 1, maxTicks: 86401)', "KS_REFINEMENT"),
            ]:
                source.write_text(IMPORT + "echo " + expression, encoding="utf-8")
                run([cli, "check", source, "--locked"], error=error)
            source.write_text(IMPORT + code, encoding="utf-8")
        run([cli, "check", source, "--locked"])
        binary = app / ("run.exe" if os.name == "nt" else "run")
        run([cli, "build", source, "--out", binary, "--locked"])
        commands[name] = ([cli, "run", source], [binary])

    # A bad or unreachable address ends the call and is shown to nobody.
    for address in ("postgresql://jobs:hush-hush@ss@127.0.0.1:9/app", "postgresql://jobs:hush-hush@127.0.0.1:9/app"):
        config.write_text(json.dumps({"jobs": address}), encoding="utf-8")
        for native in (False, True):
            result = run(commands["produce"][native] + ["--service", service], error="KS_")
            assert b"hush" not in result.stdout + result.stderr, result

    for place, native in product(places(private, addresses), (False, True)):
        store = Store(place)

        def command(name, granted=True):
            return commands[name][native] + (["--service", service] if granted else []) + ([] if native else ["--locked"])

        config.write_text("{}", encoding="utf-8")
        for name in ("worker", "scheduler", "stop"):
            run(command(name, granted=False), error="KS_GRANT")
            run(command(name), error="KS_THROW")
        assert not store.exists()
        store.write(config)

        with ExitStack() as stack:
            def start(name):
                process = stack.enter_context(subprocess.Popen(
                    command(name), cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
                stack.callback(process.kill)
                return process

            def wait_for(process, queue, count):
                until = time.monotonic() + 10
                while time.monotonic() < until:
                    if process.poll() is not None:
                        raise AssertionError(("early exit", process.communicate()))
                    if store.exists() and store.rows(f"SELECT count(*) FROM jobs WHERE name='{queue}'") == [(str(count),)]:
                        return
                    time.sleep(0.01)
                raise AssertionError(("missing deliveries", queue, count))

            worker = start("worker")
            wait_for(worker, "events", 1)
            run(command("produce"))
            scheduler = start("scheduler")
            wait_for(worker, "handled", 2)
            assert store.rows("SELECT attempts FROM jobs WHERE lease_hash IS NOT NULL") == [("2",)]
            assert store.rows("SELECT payload FROM jobs WHERE name='handled'") == [
                ('$(echo "data") ; queue.stop("reports") 雪',)] * 2
            run(command("stop"))
            for process, expected in ((worker, "finished"), (scheduler, "2")):
                out, err = process.communicate(timeout=5)
                assert not process.returncode and not re.search(rb"[a-f0-9]{64}", out + err), (out, err)
                assert (out.decode().strip() if native else json.loads(out)["result"]["output"]) == expected

        assert store.rows("SELECT payload,attempts,lease_hash FROM jobs WHERE name='reports' ORDER BY id") == [
            ("fail", "2", ""), ("pending", "0", "")]
        start_time = time.monotonic()
        run(command("check"))
        assert time.monotonic() - start_time >= 0.1
        store.drop()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory).resolve(), sys.argv[3:])
    print("Locked VM and standalone workers passed polling, retries, scheduling, graceful stop and grant checks")
