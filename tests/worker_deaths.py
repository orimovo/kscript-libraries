"""Kill workers before each call that they make to the store, one after the other, then let other
workers go on. No waiting for time to pass: the test itself ends the leases of the dead.

Run with python3 -B tests/worker_deaths.py /path/to/kscript /path/to/kscript-services [postgresql://...].
"""

from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from provider_store import Store, places
from queue_insight import GRANTED, LIBS, NAMES


# More than the calls of one worker with one job, so that every place gets its own death.
BATCHES = 50
# How the job of a batch ends, and whether the last job forgets the batch.
KINDS = {"kept": ("Tough", "true"), "gone": ("Tough", "true"), "bad": ("Brittle", "false"), "lost": ("Brittle", "false")}
FORGETS = ("gone", "lost")
HEAD = '''import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/worker" as worker
queue Letters {}
queue Tough(retries: 3, backoff: 0s, lease: 1h, deadLetter: Letters) {}
queue Brittle(retries: 1, backoff: 0s, lease: 1h, deadLetter: Letters) {}
queue Final(retries: 3, backoff: 0s, lease: 1h) {}
job Part(queues: [Tough, Brittle]) {
    batch: slug, good: bool
    fn handle(item: Part): bool {
        let trace = queue.enqueue("ran", "part {item.batch}")
        return item.good
    }
}
job Single(queues: [Brittle]) {
    number: int
    fn handle(item: Single): bool => false
}
job Last(queues: [Final]) {
    batch: slug, forgets: bool
    fn handle(item: Last): bool {
        let trace = queue.enqueue("ran", "last {item.batch}")
        if item.forgets { let gone = job.forgetBatch(item.batch) }
        return true
    }
}
'''


SINGLES = HEAD + f'for number in 0..{BATCHES} {{ let id = Single->dispatch(number: number) }}'
LIST = HEAD + 'echo Brittle->failures(limit: 100).length'
AGAIN = HEAD + 'echo Brittle->rerunAll()'


def begin(kind):
    queue, good = KINDS[kind]
    forgets = "true" if kind in FORGETS else "false"
    return HEAD + f'''for number in 0..{BATCHES} {{
    let id: slug = "{kind}-{{number}}"
    let state = job.batch(id, [Part->prepare(batch: id, good: {good}, on: {queue})], whenFinished: Last->prepare(batch: id, forgets: {forgets}))
}}'''


def serve(queue, name, turns):
    return HEAD + f'''for turn in 0..{turns} {{
    let outcome = worker(queue: {queue}, jobs: [{name}], maxIdlePolls: 1) {{ }}
    if outcome.status == worker.Status.idle => break
}}'''


def ask(kind):
    return HEAD + f'''for number in 0..{BATCHES} {{
    let state = job.progress("{kind}-{{number}}")
    echo "{{state?.done}} {{state?.failed}} {{state?.finished}}"
}}'''


# A provider that stops before the call with the number in `turn`, until it is killed.
RELAY = '''#!PYTHON -IS
from pathlib import Path
import os, struct, subprocess, sys, time
here = Path(__file__).parent
real = subprocess.Popen([SERVICE], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def frame(source):
    size = source.read(4)
    return size + source.read(struct.unpack("<I", size)[0]) if size else b""
turn = int((here / "turn").read_text())
program = os.getppid()
while request := frame(sys.stdin.buffer):
    turn -= 1
    if not turn:
        fields, at = [], 4
        while at < len(request):
            size = struct.unpack("<I", request[at:at + 4])[0]
            fields.append(request[at + 4:at + 4 + size].decode())
            at += 4 + size
        (here / "reached.new").write_text(" ".join(fields[:2]))
        (here / "reached.new").rename(here / "reached")
        while os.getppid() == program and not (here / "go").exists():
            time.sleep(0.01)
        if os.getppid() != program:
            break
    real.stdin.write(request)
    real.stdin.flush()
    sys.stdout.buffer.write(frame(real.stdout))
    sys.stdout.buffer.flush()
'''


