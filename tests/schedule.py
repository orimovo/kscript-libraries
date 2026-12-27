"""Run scheduled jobs and functions on the VM and standalone, from many processes at once.

Run with python3 -B tests/schedule.py /path/to/kscript /path/to/kscript-services [postgresql://...].
The stores are a private SQLite file, the disposable PostgreSQL database and the Redis of redis_server.py.
Each store, on the VM and standalone, has a process and a folder of its own, and all run side by
side, because each waits for real minutes.
"""

from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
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


ROOT = Path(__file__).resolve().parents[1]
NAMES = ("calendar", "convert", "csv", "job", "json", "queue", "schedule", "service", "timezone")
GRANTED = ("job", "queue", "schedule", "service")
HEAD = '''import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/schedule" as schedule
queue Digests {}
job Digest(queues: [Digests]) {
    n: int
    fn handle(item: Digest): bool { return true }
}
fn clean() { let id = queue.enqueue("cleaned", "x") }
fn breaks() { throw Broken "It broke" }
let minutely = "* * * * *"
'''
TASKS = '''let tasks = [
    schedule.job(Digest->prepare(n: 1), cron: minutely),
    schedule.job(Digest->prepare(n: 2), cron: minutely, overlap: true, name: "often"),
    schedule.job(Digest->prepare(n: 3), every: 1h, name: "hourly"),
    schedule.job(Digest->prepare(n: 4), cron: "EARLIER * * *", late: 1h, name: "missed"),
    schedule.job(Digest->prepare(n: 5), cron: "EARLIER * * *", late: 4h, name: "late"),
    schedule.call("clean", clean, cron: minutely),
    schedule.call("breaks", breaks, cron: minutely, lease: 1s)
]
'''
DUE = 'for line in schedule.runDue(tasks) { echo "{line.name} {line.reason} {line.id != null} {line.error}" }\n'
LOOP = '''fn say(line: schedule.Line) { let id = queue.enqueue("said", "{line.name} {line.reason}") }
echo schedule.work([schedule.job(Digest->prepare(n: 1), cron: minutely), schedule.call("clean", clean, cron: minutely)], say, pollMilliseconds: 50, maxTicks: 86400)
'''
WORDS = '''fn main(words?: list<string>): int => schedule.run(words, [
    schedule.job(Digest->prepare(n: 1), cron: minutely),
    schedule.job(Digest->prepare(n: 2), every: 1h, name: "hourly"),
    schedule.call("clean", clean, cron: minutely),
    schedule.call("breaks", breaks, cron: minutely, lease: 1s)
], maxTicks: 2)
'''
SWITCH = '''if queue.stop(Digests.name) { echo "stopped" } else { echo queue.resume(Digests.name) }
'''
def listed(*tasks):
    return f'''fn main(words?: list<string>): int => schedule.run(words, [
    {", ".join(tasks)}
])
'''


# Once an hour, at a minute that has just passed, so it is due once in the last 61 minutes.
def function(name, body, more=""):
    return f'fn {name}() {{\n{body}\n}}\n', f'schedule.call("{name}", {name}, cron: "HOURLY"{more})'


def marked(name, before=""):
    return f'{before}    let id = queue.enqueue("cleaned", "{name}")'


# One function never ends, listed first.
ENDLESS = function("stuck", "    var n = 0\n    while true { n = (n + 1) % 1000 }", ", lease: 20s")
QUICK = [function(name, marked(name)) for name in ("first", "second")]
# Each takes more than a third of the steps of a run, and less than half.
BUSY = [function(name, marked(name, "    var n = 0\n    while n < 2000000 { n += 1 }\n")) for name in ("one", "two", "three")]


# Only waits, so it uses no steps. Each turn leaves a mark. Then one that waits longer than that
# one's lease, and has a lease long enough for it.
PAUSE = 'let reply = service.call(["queue.wait", "1000"])'
WAITS = [
    function("stuck", f'    while true {{\n        let id = queue.enqueue("beats", "x")\n        {PAUSE}\n    }}', ", lease: 5s"),
    function("patient", marked("patient", f"    for turn in 0..8 {{ {PAUSE} }}\n"), ", lease: 20s"),
    *QUICK]


def program_of(functions):
    return "".join(text for text, _ in functions) + listed(*(task for _, task in functions))


