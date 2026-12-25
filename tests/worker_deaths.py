"""Kill workers and senders before each call that they make to the store, one after the other, then let
others go on. No waiting for time to pass: the test itself ends the leases of the dead.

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
FIRST = HEAD + 'echo Brittle->failures(limit: 1).length'
AGAIN = HEAD + 'echo Brittle->rerunAll()'
# Two jobs whose workers died in the only attempt, the first after it wrote its letter.
LOST = HEAD + '''for number in 0..2 {
    let id = Single->dispatch(number: number)
    let held = queue.reserve("brittle", 3600)
    if held != null and number == 0 { assert(queue.bury(Brittle, held, {job: "Single", code: "failed"})) }
}'''
SAME = HEAD + '''let state = job.batch("same", [Part->prepare(batch: "same", good: true)], whenFinished: Last->prepare(batch: "same", forgets: false))'''
FORGET = HEAD + 'echo job.forgetBatch("same")'


def begin(kind):
    queue, good = KINDS[kind]
    forgets = "true" if kind in FORGETS else "false"
    return HEAD + f'''for number in 0..{BATCHES} {{
    let id: slug = "{kind}-{{number}}"
    let state = job.batch(id, [Part->prepare(batch: id, good: {good}, on: {queue})], whenFinished: Last->prepare(batch: id, forgets: {forgets}))
}}'''


def send(kind):
    """Send one batch of two jobs, with the number that waits in `todo`."""
    queue, good = KINDS[kind]
    return HEAD + f'''let todo = queue.reserve("todo")
let taken = todo == null ? false : queue.ack(todo)
let id: slug = "{kind}-{{todo?.payload}}"
let jobs = (0..2)->map(fn(number) => Part->prepare(batch: id, good: {good}, on: {queue}))
assert(job.batch(id, jobs, whenFinished: Last->prepare(batch: id, forgets: true)).total == 2)
'''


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

    def stop(command, turn, meanwhile=None):
        """This program stops before the call with this number, which is the answer, or null when it
        gets through. It dies there, or goes on after `meanwhile`."""
        go = relay.with_name("go")
        turns.write_text(str(turn))
        reached.unlink(missing_ok=True)
        go.unlink(missing_ok=True)
        process = subprocess.Popen([command, "--service", relay], cwd=folder, env=env, stdout=subprocess.DEVNULL)
        try:
            limit = time.monotonic() + 60
            while process.poll() is None and not reached.exists():
                assert time.monotonic() < limit
                time.sleep(0.002)
            if not reached.exists():
                assert process.returncode == 0
                return None
            call = reached.read_text()
            if meanwhile:
                meanwhile()
                go.touch()
                assert process.wait(timeout=60) == 0, call
            return call
        finally:
            process.kill()
            process.wait()

    def stops(command, meanwhile=None, before=lambda number: None):
        """One stops before its first call, the next before its second, until one gets through."""
        calls = []
        for turn in range(1, BATCHES):
            before(turn - 1)
            call = stop(command, turn, meanwhile)
            if call is None:
                return calls
            calls.append(call)
        raise AssertionError("more calls than batches")

    one = {queue: program(f"one-{queue.lower()}", serve(queue, "Part", 1)) for queue in ("Tough", "Brittle")}
    rest = {queue: program(f"rest-{queue.lower()}", serve(queue, "Part", 1000)) for queue in ("Tough", "Brittle")}
    last, lasts = program("last", serve("Final", "Last", 1)), program("lasts", serve("Final", "Last", 1000))

    def serve_all(queue):
        for command in (lasts, rest[queue], lasts):
            run(command, "--service", service)

    def ended(kind, ends=(), batches=BATCHES, parts=1):
        """Every batch ended as it should, and nothing is left of it."""
        queue, good = KINDS[kind]
        states = run(asks[kind], "--service", service).splitlines()
        assert set(states) == {"null null null" if kind in FORGETS else "1 0 true" if good == "true" else "0 1 true"}, states
        left = dict(db.rows("SELECT name, count(*) FROM jobs WHERE name <> 'ran' GROUP BY name"))
        # One letter for each failed job, one note for each forgotten batch, three records for the others.
        expected = {} if good == "true" else {"letters": str(batches * parts)}
        expected |= {"ks-past": str(batches)} if kind in FORGETS else {f"ks-batch-{kind}-{number}": "3" for number in range(BATCHES)}
        assert left == expected, left
        # The last job is queued once. It runs again only when its own worker died after it ran.
        again = len(ends) - ends.index("queue.enqueue ran") - 1 if ends else 0
        ran = [text.split() for (text,) in db.rows("SELECT payload FROM jobs WHERE name = 'ran' ORDER BY id")]
        assert sum(what == "last" for what, _ in ran) == batches + again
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
        calls = calls[calls.index(f"queue.poll ks-lane-{queue.lower()}") + 1:]
        for number in range(BATCHES):
            order = [what for what, batch in ran if batch == f"{kind}-{number}"]
            # With one attempt, a worker that died before the job ran used it up.
            assert "part" in order or (queue == "Brittle" and number <= calls.index("queue.enqueue ran")), (kind, number, order)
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

            # A sender that is only slow. The workers finish its batch, and the last job forgets it,
            # before `batch` returns. That is no error, and nothing of the batch stays.
            sends = program(f"send-{kind}", send(kind))

            def number(each):
                db.rows("DELETE FROM jobs WHERE name = 'todo'")
                db.add("todo", str(each), 1)

            def orders():
                db.release()
                serve_all(queue)
                found = {}
                for what, batch in ended(kind, (), len(sent) + 1, 2):
                    found.setdefault(batch, []).append(what)
                return list(found.values())

            sent = stops(sends, lambda: serve_all(queue), number)
            assert all(order == ["part", "part", "last"] for order in orders())
            places_seen += len(sent)

            # A sender that died when all jobs were queued, before it kept that. The second call is
            # slow, and workers finish the good batch before it sends the jobs again. Of the bad one
            # they finish one job, and that runs again, because a dead worker holds the other one.
            kept = f"queue.enqueue ks-batch-{kind}-"
            plan, last_kept = (at + 1 for at, call in enumerate(sent) if call.startswith(kept))

            def before(each):
                run(rest[queue], "--service", service)
                db.release()
                serve_all(queue)
                number(each)
                assert stop(sends, last_kept).startswith(kept)
                db.release()
                number(each)

            def after():
                # The second call reads the plan once more before it keeps it. A batch that was
                # forgotten before that would be a new one.
                if int(turns.read_text()) <= plan + 1:
                    return
                if good == "true":
                    serve_all(queue)
                else:
                    run(one[queue], "--service", service)
                    db.hold(f"ks-lane-{queue.lower()}")

            sent = stops(sends, after, before)
            places_seen += len(sent)
            run(rest[queue], "--service", service)
            found = orders()
            # A job that ended while it was sent again can run once more, but not after the last.
            assert all(order[-1] == "last" and order.count("last") == 1 for order in found), found
            assert good == "false" or all(len(order) == 3 for order in found), found

            # A first sender that is only slow, beside a second call that sends all. What the first
            # one still sends has ended, so nobody runs it.
            def second():
                # Before the first one kept the plan, its batch is a new one.
                if int(turns.read_text()) > plan:
                    number(int(turns.read_text()) - 1)
                    run(sends, "--service", service)
                    serve_all(queue)

            sent = stops(sends, second, number)
            places_seen += len(sent)
            assert all(order == ["part", "part", "last"] for order in orders())

    # Two people forget a batch, and its ID is used again before the slower one ends. It removes
    # nothing of the new batch, so that its last job runs too.
    same, forget = program("same", SAME), program("forget", FORGET)

    def again_same():
        run(forget, "--service", service)
        run(same, "--service", service)

    for turn in range(1, 100):
        db.rows("DELETE FROM jobs")
        run(same, "--service", service)
        serve_all("Tough")
        call = stop(forget, turn, again_same)
        if call is None:
            break
        serve_all("Tough")
        ran = [text for (text,) in db.rows("SELECT payload FROM jobs WHERE name = 'ran' ORDER BY id")]
        assert ran == ["part same", "last same"] * 2, (call, ran)
        places_seen += 1
    assert call is None
    db.rows("DELETE FROM jobs")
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

    # Two people run the failed jobs again at once, right after the leases of the dead are over.
    # Each job is queued once, or still listed, and never both.
    lose = program("lose", LOST)
    for turn in range(1, 100):
        db.rows("DELETE FROM jobs")
        run(lose, "--service", service)
        run(look, "--service", service)
        db.release()
        call = stop(again, turn, lambda: run(again, "--service", service))
        if call is None:
            break
        listed = int(run(look, "--service", service))
        queued = [payload for (payload,) in db.rows("SELECT payload FROM jobs WHERE name = 'brittle'")]
        assert len(set(queued)) == len(queued) and len(queued) + listed == 2, (call, queued, listed)
        places_seen += 1
    assert call is None
    # A job without a reason does not make the listing read every letter.
    first = program("first", FIRST)
    letter = json.dumps({"queue": "brittle", "job": "Single", "code": "failed", "attempts": 1, "error": "", "payload": "x"})
    db.rows("DELETE FROM jobs")
    db.add("brittle", "a job", 1, attempts=1)
    db.add("letters", "kdead1:" + letter, 300, attempts=1)
    assert stop(first, 100) is None, "a listing of one job makes 100 calls"
    db.drop()
    print(f"Batches and failed jobs passed in {place.split(':')[0] if place else 'a file'} with programs that stopped at {places_seen} places")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    for place in places(None, sys.argv[3:]):
        with tempfile.TemporaryDirectory() as directory:
            exercise(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory).resolve(), place)