def exercise(cli, provider, root, place):
    private = root / "provider"
    private.mkdir(mode=0o700)
    service = Path(shutil.copy2(provider, private))
    relay = root / "relay" / "kscript-services"
    relay.parent.mkdir()
    relay.write_text(RELAY.replace("PYTHON", sys.executable).replace("SERVICE", repr(str(service))), encoding="utf-8")
    relay.chmod(0o700)
    turns, reached = relay.with_name("turn"), relay.with_name("reached")
    turns.write_text("0")
    # macOS checks a fresh copy at its first start, which can take longer than a host call may.
    for each in (service, relay):
        subprocess.run([each], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    config = private / "kscript-services.json"
    config.touch(mode=0o600)
    db = Store(place or private).write(config)
    env = dict(os.environ, PATH="", KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    folder = root / "app"
    folder.mkdir()
    deps = {}
    for lib in NAMES:
        shutil.copytree(LIBS / f"kscript-{lib}", folder / f"kscript-{lib}")
        deps["kscript/" + lib] = {"path": "kscript-" + lib, **({"service": True} if lib in GRANTED else {})}
    (folder / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")

    def run(*args):
        done = subprocess.run(args, cwd=folder, env=env, capture_output=True, timeout=300)
        assert not done.returncode, (args, done)
        return done.stdout.decode("utf-8")

    def program(name, text):
        source = folder / f"{name}.test.kscript"
        source.write_text(text, encoding="utf-8")
        run(cli, "lock", source)
        run(cli, "build", source, "--out", folder / name, "--locked")
        return folder / name

    def stops(command, meanwhile=None):
        """One worker stops before its first call, the next before its second, until one gets
        through. Each dies there, or goes on after `meanwhile`."""
        go, calls = relay.with_name("go"), []
        for turn in range(1, BATCHES):
            turns.write_text(str(turn))
            reached.unlink(missing_ok=True)
            go.unlink(missing_ok=True)
            worker = subprocess.Popen([command, "--service", relay], cwd=folder, env=env)
            try:
                limit = time.monotonic() + 60
                while worker.poll() is None and not reached.exists():
                    assert time.monotonic() < limit
                    time.sleep(0.002)
                if not reached.exists():
                    assert worker.returncode == 0
                    return calls
                calls.append(reached.read_text())
                if meanwhile:
                    meanwhile()
                    go.touch()
                    worker.wait(timeout=60)
            finally:
                worker.kill()
                worker.wait()
        raise AssertionError("more calls than batches")

    one = {queue: program(f"one-{queue.lower()}", serve(queue, "Part", 1)) for queue in ("Tough", "Brittle")}
    rest = {queue: program(f"rest-{queue.lower()}", serve(queue, "Part", 1000)) for queue in ("Tough", "Brittle")}
    last, lasts = program("last", serve("Final", "Last", 1)), program("lasts", serve("Final", "Last", 1000))

    def serve_all(queue):
        for command in (lasts, rest[queue], lasts):
            run(command, "--service", service)

    def ended(kind, ends=()):
        """Every batch ended as it should, and nothing is left of it."""
        queue, good = KINDS[kind]
        states = run(asks[kind], "--service", service).splitlines()
        assert set(states) == {"null null null" if kind in FORGETS else "1 0 true" if good == "true" else "0 1 true"}, states
        left = dict(db.rows("SELECT name, count(*) FROM jobs WHERE name <> 'ran' GROUP BY name"))
        # One letter for each failed job, one note for each forgotten batch, three records for the others.
        expected = {} if good == "true" else {"letters": str(BATCHES)}
        expected |= {"ks-past": str(BATCHES)} if kind in FORGETS else {f"ks-batch-{kind}-{number}": "3" for number in range(BATCHES)}
        assert left == expected, left
        # The last job is queued once. It runs again only when its own worker died after it ran.
        again = len(ends) - ends.index("queue.enqueue ran") - 1 if ends else 0
        ran = [text.split() for (text,) in db.rows("SELECT payload FROM jobs WHERE name = 'ran' ORDER BY id")]
        assert sum(what == "last" for what, _ in ran) == BATCHES + again
        db.rows("DELETE FROM jobs")
        return ran

    asks = {kind: program(f"ask-{kind}", ask(kind)) for kind in KINDS}
    places_seen = 0
    for kind, (queue, good) in KINDS.items():
        begins = program(f"begin-{kind}", begin(kind))
        run(begins, "--service", service)
        calls = stops(one[queue])
        # The others go on while the dead still hold their jobs, and only then come to these.
        run(lasts, "--service", service)
        db.release()
        run(rest[queue], "--service", service)
        ends = stops(last) if kind in FORGETS else []
        db.release()
        serve_all(queue)
        ran = ended(kind, ends)
        # The first of these workers died before they had a job, and left it to the next.
        calls = calls[calls.index("queue.enqueue ran"):]
        for number in range(BATCHES):
            order = [what for what, batch in ran if batch == f"{kind}-{number}"]
            # With one attempt, a worker that died before the job ran used it up.
            assert "part" in order or (queue == "Brittle" and number == 0), (kind, number, order)
            where = calls[number] if number < len(calls) else None
            assert "part" not in order[order.index("last"):], f"a job of the batch ran after the last job: {where}"
        places_seen += len(calls) + len(ends)

        # A worker that is only slow. Its lease runs out, another one takes its job and ends the
        # batch, and then it goes on. It may run the job once more, but nothing else changes.
        if kind in FORGETS:
            run(begins, "--service", service)

            def meanwhile():
                db.release()
                run(one[queue], "--service", service)
                run(last, "--service", service)

            places_seen += len(stops(one[queue], meanwhile))
            db.release()
            serve_all(queue)
            ended(kind)
    # A single job whose worker died between its letter and the end of the job is one failed job,
    # also when somebody looked while the dead worker still held it.
    look, again = program("look", LIST), program("again", AGAIN)
    run(program("singles", SINGLES), "--service", service)
    places_seen += len(stops(program("one-single", serve("Brittle", "Single", 1))))
    run(look, "--service", service)
    db.release()
    run(program("rest-single", serve("Brittle", "Single", 1000)), "--service", service)
    assert run(look, "--service", service).split() == [str(BATCHES)]
    assert run(again, "--service", service).split() == [str(BATCHES)]
    left = db.rows("SELECT name, payload FROM jobs WHERE name NOT LIKE 'ks-%'")
    assert len(left) == len(set(left)) == BATCHES and {name for name, _ in left} == {"brittle"}, left
    db.drop()
    print(f"Batches and failed jobs passed in {'PostgreSQL' if place else 'SQLite'} with workers that stopped at {places_seen} places")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    for place in places(None, sys.argv[3:]):
        with tempfile.TemporaryDirectory() as directory:
            exercise(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory).resolve(), place)
