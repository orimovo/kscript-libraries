"""Run job batches, failed jobs and their reasons on the VM and standalone, then with workers
that are killed at any moment.

Run with python3 -B tests/queue_insight.py /path/to/kscript /path/to/kscript-services [postgresql://...].
The queue is a private SQLite file, the disposable PostgreSQL database and the Redis of redis_server.py,
beside each other, each with a process and a folder of its own.
"""

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time

from provider_store import Store, places


LIBS = Path(__file__).resolve().parents[1] / "libraries"
TESTS = Path(__file__).resolve().parent
NAMES = ("job", "worker", "queue", "calendar", "convert", "json", "csv", "service")
GRANTED = ("job", "worker", "queue")
JOBS = 40
HEAD = '''import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/worker" as worker
queue Letters {}
queue Imports(retries: 3, backoff: 0s, lease: 2s, deadLetter: Letters) {}
queue Reports(retries: 100, backoff: 0s, lease: 2s) {}
job Import(queues: [Imports]) {
    file: int
    fn handle(item: Import): bool {
        let trace = queue.enqueue("ran", "{item.file}")
        // Give the test time to kill the worker inside a job.
        let rest = queue.next(queue.worker("nothing", pollMilliseconds: 20, maxIdlePolls: 2))
        if item.file % 10 == 0 => throw Broken "file {item.file}"
        return true
    }
}
job Report(queues: [Reports]) {
    batch: string
    fn handle(item: Report): bool { return queue.enqueue("reported", item.batch) > 0 }
}
'''
SEND = HEAD + f'''
var jobs = []
for file in 0..{JOBS} {{ jobs = jobs->push(Import->prepare(file: file)) }}
let state = job.batch("crashes", jobs, whenFinished: Report->prepare(batch: "crashes"))
echo state.total
'''
WORK = HEAD + '''
while true {
    let imported = worker(queue: Imports, jobs: [Import], pollMilliseconds: 50, maxIdlePolls: 1) { }
    let state = job.progress("crashes")
    if state != null and state.finished {
        // Longer than the lease, so the report of a killed worker is taken over.
        let reported = worker(queue: Reports, jobs: [Report], pollMilliseconds: 250, maxIdlePolls: 12) { }
        if reported.status == worker.Status.idle => break
    }
}
'''
TAKE = HEAD + '''
while true {
    let left = worker(queue: Imports, jobs: [Import], maxIdlePolls: 1) { }
    if left.status == worker.Status.idle => break
}
'''
CHECK = HEAD + f'''
let state = job.progress("crashes")
assert(state?.total == {JOBS} and state?.waiting == 0 and state?.finished == true)
echo "{{state?.failed}} {{Imports->failures(limit: 100).length}}"
'''
ENDING = '''import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/worker" as worker
queue Single(retries: 1, backoff: 0s) {}
job Refuse(queues: [Single]) {
    n: int
    fn handle(item: Refuse): bool => false
}
'''
BEGIN = ENDING + 'echo job.batch("ending", [Refuse->prepare(n: 1), Refuse->prepare(n: 2)]).waiting'
STEP = ENDING + 'echo worker(queue: Single, jobs: [Refuse], maxIdlePolls: 1) { }.code'
HALT = ENDING + 'echo queue.stop(Single.name)'
RESUME = ENDING + 'echo queue.resume(Single.name)'
ASK = ENDING + 'let state = job.progress("ending")\necho "{state?.waiting} {state?.done} {state?.failed}"'
DROP = ENDING + 'echo job.forgetBatch("ending")'
CLOSING = ENDING + 'echo job.batch("closing", [Refuse->prepare(n: 1)], whenFinished: Refuse->prepare(n: 2)).waiting'
CLOSED = ENDING + 'let state = job.progress("closing")\necho "{state?.finished} {state?.failed}"'
MANY = HEAD + 'echo "{Imports->failures(limit: 1).length} {queue.failed("letters")}"'
FAILING = ENDING + 'echo Single->rerunAll()'
# A provider that stops at the first call with these texts until the test says go.
RELAY = '''#!PYTHON -IS
from pathlib import Path
import struct, subprocess, sys, time
here = Path(__file__).parent
real = subprocess.Popen([SERVICE], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def frame(source):
    size = source.read(4)
    return size + source.read(struct.unpack("<I", size)[0]) if size else b""
while request := frame(sys.stdin.buffer):
    if all(text in request for text in (here / "stop").read_bytes().split()):
        (here / "reached").touch()
        while not (here / "go").exists():
            time.sleep(0.01)
    if (here / "older").exists() and b"ks-lane-" in request:
        request = request.replace(b"queue.poll", b"queue.none")
    real.stdin.write(request)
    real.stdin.flush()
    sys.stdout.buffer.write(frame(real.stdout))
    sys.stdout.buffer.flush()
'''


