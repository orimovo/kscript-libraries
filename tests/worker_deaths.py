"""Kill workers and senders before each call that they make to the store, one after the other, then let
others go on. The test itself ends the leases of the dead, so it hardly waits.

Run with python3 -B tests/worker_deaths.py /path/to/kscript /path/to/kscript-services [postgresql://...] [--only=PART].
Without `--only` every part runs. `--list` alone names them. The parts run beside each other,
each in a store of its own, see BESIDE.
"""

from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import fcntl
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
# The places where programs stop in one store, over all parts. With fewer, a death was left out.
PLACES = 1012
# The least that each part has in one store. A run of one part checks its own share, and
# together they are PLACES, so the named runs of CI miss no death either.
LEAST = {
    "aged-once": 0,
    "aged-while-run": 12,
    "bad": 43,
    "counted-brittle": 14,
    "counted-tough": 20,
    "forgotten-brittle": 14,
    "forgotten-by-the-dead": 38,
    "forgotten-tough": 14,
    "forgotten-twice": 38,
    "gone": 70,
    "gone-second-call": 36,
    "gone-slow-sender": 35,
    "gone-slow-worker": 36,
    "gone-two-senders": 35,
    "kept": 33,
    "late-part": 1,
    "late-worker": 1,
    "listed-forget": 34,
    "listed-rerun": 34,
    "listed-while-moved": 21,
    "long-list": 0,
    "lost": 78,
    "lost-second-call": 36,
    "lost-slow-sender": 35,
    "lost-slow-worker": 46,
    "lost-two-senders": 35,
    "oldest-again": 55,
    "other-jobs-failures": 15,
    "other-jobs-forget": 35,
    "other-jobs-rerun": 39,
    "refused-forget": 8,
    "refused-rerun": 8,
    "removed-while-run": 15,
    "removed-while-run-alone": 13,
    "run-again-twice": 55,
    "single-job": 10,
    "used-up": 0,
}
assert sum(LEAST.values()) == PLACES
# How many parts run at once. Each has a process and a folder of its own, and a new store.
# A part mostly waits for its programs, so there are more parts than the four CPUs of a runner.
BESIDE = 12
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
# A job of a queue without a dead-letter queue, whose letter stays with it.
LOST_ALONE = HEAD + '''let sent = queue.enqueue("final", "x", maxAttempts: 1)
let held = queue.reserve("final", 3600)
assert(held != null and queue.bury(Final, held, {job: "", code: "failed"}) and queue.ack(held))'''
TAKE = HEAD + '''let held = queue.reserve("letters", 3600)
assert(held != null and held.payload->startsWith("kdead1:") and queue.ack(held))'''
# Two letters in the dead-letter queue, with a job behind each that is no letter.
MIXED = HEAD + '''for number in 0..2 {
    let id = Single->dispatch(number: number)
    let held = queue.reserve("brittle", 3600)
    if held != null { assert(queue.bury(Brittle, held, {job: "Single", code: "failed"}) and queue.ack(held)) }
    let other = queue.enqueue("letters", "other {number}", maxAttempts: 1 + 2 * number)
}'''
DRAIN = HEAD + '''while true {
    let held = queue.reserve("letters")
    if held == null => break
    echo "{held.payload->slice(0, 7)} {held.attempts}"
}'''
SAME = HEAD + '''let state = job.batch("same", [Part->prepare(batch: "same", good: true)], whenFinished: Last->prepare(batch: "same", forgets: false))'''
FORGET = HEAD + 'echo job.forgetBatch("same")'
SAID = HEAD + 'let state = job.progress("same")\necho "{state?.done} {state?.finished}"'
# What somebody leaves who dies between the note of a forgotten batch and the end of its plan.
NOTE = HEAD + '''let row = queue.failedIds("ks-batch-same")[0]
assert(queue.keep("ks-past", "{row}:0", "{row}") != null)'''
ALL = HEAD + 'for item in Brittle->failures(limit: 100) { echo item.id }'
PAGES = HEAD + '''var after = 0
while true {
    let page = Brittle->failures(after: after, limit: 1)
    if page.length == 0 => break
    after = page[0].id
    echo after
}'''
# Somebody is moving each failed job right now.
MOVING = HEAD + '''for id in queue.failedIds("brittle") {
    assert(queue.enqueue("ks-move-{id}", "", maxAttempts: 100, key: "move") > 0 and queue.reserve("ks-move-{id}", 30) != null)
}'''
SEEN = HEAD + 'let seen = queue.enqueue("seen", "{Brittle->failures(limit: 100).length}")'
OLDEST = HEAD + 'for id in queue.failedIds("brittle", limit: 1) { echo Brittle->rerun(id) }'