STOP = 'echo "{schedule.stop()} {schedule.stop()}"\n'
RESUME = 'echo "{schedule.resume()} {schedule.resume()}"\n'
CLEAR = 'echo Digests->clear()\n'
# With a provider that lacks the calls of 0.1.0-rc.17.
OLD = '''fn needs(run: fn(): any): string {
    try { let result = run() } catch err { return "{err.type} {err.needs}" }
    return "ran"
}
echo needs(fn() => schedule.runDue([schedule.job(Digest->prepare(n: 1), every: 1h)]))
echo needs(fn() => schedule.runDue([schedule.job(Digest->prepare(n: 1), cron: minutely)]))
echo needs(fn() => Digests->size())
echo needs(fn() => Digests->waiting())
echo needs(fn() => Digests->clear())
// The time of a failure still comes from the store.
queue Solo(retries: 1) {}
let id = queue.enqueue(Solo.name, "x", maxAttempts: 1)
let held = queue.reserve(Solo.name) ?? throw Bad "A job"
let ended = queue.fail(Solo, held, {job: "", code: "failed"})
echo (Solo->failures()[0].at ?? 0) > 1700000000000
'''
# The store fails after the task's time began. What the program does next has no such limit.
AFTER = '''let tasks = [schedule.call("clean", clean, cron: "HOURLY", lease: 1s)]
try { let lines = schedule.runDue(tasks) } catch err { echo err.type }
for _ in 0..3 { let reply = service.call(["queue.wait", "1000"]) }
echo "went on"
'''
RELAY = '''#!PYTHON -IS
import struct, subprocess, sys
real = subprocess.Popen([SERVICE], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def frame(source):
    size = source.read(4)
    return size + source.read(struct.unpack("<I", size)[0]) if size else b""
while request := frame(sys.stdin.buffer):
    for new in (WITHOUT):
        request = request.replace(new, new[:-1] + b"_")
    real.stdin.write(request)
    real.stdin.flush()
    sys.stdout.buffer.write(frame(real.stdout))
    sys.stdout.buffer.flush()
'''