def exercise(cli, provider, root, place):
    private = root / "provider"
    private.mkdir(mode=0o700)
    service = Path(shutil.copy2(provider, private))

    def warm(program):
        # macOS checks a fresh copy at its first start, which can take longer than a host call may.
        subprocess.run([program], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)

    warm(service)
    config = private / "kscript-services.json"
    config.touch(mode=0o600)
    env = dict(os.environ, PATH="", KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")

    def run(args, cwd, error=None):
        result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=300)
        if error:
            assert result.returncode and error.encode() in result.stdout + result.stderr, (args, result)
        else:
            assert not result.returncode, (args, result)
        return result.stdout.decode("utf-8")

    def program(name, text):
        folder = root / name
        folder.mkdir()
        deps = {}
        for lib in NAMES:
            shutil.copytree(LIBS / f"kscript-{lib}", folder / f"kscript-{lib}")
            deps["kscript/" + lib] = {"path": "kscript-" + lib, **({"service": True} if lib in GRANTED else {})}
        (folder / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
        source = folder / "main.test.kscript"
        source.write_text(text, encoding="utf-8")
        run([cli, "lock", source], folder)
        binary = folder / ("run.exe" if os.name == "nt" else "run")
        run([cli, "build", source, "--out", binary, "--locked"], folder)
        return folder, source, binary

    def store():
        used.append(Store(place or private).write(config))
        return used[-1]

    used = []
    for name in ("queue-insight", "queue-waiting", "job-batch", "job-chain"):
        folder, source, binary = program(name, (TESTS / f"{name}.test.kscript").read_text(encoding="utf-8"))
        for native, command in enumerate(([cli, "run", source], [binary])):
            flags = [] if native else ["--locked"]
            made = store()
            run(command + flags, folder, error="KS_GRANT")
            assert not made.exists()
            run(command + ["--service", service] + flags, folder)

    if os.name != "nt":
        def meanwhile(command, cwd, stop, change, older=False):
            """Run a program, and `change` while it waits for its first call that has the texts in `stop`.

            An `older` provider does not know a claim that depends on another queue.
            """
            folder = Path(tempfile.mkdtemp(dir=root))
            relay = folder / "kscript-services"
            relay.write_text(RELAY.replace("PYTHON", sys.executable).replace("SERVICE", repr(str(service))), encoding="utf-8")
            relay.chmod(0o700)
            warm(relay)
            (folder / "stop").write_text(stop, encoding="utf-8")
            if older:
                (folder / "older").touch()
            waiting = subprocess.Popen([command, "--service", relay], cwd=cwd, env=env, stdout=subprocess.PIPE)
            try:
                limit = time.monotonic() + 30
                while not (folder / "reached").exists():
                    assert waiting.poll() is None and time.monotonic() < limit
                    time.sleep(0.01)
                change()
            finally:
                (folder / "go").touch()
                answer = waiting.communicate(timeout=60)[0]
            assert waiting.returncode == 0
            return answer.decode("utf-8").split()

        # A stop between the two places where a worker looks: it gets no job of the batch either.
        db = store()
        folder, _, begin = program("begin", BEGIN)
        _, _, step = program("step", STEP)
        _, _, halt = program("halt", HALT)
        _, _, resume = program("resume", RESUME)
        assert run([begin, "--service", service], folder).strip() == "2"
        meanwhile(step, folder, "ks-lane-single", lambda: run([halt, "--service", service], folder))
        assert db.rows("SELECT count(*), sum(attempts) FROM jobs WHERE name = 'ks-lane-single'") == [("2", "0")]
        assert run([resume, "--service", service], folder).strip() == "true"
        assert meanwhile(step, folder, "queue.poll", lambda: None, older=True) == ["failed"]

        # The batch ends, and its marks go, between two looks of one `progress` call.
        db = store()
        _, _, ask = program("ask", ASK)
        assert run([begin, "--service", service], folder).strip() == "2"
        assert run([step, "--service", service], folder).strip() == "failed"
        answer = meanwhile(ask, folder, "queue.failed ks-lost-", lambda: run([step, "--service", service], folder))
        assert answer == ["0", "0", "2"], answer

        # The same, and somebody forgets the batch as well: then there is none.
        db = store()
        _, _, drop = program("drop", DROP)
        assert run([begin, "--service", service], folder).strip() == "2"
        assert run([step, "--service", service], folder).strip() == "failed"

        def end():
            run([step, "--service", service], folder)
            assert run([drop, "--service", service], folder).strip() == "true"

        answer = meanwhile(ask, folder, "queue.failed ks-lost-", end)
        assert answer == ["null", "null", "null"], answer

        # A worker stops between the last mark and the last job of the batch. Whoever hears that the
        # batch has finished can count on that job, even when no worker comes back.
        db = store()
        folder, _, begin = program("closing", CLOSING)
        _, _, ask = program("closed", CLOSED)
        assert run([begin, "--service", service], folder).strip() == "1"

        def last():
            return db.rows("SELECT count(*) FROM jobs WHERE name = 'single'")[0][0]

        def look():
            assert last() == "0"
            assert run([ask, "--service", service], folder).split() == ["true", "1"]
            assert last() == "1", "a finished batch without its last job"

        meanwhile(step, folder, "queue.schedule ks-batch-", look)
        assert run([ask, "--service", service], folder).split() == ["true", "1"]
        assert last() == "1", "the last job is queued once"

        # Somebody deletes a failed job while all are run again. The others still are.
        folder, _, failing = program("failing", FAILING)
        db.rows("DELETE FROM jobs")
        db.add("single", "x", 150, attempts=1)

        def delete():
            db.rows("DELETE FROM jobs WHERE id = (SELECT id FROM jobs ORDER BY id LIMIT 1 OFFSET 49)")

        answer = meanwhile(failing, folder, "queue.inspectFailed single", delete)
        assert answer == ["149"], answer
        assert db.rows("SELECT count(*), sum(attempts) FROM jobs WHERE name = 'single'") == [("149", "0")]

    # Every letter is listed, however many there are.
    db = store()
    folder, _, many = program("many", MANY)
    assert run([many, "--service", service], folder).split() == ["0", "0"]
    letter = json.dumps({"queue": "imports", "job": "Import", "code": "threw", "attempts": 3, "error": "", "payload": "x"})
    db.add("letters", "kdead1:" + letter, 10001)
    assert run([many, "--service", service], folder).split() == ["1", "10001"]

    # Kill senders and workers at random moments. Nothing is lost, nothing is counted twice, the
    # last job is queued once, and every failed job is there with its reason.
    db = store()
    folder, _, send = program("send", SEND)
    _, _, work = program("work", WORK)
    _, _, take = program("take", TAKE)
    _, _, check = program("check", CHECK)
    chance = random.Random(7)
    kills = Counter()
    for part in range(3):
        sender = subprocess.Popen([send, "--service", service], cwd=folder, env=env, stdout=subprocess.DEVNULL)
        time.sleep(chance.uniform(0.02, 0.08))
        kills["sender"] += sender.poll() is None
        sender.kill()
        sender.wait()
    assert run([send, "--service", service], folder).strip() == str(JOBS)
    workers = []
    try:
        for _ in range(3):
            workers.append(subprocess.Popen([work, "--service", service], cwd=folder, env=env))
        for _ in range(12):
            time.sleep(chance.uniform(0.1, 0.4))
            victim = chance.randrange(3)
            kills["worker"] += workers[victim].poll() is None
            workers[victim].kill()
            workers[victim].wait()
            workers[victim] = subprocess.Popen([work, "--service", service], cwd=folder, env=env)
        for each in workers:
            assert each.wait(timeout=120) == 0
    finally:
        for each in workers:
            each.kill()
            each.wait()
    failed, letters = map(int, run([check, "--service", service], folder).split())
    # A worker that was killed after it counted its job still holds it for the rest of the lease,
    # and the others may have ended before that. The next worker removes it and runs nothing.
    # worker_deaths.py does this on purpose, for every place where a worker can die.
    done = db.rows("SELECT count(*) FROM jobs WHERE name = 'ran'")
    db.release()
    run([take, "--service", service], folder)
    assert db.rows("SELECT count(*) FROM jobs WHERE name = 'ran'") == done, "a finished job ran again"
    assert failed == letters
    ran = Counter(text for (text,) in db.rows("SELECT payload FROM jobs WHERE name='ran'"))
    reasons = Counter()
    for (text,) in db.rows("SELECT payload FROM jobs WHERE name='letters'"):
        letter = json.loads(text.removeprefix("kdead1:"))
        file = json.loads(letter["payload"].split(":", 2)[2])["file"]
        assert reasons[file] == 0, "one letter for each failed job"
        reasons[file] += 1
        assert letter["code"] in ("threw", "lost") and letter["attempts"] == 3, letter
        assert letter["code"] == "lost" or file % 10 == 0, letter
    left = dict(db.rows("SELECT name, count(*) FROM jobs WHERE name LIKE 'ks-%' OR name IN ('imports','reports') GROUP BY name"))
    reported = db.rows("SELECT count(*) FROM schedules")
    assert set(ran) == {str(file) for file in range(JOBS)}, "every job ran"
    assert set(range(0, JOBS, 10)) <= set(reasons), "every failing job is kept"
    # The plan, the mark that all jobs were sent, and the end. No job and no mark is left behind.
    assert left == {"ks-batch-crashes": "3"}, left
    assert reported == [("1",)]
    for each in used:
        each.drop()
    print(f"Batches, waiting and failed jobs and reasons passed in {place.split(':')[0] if place else 'a file'} on the VM and standalone, with {kills['sender']} senders and {kills['worker']} workers killed")


def alone(cli, provider, place):
    with tempfile.TemporaryDirectory() as directory:
        exercise(cli, provider, Path(directory).resolve(), place)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    stores = places(None, sys.argv[3:])
    with ProcessPoolExecutor(len(stores)) as pool:
        for done in [pool.submit(alone, Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), place) for place in stores]:
            done.result()