def pair(queue):
    return HEAD + f'''let jobs = (0..2)->map(fn(number) => Part->prepare(batch: "pair", good: true, on: {queue}))
let state = job.batch("pair", jobs, whenFinished: Last->prepare(batch: "pair", forgets: false))'''


def click(verb, queue="Brittle"):
    """Run again or remove each failed job whose number waits in `todo`."""
    return HEAD + f'''while true {{
    let todo = queue.reserve("todo")
    if todo == null => break
    let taken = queue.ack(todo)
    let done = {queue}->{verb}(todo.payload->toInt(0))
    echo done
    let said = queue.enqueue("said", "{{done}}")
}}'''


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
import os, struct, sys, time
# This relay starts thousands of times. Use pipes directly to keep startup small.
read, send = os.pipe()
receive, write = os.pipe()
pid = os.posix_spawn(SERVICE, [SERVICE], os.environ, file_actions=[
    (os.POSIX_SPAWN_DUP2, read, 0), (os.POSIX_SPAWN_DUP2, write, 1)])
os.close(read)
os.close(write)
outgoing, incoming = os.fdopen(send, "wb"), os.fdopen(receive, "rb")
os.chdir(os.path.dirname(__file__))
def frame(source):
    size = source.read(4)
    return size + source.read(struct.unpack("<I", size)[0]) if size else b""
with open("turn") as count:
    turn = int(count.read())
calls = open("calls", "a", buffering=1)
program = os.getppid()
while request := frame(sys.stdin.buffer):
    turn -= 1
    fields, at = [], 4
    while at < len(request):
        size = struct.unpack("<I", request[at:at + 4])[0]
        fields.append(request[at + 4:at + 4 + size].decode())
        at += 4 + size
    call = " ".join(fields[:2])
    calls.write(call + "\\n")
    if not turn:
        with open("reached.new", "w") as reached:
            reached.write(call)
        os.rename("reached.new", "reached")
        while os.getppid() == program and not os.path.exists("go"):
            time.sleep(0.002)
        if os.getppid() != program:
            break
    outgoing.write(request)
    outgoing.flush()
    sys.stdout.buffer.write(frame(incoming))
    sys.stdout.buffer.flush()