def exercise(cli, provider, root, address, native):
    root.mkdir()
    private = root / "provider"
    private.mkdir(mode=0o700)
    service = Path(shutil.copy2(provider, private))
    subprocess.run([service], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    config = private / "kscript-services.json"
    config.touch(mode=0o600)
    env = dict(os.environ, PATH="", KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    commands = {}

    def run(args):
        done = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=300)
        assert not done.returncode, (args, done)
        return done.stdout.decode("utf-8")

    def program(name, text):
        folder = root / name
        folder.mkdir()
        for lib in NAMES:
            shutil.copytree(ROOT / "libraries" / f"kscript-{lib}", folder / f"kscript-{lib}")
        (folder / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
            f"kscript/{lib}": {"path": f"kscript-{lib}", **({"service": True} if lib in GRANTED else {})} for lib in NAMES}}), encoding="utf-8")
        # A test takes no words.
        source = folder / ("schedule.kscript" if name in ("words", "stuck", "busy", "waits") else "main.test.kscript")
        source.write_text(text, encoding="utf-8")
        binary = folder / ("run.exe" if os.name == "nt" else "run")
        run([cli, "lock", source])
        run([cli, "build", source, "--out", binary, "--locked"])
        commands[name] = ([cli, "run", source], [binary])

    def command(name, native, using=service):
        return [*commands[name][native], "--service", using, *([] if native else ["--locked"])]

    def ask(name, native, using=service):
        text = run(command(name, native, using))
        return (text if native else json.loads(text)["result"]["output"]).strip().split("\n")

    def words(native, *asked):
        """The exit code, and the names that a line of the output begins with or has after its time."""
        args = [*commands["words"][native], *asked, "--service", service, *([] if native else ["--locked"])]
        done = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=60)
        text = done.stdout.decode("utf-8")
        assert native or "result" in json.loads(text), done
        text = text if native else json.loads(text)["result"]["output"]
        return done.returncode, [name for name in ("digest", "hourly", "clean", "breaks") if re.search(rf"(^| ){name}[: ]", text, re.M)]

    def once(name, native):
        """One `once` of the system's timer: the built program, or `kscript schedule`, and both begin
        the next round by themselves. The exit code, the tasks that the output has and what the log
        lines say: each task, with the setting that gives it more."""
        done = subprocess.run(timed(name, native), cwd=root / name, env=env, capture_output=True, timeout=300)
        return ended(done.returncode, done.stdout, done.stderr)

    def timed(name, native):
        return [*([commands[name][native][0]] if native else [cli, "schedule"]), "once", "--service", service]

    def ended(code, output, errors):
        seen = set(re.findall(r" ([a-z]+): done", output.decode("utf-8")))
        lines = [json.loads(line) for line in errors.decode("utf-8").splitlines() if line.startswith("{")]
        return code, seen, [(line["task"], line["setting"]) for line in lines if line.get("logger") == "schedule"]

    def hourly(native):
        """When `list` says that the interval is over. Nothing when it is due now."""
        args = [*commands["words"][native], "list", "--service", service, *([] if native else ["--locked"])]
        text = run(args)
        [line] = [line for line in (text if native else json.loads(text)["result"]["output"]).split("\n") if line.startswith("hourly ")]
        found = re.search(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", line)
        return datetime.fromisoformat(found[0]).replace(tzinfo=timezone.utc) if found else None

    earlier = datetime.now(timezone.utc) - timedelta(hours=3)
    hourly_cron = f"{(datetime.now(timezone.utc).minute - 2) % 60} * * * *"
    tasks = HEAD + TASKS.replace("EARLIER", f"{earlier.minute} {earlier.hour}")
    program("refusals", (ROOT / "tests/schedule.test.kscript").read_text(encoding="utf-8"))
    for name, text in (("due", tasks + DUE), ("loop", HEAD + LOOP), ("words", HEAD + WORDS.replace("minutely", '"* * * * *"')), ("stop", HEAD + STOP), ("resume", HEAD + RESUME),
                       ("stuck", HEAD + program_of([ENDLESS, *QUICK]).replace("HOURLY", hourly_cron)),
                       ("busy", HEAD + program_of(BUSY).replace("HOURLY", hourly_cron)),
                       ("waits", 'import "kscript/service" as service\n' + HEAD + program_of(WAITS).replace("HOURLY", hourly_cron)),
                       ("after", 'import "kscript/service" as service\n' + HEAD + AFTER.replace("HOURLY", hourly_cron)),
                       ("switch", HEAD + SWITCH), ("clear", HEAD + CLEAR), ("old", HEAD + OLD)):
        program(name, text)
    config.write_text("{}", encoding="utf-8")
    assert ask("refusals", native) == [""]

    def quiet(seconds=20):
        """No new minute begins during the next steps."""
        left = 60 - time.time() % 60
        if left < seconds:
            time.sleep(left + 0.1)

    place = address or private
    # A loop runs through real minutes meanwhile, with a provider of its own.
    aside = Path(tempfile.mkdtemp(dir=root))
    other = Path(shutil.copy2(service, aside))
    looped = Store(place if isinstance(place, str) else aside).write(aside / "kscript-services.json")
    (aside / "kscript-services.json").chmod(0o600)
    with ExitStack() as stack:
        loop = stack.enter_context(subprocess.Popen(command("loop", native, other), cwd=root, env=env, stdout=subprocess.PIPE))
        stack.callback(loop.kill)
        begun = time.time()

        store = Store(place).write(config)

        def due(expected):
            lines = dict(line.split(" ", 1) for line in ask("due", native))
            for name, wanted in expected.items():
                assert lines[name].strip() in (wanted if isinstance(wanted, tuple) else (wanted,)), (name, lines)

        def used(queue):
            return sorted(text for (text,) in store.rows(f"SELECT payload FROM jobs WHERE name='{queue}'"))

        # Nothing from before the first look is due, except an interval.
        quiet()
        due({"digest": "idle false", "often": "idle false", "hourly": "none true", "missed": "idle false",
             "late": "idle false", "clean": "idle false", "breaks": "idle false"})
        # Five hours without a scheduler: the newest tick runs once, if it is not too late for it.
        store.rewind(300)
        due({"digest": "none true", "often": "none true", "hourly": "idle false", "missed": "idle false",
             "late": "none true", "clean": "none false", "breaks": "threw false Broken"})
        assert used("digests") == [f'kjob1:Digest:{{"n":{n}}}' for n in (1, 2, 3, 5)]
        quiet()
        due({"digest": ("idle false", "overlap false"), "clean": ("idle false", "none false"), "late": "idle false",
             "breaks": ("taken false", "threw false Broken")})
        # The last job still waits, so its tick is left out.
        store.rewind(3, "digest", "often", "clean")
        due({"digest": "overlap false", "often": "none true", "clean": "none false"})
        time.sleep(1.1)
        due({"digest": ("idle false", "overlap false"), "breaks": "threw false Broken"})

        # A stopped queue keeps its ticks for later. Functions go on.
        assert ask("switch", native) == ["stopped"]
        store.rewind(3, "digest", "often", "clean")
        due({"digest": "stopped false", "often": "stopped false", "hourly": "stopped false", "clean": "none false"})
        assert int(ask("clear", native)[0]) >= 5
        assert ask("switch", native) == ["true"]
        due({"digest": "none true", "often": "none true", "hourly": ("none true", "idle false")})

        # Many servers at once.
        assert int(ask("clear", native)[0]) >= 2
        store.rows("DELETE FROM jobs WHERE name='cleaned'")
        quiet(30)
        store.rewind(3, "digest", "often", "clean")
        racing = [subprocess.Popen(command("due", native), cwd=root, env=env, stdout=subprocess.DEVNULL) for _ in range(8)]
        assert [each.wait(timeout=60) for each in racing] == [0] * 8
        assert used("cleaned") == ["x"]
        assert [text for text in used("digests") if '"n":3' not in text] == [f'kjob1:Digest:{{"n":{n}}}' for n in (1, 2)]
        store.drop()

        # What `kscript schedule` and a program from `kscript build` do with their words.
        store = Store(place).write(config)
        everything = ["digest", "hourly", "clean", "breaks"]
        assert words(native, "list") == (0, everything) and hourly(native) is None
        assert store.rows("SELECT (SELECT count(*) FROM jobs), (SELECT count(*) FROM crons)") == [("0", "0")]
        assert words(native, "run", "digest") == (0, ["digest"]) and used("digests") == ['kjob1:Digest:{"n":1}']
        assert words(native, "run", "clean") == (0, ["clean"]) and used("cleaned") == ["x"]
        assert words(native, "run", "breaks") == (1, ["breaks"])
        assert store.rows("SELECT count(*) FROM crons") == [("0",)], "a task by hand leaves its times alone"
        for wrong in (["run"], ["run", "nobody"], ["often"], ["once", "digest"], ["--", ""]):
            assert words(native, *wrong)[0] == 2, wrong
        assert len(used("digests")) == 1
        quiet()
        assert words(native, "once") == (0, ["hourly"])
        assert 3500 < (hourly(native) - datetime.now(timezone.utc)).total_seconds() <= 3601
        store.rewind(3)
        code, seen = words(native, "once")
        # A function that ran ends the pass while another waits. A built program goes on by itself.
        while not native and code in (75, 76):
            code, more = words(native, "once")
            seen += [name for name in more if name not in seen]
            code = code or 1
        assert code == 1 and {"digest", "clean", "breaks"} <= set(seen), (code, seen)
        time.sleep(1.1)
        # The end of a round is no end: whoever started it starts the next. A built program does
        # that itself while there are tasks to run, so only `kscript run` shows the code.
        if not native:
            assert words(native)[0] == 75
        assert ask("stop", native) == ["true false"]
        assert words(native)[0] == 0
        assert ask("resume", native) == ["true false"]
        store.drop()

        def cleaned():
            return sorted(text for (text,) in store.rows("SELECT payload FROM jobs WHERE name='cleaned'"))

        # A function that never ends takes no turn from the others.
        store = Store(place).write(config)
        # The first look records the present.
        assert once("stuck", native)[0] == 0
        store.rewind(61)
        code, _, named = once("stuck", native)
        assert code != 0 and named == [("stuck", "--steps")], (code, named)
        # Keep this store for the retry. While its 20 s lease expires, use
        # fresh stores for the independent step and heartbeat tests below.
        stuck = store
        stack.callback(stuck.drop)
        retry_at = time.monotonic() + 21

        # Each function starts with all the steps of a run.
        store = Store(place).write(config)
        assert once("busy", native)[0] == 0
        store.rewind(61)
        code, seen, named = once("busy", native)
        assert code == 0 and named == [] and seen == {"one", "two", "three"}, (code, seen, named)
        assert cleaned() == ["one", "three", "two"], cleaned()
        store.drop()

        # A task's lease is also its time, also for one that only waits.
        store = Store(place).write(config)
        assert once("waits", native)[0] == 0
        store.rewind(61)

        def beats():
            return int(store.rows("SELECT count(*) FROM jobs WHERE name='beats'")[0][0])

        with subprocess.Popen(timed("waits", native), cwd=root / "waits", env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as first:
            try:
                time.sleep(9)
                # Its hold is over, so another scheduler may start it. The first one has stopped.
                stopped = beats()
                time.sleep(3)
                assert stopped > 0 and beats() == stopped, (stopped, beats())
                output, errors = first.communicate(timeout=120)
            finally:
                first.kill()
        code, _, named = ended(first.returncode, output, errors)
        assert code != 0 and named == [("stuck", "lease")], (code, named)
        # The others run in the same `once`, also the one that needs longer than the stopped one had. A
        # built program ends with the task that it stopped.
        assert native or cleaned() == ["first", "patient", "second"], cleaned()
        # `once` gives it one turn, though its hold ended with its time.
        assert beats() == stopped, (stopped, beats())
        # As the timer starts it again.
        code, _, named = once("waits", native)
        assert code != 0 and named == [("stuck", "lease")], (code, named)
        assert cleaned() == ["first", "patient", "second"], cleaned()
        store.drop()

        # As a timer starts it, when the hold of the endless one is over.
        time.sleep(max(0, retry_at - time.monotonic()))
        store = stuck.write(config)
        code, _, named = once("stuck", native)
        assert code != 0 and named == [("stuck", "--steps")] and cleaned() == ["first", "second"], (code, named, cleaned())

        # The loop has seen a minute begin, does each thing once and ends when it is told to.
        while time.time() < begun - begun % 60 + 63:
            time.sleep(0.1)
        # A loop that ended early says why: on stdout with `kscript run`, else on stderr.
        assert loop.poll() is None, (native, loop.returncode, loop.stdout.read().decode("utf-8")[-600:])
        assert set(looped.rows("SELECT payload FROM jobs WHERE name='said'")) >= {("clean none",), ("digest none",)}
        assert ask("stop", native, other) == ["true false"]
        fired = loop.communicate(timeout=20)[0].decode("utf-8")
        fired = int(fired if native else json.loads(fired)["result"]["output"])
        minutes = int(looped.rows("SELECT count(*) FROM jobs WHERE name='cleaned'")[0][0])
        assert fired == minutes + 1 and minutes <= (time.time() - begun) // 60 + 1
        assert ask("loop", native, other) == ["0"]
        assert ask("resume", native, other) == ["true false"]
        looped.drop()

    # An older provider needs no second round.
    if native and os.name != "nt" and not address:
        relay = private / "older"
        relay.write_text(RELAY.replace("PYTHON", sys.executable).replace("SERVICE", repr(str(service))).replace(
            "WITHOUT", 'b"queue.now", b"queue.waiting", b"queue.clear", b"queue.cron"'), encoding="utf-8")
        relay.chmod(0o700)
        subprocess.run([relay], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        store = Store(private).write(config)
        assert ask("old", True, relay) == ["ran", "ScheduleError 0.1.0-rc.17"] + ["QueueError 0.1.0-rc.17"] * 3 + ["true"]
        store.drop()

        # What fails before the function begins takes the time limit with it.
        store = Store(private).write(config)
        assert ask("after", True)[-1] == "went on"
        store.rewind(61)
        relay.write_text(RELAY.replace("PYTHON", sys.executable).replace("SERVICE", repr(str(service))).replace(
            "WITHOUT", 'b"queue.clear",'), encoding="utf-8")
        assert ask("after", True, relay) == ["ScheduleError", "went on"]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        stores, root = places(None, sys.argv[3:]), Path(directory).resolve()
        with ProcessPoolExecutor(2 * len(stores)) as pool:
            rounds = [pool.submit(exercise, Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), root / f"{at}-{native:d}", store, native)
                      for at, store in enumerate(stores) for native in (False, True)]
            for each in rounds:
                each.result()
    print(f"Calendar times, intervals, functions, stops and the loop passed in {len(stores)} stores on the VM and standalone")