outgoing.close()
os.waitpid(pid, 0)
'''


def prepare(cli, provider, root):
    """The private provider, relay and app used by one process."""
    private, folder = root / "provider", root / "app"
    service, relay = private / provider.name, root / "relay" / "kscript-services"
    if folder.exists():
        return private, service, relay, folder
    private.mkdir(parents=True, mode=0o700)
    shutil.copy2(provider, service)
    relay.parent.mkdir()
    relay.write_text(RELAY.replace("PYTHON", sys.executable).replace("SERVICE", repr(str(service))), encoding="utf-8")
    relay.chmod(0o700)
    relay.with_name("turn").write_text("0")
    # macOS checks a fresh copy at its first start, which can take longer than a host call may.
    for each in (service, relay):
        subprocess.run([each], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    (private / "kscript-services.json").touch(mode=0o600)
    folder.mkdir()
    deps = {}
    for lib in NAMES:
        shutil.copytree(LIBS / f"kscript-{lib}", folder / f"kscript-{lib}")
        deps["kscript/" + lib] = {"path": "kscript-" + lib, **({"service": True} if lib in GRANTED else {})}
    (folder / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    return private, service, relay, folder


def exercise(cli, provider, root, place, name=None):
    """Run one part in a new store, and return at how many places programs stopped. Without a name,
    return the names of the parts."""
    def run(*args):
        done = subprocess.run(args, cwd=folder, env=env, capture_output=True, timeout=300)
        assert not done.returncode, (args, done)
        return done.stdout.decode("utf-8")

    def program(name, text):
        # Only the immutable standalone is shared. Each process still builds in
        # its own app and supplies its own provider, config and store at runtime.
        shared = root.parent / "programs" / name
        with shared.with_suffix(".test.kscript").open("a+", encoding="utf-8") as source:
            fcntl.flock(source, fcntl.LOCK_EX)
            if shared.exists():
                source.seek(0)
                assert source.read() == text, f"two programs are called {name}"
            else:
                local = folder / f"{name}.test.kscript"
                local.write_text(text, encoding="utf-8")
                run(cli, "lock", local)
                run(cli, "build", local, "--out", folder / name, "--locked")
                source.write(text)
                (folder / name).rename(shared)
        return shared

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
                # An error of a built program does not name the call. The last one here is it.
                assert process.returncode == 0, (turn, relay.with_name("calls").read_text().splitlines()[-3:])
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

    def serve_all(queue):
        for command in (lasts, rest[queue], lasts):
            run(command, "--service", service)

    def ended(kind, ends=(), batches=BATCHES, parts=1):
        """Every batch ended as it should, and nothing is left of it."""
        queue, good = KINDS[kind]
        states = run(program(f"ask-{kind}", ask(kind)), "--service", service).splitlines()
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

    def ends_as(kind):
        queue, good = KINDS[kind]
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
        return len(calls) + len(ends)

    def slow_worker(kind):
        # A worker that is only slow. Its lease runs out, another one takes its job and ends the
        # batch, and then it goes on. It may run the job once more, but nothing else changes.
        queue = KINDS[kind][0]
        run(program(f"begin-{kind}", begin(kind)), "--service", service)

        def meanwhile():
            db.release()
            run(one[queue], "--service", service)
            run(last, "--service", service)

        calls = stops(one[queue], meanwhile)
        db.release()
        serve_all(queue)
        ended(kind)
        return len(calls)

    def number(each):
        """The number of the next batch that a sender sends."""
        db.rows("DELETE FROM jobs WHERE name = 'todo'")
        db.add("todo", str(each), 1)

    def orders(kind, batches):
        db.release()
        serve_all(KINDS[kind][0])
        found = {}
        for what, batch in ended(kind, (), batches, 2):
            found.setdefault(batch, []).append(what)
        return list(found.values())

    def keeps(kind):
        """The number of the calls with which a sender keeps its plan, and that all jobs were sent."""
        noted = relay.with_name("calls")
        noted.unlink(missing_ok=True)
        number(BATCHES)
        assert stop(program(f"send-{kind}", send(kind)), BATCHES) is None
        plan, last_kept = (at + 1 for at, call in enumerate(noted.read_text().splitlines()) if call.startswith(f"queue.enqueue ks-batch-{kind}-"))
        db.rows("DELETE FROM jobs")
        return plan, last_kept

    def slow_sender(kind):
        # A sender that is only slow. The workers finish its batch, and the last job forgets it,
        # before `batch` returns. That is no error, and nothing of the batch stays.
        sent = stops(program(f"send-{kind}", send(kind)), lambda: serve_all(KINDS[kind][0]), number)
        assert all(order == ["part", "part", "last"] for order in orders(kind, len(sent) + 1))
        return len(sent)

    def second_call(kind):
        # A sender that died when all jobs were queued, before it kept that. The second call is
        # slow, and workers finish the good batch before it sends the jobs again. Of the bad one
        # they finish one job, and that runs again, because a dead worker holds the other one.
        queue, good = KINDS[kind]
        plan, last_kept = keeps(kind)
        sends = program(f"send-{kind}", send(kind))

        def before(each):
            run(rest[queue], "--service", service)
            db.release()
            serve_all(queue)
            number(each)
            assert stop(sends, last_kept).startswith(f"queue.enqueue ks-batch-{kind}-")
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
        run(rest[queue], "--service", service)
        found = orders(kind, len(sent) + 1)
        # A job that ended while it was sent again can run once more, but not after the last.
        assert all(order[-1] == "last" and order.count("last") == 1 for order in found), found
        assert good == "false" or all(len(order) == 3 for order in found), found
        return len(sent)

    def two_senders(kind):
        # A first sender that is only slow, beside a second call that sends all. What the first
        # one still sends has ended, so nobody runs it.
        plan = keeps(kind)[0]
        sends = program(f"send-{kind}", send(kind))

        def second():
            # Before the first one kept the plan, its batch is a new one.
            if int(turns.read_text()) > plan:
                number(int(turns.read_text()) - 1)
                run(sends, "--service", service)
                serve_all(KINDS[kind][0])

        sent = stops(sends, second, number)
        assert all(order == ["part", "part", "last"] for order in orders(kind, len(sent) + 1))
        return len(sent)

    def forgotten_twice():
        places_seen = 0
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
        return places_seen

    def forgotten_by_the_dead():
        # The new batch with this ID ended, and whoever forgot it died before its plan went. The slow one
        # leaves its end: it is finished, somebody else can forget it, and then nothing of it stays.
        same, forget, said, note = (program(*each) for each in (("same", SAME), ("forget", FORGET), ("said", SAID), ("note", NOTE)))

        def forgotten_again():
            for command in (forget, same):
                run(command, "--service", service)
            serve_all("Tough")
            run(note, "--service", service)

        for turn in range(1, 100):
            db.rows("DELETE FROM jobs")
            run(same, "--service", service)
            serve_all("Tough")
            call = stop(forget, turn, forgotten_again)
            if call is None:
                return turn - 1
            state = run(said, "--service", service).split()
            assert state in (["1", "true"], ["null", "null"]), (call, state)
            assert run(forget, "--service", service).split() == ["false" if state[0] == "null" else "true"], call
            left = dict(db.rows("SELECT name, count(*) FROM jobs WHERE name <> 'ran' GROUP BY name"))
            assert left == {"ks-past": "2"}, (call, left)
        raise AssertionError("forgetBatch makes 100 calls")

    def counted_before(queue):
        # A job that was counted as done comes back, and its next worker is slow while others end the
        # batch. The marks are gone then. That must not look like an open batch, or like a lost job.
        sends = program(f"pair-{queue.lower()}", pair(queue))

        def counted(turn):
            db.rows("DELETE FROM jobs")
            run(sends, "--service", service)
            return stop(one[queue], turn)

        def others():
            run(rest[queue], "--service", service)
            run(lasts, "--service", service)

        dies = next(turn for turn in range(1, BATCHES) if counted(turn).startswith("queue.ack"))
        for turn in range(1, BATCHES):
            counted(dies)
            db.release()
            call = stop(one[queue], turn, others)
            if call is None:
                return turn - 1
            run(lasts, "--service", service)
            ran = [text for (text,) in db.rows("SELECT payload FROM jobs WHERE name = 'ran' ORDER BY id")]
            # Between its last look at the plan and the job nothing stops a worker.
            looked = queue == "Tough" and (call.startswith("queue.inspectFailed") or call == "queue.enqueue ran")
            assert looked or ran[-1] == "last pair", (call, ran)
            assert db.rows("SELECT count(*) FROM jobs WHERE name = 'letters'") == [("0",)], call
        raise AssertionError("more calls than batches")

    def forgotten_beside_a_worker(queue):
        # A counted job comes back after its batch ended. Its worker is slow while somebody forgets the batch.
        sends, forget = program(f"pair-{queue.lower()}", pair(queue)), program("forget-pair", HEAD + 'assert(job.forgetBatch("pair"))')

        def counted(turn):
            db.rows("DELETE FROM jobs")
            run(sends, "--service", service)
            return stop(one[queue], turn)

        dies = next(turn for turn in range(1, BATCHES) if counted(turn).startswith("queue.ack"))
        for turn in range(1, BATCHES):
            counted(dies)
            run(rest[queue], "--service", service)
            run(lasts, "--service", service)
            db.release()
            call = stop(one[queue], turn, lambda: run(forget, "--service", service))
            if call is None:
                return turn - 1
            ran = [text for (text,) in db.rows("SELECT payload FROM jobs WHERE name = 'ran' ORDER BY id")]
            assert ran[-1] == "last pair", (call, ran)
            assert db.rows("SELECT name FROM jobs WHERE name <> 'ran'") == [("ks-past",)], call
        raise AssertionError("more calls than batches")

    def single_job():
        places_seen = 0
        # A single job whose worker died between its letter and the end of the job is one failed job,
        # also when somebody looked while the dead worker still held it.
        run(program("singles", SINGLES), "--service", service)
        places_seen += len(stops(program("one-single", serve("Brittle", "Single", 1))))
        run(look, "--service", service)
        db.release()
        run(program("rest-single", serve("Brittle", "Single", 1000)), "--service", service)
        assert run(look, "--service", service).split() == [str(BATCHES)]
        assert run(again, "--service", service).split() == [str(BATCHES)]
        left = db.rows("SELECT name, payload FROM jobs WHERE name NOT LIKE 'ks-%'")
        assert len(left) == len(set(left)) == BATCHES and {name for name, _ in left} == {"brittle"}, left
        return places_seen

    def run_again_twice():
        places_seen = 0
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
            two_jobs(call)
            places_seen += 1
        assert call is None
        return places_seen

    def failed_jobs():
        return [payload for (payload,) in db.rows("SELECT payload FROM jobs WHERE name = 'brittle'")]

    def two_jobs(call):
        """Each of the two jobs is queued once or listed once."""
        listed, queued = int(run(look, "--service", service)), failed_jobs()
        assert len(set(queued)) == len(queued) and len(queued) + listed == 2, (call, queued, listed)

    def listed_by_the_dead(verb):
        # Somebody lists the failed jobs and dies. The next one sees each job once right away, and acts on
        # each number when the ticket of the dead is over.
        lose, clicks = program("lose", LOST), program(f"click-{verb}", click(verb))
        lists = program("all", ALL), program("pages", PAGES)
        for turn in range(1, 100):
            db.rows("DELETE FROM jobs")
            run(lose, "--service", service)
            db.release()
            call = stop(look, turn)
            if call is None:
                return turn - 1
            if call.startswith("queue.retry"):
                # Its letter is leased for one second, and not listed until then.
                time.sleep(1.1)
            for each in lists:
                ids = run(each, "--service", service).split()
                assert len(ids) == 2, (call, ids)
            for each in ids:
                db.add("todo", each, 1)
            db.release()
            assert run(clicks, "--service", service).split() == ["true"] * 2, call
            queued, listed = failed_jobs(), int(run(look, "--service", service))
            assert len(set(queued)) == len(queued) == (2 if verb == "rerun" else 0) and listed == 0, (call, queued, listed)
        raise AssertionError("a listing makes 100 calls")

    def listed_while_moved():
        # The moves of others end while somebody lists. Each job is still listed once.
        lose, moving, seen = program("lose", LOST), program("moving", MOVING), program("seen", SEEN)

        def moved():
            db.release()
            run(look, "--service", service)

        for turn in range(1, 100):
            db.rows("DELETE FROM jobs")
            run(lose, "--service", service)
            db.release()
            run(moving, "--service", service)
            call = stop(seen, turn, moved)
            assert db.rows("SELECT payload FROM jobs WHERE name = 'seen'") == [("2",)], call
            if call is None:
                return turn - 1
        raise AssertionError("a listing makes 100 calls")

    def oldest_again():
        # Somebody runs one job again that has its letter already, and stops, dead or slow, beside
        # another who runs all of them again.
        lose, oldest = program("lose", LOST), program("oldest", OLDEST)
        seen = 0
        for meanwhile in (None, lambda: run(again, "--service", service)):
            for turn in range(1, 100):
                db.rows("DELETE FROM jobs")
                run(lose, "--service", service)
                db.release()
                call = stop(oldest, turn, meanwhile)
                if call is None:
                    break
                if meanwhile:
                    two_jobs(call)
                # Whoever died between the two steps of a move left both, which the next one repairs.
                db.release()
                run(again, "--service", service)
                assert len(set(failed_jobs())) == len(failed_jobs()) == 2, (call, failed_jobs())
                seen += 1
            assert call is None
        return seen

    def refused_by_the_dead(verb):
        # A listing died between the letter and the end of the job. The ticket of the dead runs out while
        # somebody acts on the job. The job is not run or removed without its letter: a yes means both.
        lose, clicks = program("lose", LOST), program(f"click-{verb}", click(verb))

        def listing(dies):
            db.rows("DELETE FROM jobs")
            run(lose, "--service", service)
            db.release()
            return stop(look, dies)

        # Discover the setup stop once per store. Each click still gets a fresh
        # failed job and a listing killed at exactly that call.
        target = "queue.forgetFailed brittle"
        dies = next(dies for dies in range(1, 100) if listing(dies) == target)
        for turn in range(1, 100):
            if turn > 1:
                assert listing(dies) == target
            db.add("todo", db.rows("SELECT min(id) FROM jobs WHERE name = 'brittle'")[0][0], 1)
            call = stop(clicks, turn, db.release)
            if call is None:
                return turn - 1
            db.release()
            run(again, "--service", service)
            queued, said = failed_jobs(), db.rows("SELECT payload FROM jobs WHERE name = 'said'")
            left = 1 if verb == "forget" and said == [("true",)] else 2
            assert len(set(queued)) == len(queued) == left, (call, queued, said)
        raise AssertionError("one click makes 100 calls")

    def removed_while_run(block, lost, place, jobs):
        # Somebody runs a letter again and is slow. Another one who removes it gets a no, or the job is gone.
        lose, clicks = program(f"lose-{block.lower()}", lost), program(f"again-{block.lower()}", click("rerun", block))
        removes, left = program(f"forget-{block.lower()}", HEAD + f"echo {block}->forgetAll()"), program(f"left-{block.lower()}", HEAD + f"echo {block}->failures().length")
        for turn in range(1, 100):
            db.rows("DELETE FROM jobs")
            run(lose, "--service", service)
            db.release()
            run(left, "--service", service)
            db.add("todo", db.rows(f"SELECT min(id) FROM jobs WHERE name = '{place}'")[0][0], 1)
            removed = []
            call = stop(clicks, turn, lambda: removed.append(int(run(removes, "--service", service))))
            if call is None:
                return turn - 1
            queued = db.rows(f"SELECT payload FROM jobs WHERE name = '{block.lower()}'")
            assert removed[0] + len(queued) == jobs, (call, removed, queued)
        raise AssertionError("one click makes 100 calls")

    def aged_while_run():
        # Somebody runs an old letter again and is slow. `forgetAll(olderThan:)` leaves it alone, or it is gone.
        lose, clicks = program("lose-final", LOST_ALONE), program("again-final", click("rerun", "Final"))
        removes = program("aged-final", HEAD + "echo Final->forgetAll(olderThan: 1s)")
        for turn in range(1, 100):
            db.rows("DELETE FROM jobs")
            run(lose, "--service", service)
            (letter, text), = db.rows("SELECT id, payload FROM jobs WHERE name = 'ks-dead-final'")
            old = json.dumps(json.loads(text.removeprefix("kdead1:")) | {"at": 1000})
            db.backdate(letter, f"kdead1:{old}")
            db.add("todo", letter, 1)
            removed = []
            call = stop(clicks, turn, lambda: removed.append(int(run(removes, "--service", service))))
            if call is None:
                return turn - 1
            queued = db.rows("SELECT payload FROM jobs WHERE name = 'final'")
            assert removed[0] + len(queued) == 1, (call, removed, queued)
        raise AssertionError("one click makes 100 calls")

    def aged_once():
        # A job that failed and has its letter already is one job. Its letter is new, and the other job is a day old.
        lose, removes = program("lose", LOST), program("aged-brittle", HEAD + "echo Brittle->forgetAll(olderThan: 1h)")
        run(lose, "--service", service)
        db.release()
        assert run(removes, "--service", service).split() == ["1"]
        assert int(run(look, "--service", service)) == 1
        return 0

    def late_worker():
        # A handler takes longer than the lease of the last attempt. Somebody runs the failed job again before
        # the worker is back with its failure. It is one job then, and not one more letter.
        short = HEAD + "queue Short(retries: 1, backoff: 0s, lease: 1s, deadLetter: Letters) {}\n"
        serves = program("short", short + '''let id = queue.enqueue("short", "x", maxAttempts: 1)
let done = queue.work(Short, fn(text) => {ok: false, code: "late"}, maxIdlePolls: 1)''')
        reruns, left = program("again-short", short + "echo Short->rerunAll()"), program("left-short", short + "echo Short->failures().length")

        def others():
            time.sleep(1.1)
            assert run(reruns, "--service", service).split() == ["1"]

        # The first call after the handler.
        calls = [None]
        while calls[-1] != "queue.now":
            db.rows("DELETE FROM jobs")
            calls.append(stop(serves, len(calls)))
        db.rows("DELETE FROM jobs")
        stop(serves, len(calls) - 1, others)
        queued = db.rows("SELECT id FROM jobs WHERE name = 'short'")
        assert len(queued) == 1 and run(left, "--service", service).split() == ["0"], queued
        return 1

    def late_part():
        # The same for a job of a batch. The next worker gives it up as lost, and that counts.
        short = HEAD + "queue Short(retries: 1, backoff: 0s, lease: 1s, deadLetter: Letters) {}\n" + '''job Slow(queues: [Short]) {
    number: int
    fn handle(item: Slow): bool => false
}
'''
        sends = program("send-slow", short + 'let state = job.batch("late", (0..2)->map(fn(number) => Slow->prepare(number: number)))')
        one = "let done = worker(queue: Short, jobs: [Slow], maxIdlePolls: 1) { }\n"
        serves, left = program("one-slow", short + one), program("left-slow", short + "echo Short->failures().length")
        # In one program: a call of the slow one may take 5 seconds.
        rest = program("rest-slow", short + "for turn in 0..2 { " + one.strip() + " }\necho Short->rerunAll()\necho Short->clear()")

        def others():
            time.sleep(1.1)
            assert run(rest, "--service", service).split() == ["2", "2"]

        calls = [None]
        while calls[-1] != "queue.now":
            db.rows("DELETE FROM jobs")
            run(sends, "--service", service)
            calls.append(stop(serves, len(calls)))
        db.rows("DELETE FROM jobs")
        run(sends, "--service", service)
        stop(serves, len(calls) - 1, others)
        assert run(left, "--service", service).split() == ["0"]
        return 1

    def other_jobs(verb):
        # While somebody looks at the failed jobs, a worker of the dead-letter queue takes the first letter.
        # The jobs there that are no letters keep their attempts and their order.
        mixed, takes, drain = program("mixed", MIXED), program("take", TAKE), program("drain", DRAIN)
        looks = program(f"looks-{verb}", HEAD + f'let done = queue.enqueue("done", "{{Brittle->{verb}()}}")')

        def taken():
            waiting = db.rows("SELECT payload FROM jobs WHERE name = 'letters' AND attempts < max_attempts ORDER BY id LIMIT 1")
            if waiting and waiting[0][0].startswith("kdead1:"):
                run(takes, "--service", service)

        for turn in range(1, 100):
            db.rows("DELETE FROM jobs")
            run(mixed, "--service", service)
            call = stop(looks, turn, taken)
            left = [line for line in run(drain, "--service", service).splitlines() if line.startswith("other")]
            assert left == ["other 0 1", "other 1 1"], (call, left)
            if call is None:
                return turn - 1
        raise AssertionError("one look makes 100 calls")

    def used_up():
        # A batch job whose workers died until its lane gave up. Its letter does not make a listing go round.
        db.add("ks-lane-brittle", "kbatch1:used:1:0:x", 1, attempts=1)
        (job,), = db.rows("SELECT id FROM jobs WHERE name = 'ks-lane-brittle'")
        letter = json.dumps({"queue": "brittle", "job": "Part", "code": "failed", "attempts": 1, "error": "", "payload": "x", "id": int(job)})
        db.add("letters", "kdead1:" + letter, 1, attempts=1)
        assert int(run(look, "--service", service)) == 2
        return 0

    def long_list():
        # A job without a reason does not make the listing read every letter.
        first = program("first", FIRST)
        letter = json.dumps({"queue": "brittle", "job": "Single", "code": "failed", "attempts": 1, "error": "", "payload": "x"})
        db.rows("DELETE FROM jobs")
        db.add("brittle", "a job", 1, attempts=1)
        db.add("letters", "kdead1:" + letter, 300, attempts=1)
        assert stop(first, 100) is None, "a listing of one job makes 100 calls"
        return 0

    parts = {
        **{kind: lambda kind=kind: ends_as(kind) for kind in KINDS},
        **{f"{kind}-{name}": lambda act=act, kind=kind: act(kind) for kind in FORGETS for name, act in {
            "slow-worker": slow_worker, "slow-sender": slow_sender, "second-call": second_call, "two-senders": two_senders}.items()},
        "forgotten-twice": forgotten_twice, "forgotten-by-the-dead": forgotten_by_the_dead,
        "counted-tough": lambda: counted_before("Tough"), "counted-brittle": lambda: counted_before("Brittle"),
        "single-job": single_job, "run-again-twice": run_again_twice, "oldest-again": oldest_again,
        "listed-rerun": lambda: listed_by_the_dead("rerun"), "listed-forget": lambda: listed_by_the_dead("forget"),
        "listed-while-moved": listed_while_moved, "long-list": long_list,
        "forgotten-tough": lambda: forgotten_beside_a_worker("Tough"), "forgotten-brittle": lambda: forgotten_beside_a_worker("Brittle"),
        "refused-rerun": lambda: refused_by_the_dead("rerun"), "refused-forget": lambda: refused_by_the_dead("forget"), "used-up": used_up,
        "removed-while-run": lambda: removed_while_run("Brittle", LOST, "letters", 2),
        "removed-while-run-alone": lambda: removed_while_run("Final", LOST_ALONE, "ks-dead-final", 1),
        "aged-while-run": aged_while_run, "aged-once": aged_once, "late-worker": late_worker, "late-part": late_part,
        "other-jobs-failures": lambda: other_jobs("failures"),
        "other-jobs-rerun": lambda: other_jobs("rerunAll"),
        "other-jobs-forget": lambda: other_jobs("forgetAll"),
    }
    if name is None:
        assert set(parts) == set(LEAST), "each part needs its least number of places"
        return list(parts)

    private, service, relay, folder = prepare(cli, provider, root)
    turns, reached = relay.with_name("turn"), relay.with_name("reached")
    env = dict(os.environ, PATH="", KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    db = Store(place or private).write(private / "kscript-services.json")
    one = {queue: program(f"one-{queue.lower()}", serve(queue, "Part", 1)) for queue in ("Tough", "Brittle")}
    rest = {queue: program(f"rest-{queue.lower()}", serve(queue, "Part", 1000)) for queue in ("Tough", "Brittle")}
    last, lasts = program("last", serve("Final", "Last", 1)), program("lasts", serve("Final", "Last", 1000))
    look, again = program("look", LIST), program("again", AGAIN)
    # The provider makes its tables when it is first asked.
    run(lasts, "--service", service)
    db.rows("DELETE FROM jobs")
    places_seen = parts[name]()
    db.drop()
    return places_seen


def part(cli, provider, base, place, name):
    """`exercise` in the folder of this process."""
    return exercise(cli, provider, base / str(os.getpid()), place, name)


def main(cli, provider, stores, only, base):
    names = exercise(cli, provider, base / "names", None)
    if only and only not in names:
        raise SystemExit("The parts are " + ", ".join(names))
    (base / "programs").mkdir()
    seen = Counter()
    with ProcessPoolExecutor(BESIDE) as pool:
        running = {pool.submit(part, cli, provider, base, place, name): (place, name)
                   for name in ([only] if only else names) for place in stores}
        for done in as_completed(running):
            place, name = running[done]
            try:
                seen[place] += done.result()
            except BaseException:
                print(f"Part {name} failed in {place.split(':')[0] if place else 'a file'}", file=sys.stderr, flush=True)
                pool.shutdown(cancel_futures=True)
                raise
    for place in stores:
        kind = place.split(":")[0] if place else "a file"
        least = LEAST[only] if only else PLACES
        assert seen[place] >= least, f"{kind}: programs stopped at {seen[place]} places, not {least}"
        print(f"Batches and failed jobs passed in {kind} with programs that stopped at {seen[place]} places")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    words = sys.argv[1:]
    if words == ["--list"]:
        print(*exercise(None, None, Path(), None))
        raise SystemExit
    if "--only" in words:
        at = words.index("--only")
        words[at:at + 2] = ["--only=" + words[at + 1]]
    only = next((word.removeprefix("--only=") for word in words if word.startswith("--only=")), None)
    cli, provider, *addresses = [word for word in words if not word.startswith("--only=")]
    with tempfile.TemporaryDirectory() as directory:
        main(Path(cli).resolve(), Path(provider).resolve(), places(None, addresses), only, Path(directory).resolve())
