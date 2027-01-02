"""kscript worker, kscript queue, --jobs now and --service local, with a queue of an application whose handler reads a file.

Run with python3 -B tests/worker_command.py /path/to/kscript /path/to/kscript-services [postgresql://...] [--only=STORE].
Use --list for the store names. Without --only, run all available stores as before.
The store is a private SQLite file, then the disposable PostgreSQL database, then the Redis of redis_server.py.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import newer
from provider_store import Store, places


ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
SUFFIX = ".exe" if WINDOWS else ""
NAMES = ("calendar", "convert", "csv", "io", "job", "json", "queue", "schedule", "service", "timezone", "worker")
GRANTED = ("job", "queue", "schedule", "worker")
# A made-up field value. It must reach the store and `kscript queue show`, and nothing else.
MARK = "only-the-store-has-this"
JOBS = '''import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/io" as io
export queue Lost {}
export queue Mail(retries: 2, backoff: 0s, deadLetter: Lost) {}
export interface Person { name: string, key: hidden string }
export job Send(queues: [Mail]) {
    to: string
    token: string
    fn handle(item: Send): bool {
        if item.to == "no" => return false
        let person: Person = {name: item.to, key: item.token}
        throw Refused "Nobody has {item.token}" { person: person }
    }
}
'''
# The program itself never runs in the worker: it would add jobs again.
MAIN = '''import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/io" as io
import "./jobs.kscript" as jobs
queue Reading(retries: 1) {}
queue Later {}
job Resize(queues: [Reading, Later]) {
    n: int
    file: string = "size.txt"
    fn handle(item: Resize): bool {
        if item.n == 8 { throw Broken "no 8" }
        if item.n == 6 { return job.giveUp("no 6") }
        if item.n == 11 {
            let now = job.current()
            assert_(now?.attempt == 1 and now?.attempts == 3 and "{now?.queue}" == "later")
        }
        if item.n == 9 { while true { let text = "x" } }
        if item.n == 7 {
            // Two seconds of waiting for another queue.
            let nothing = queue.next(queue.worker("nobody", 60, 100, 20))
        }
        echo "resized {item.n} to {io.readText(item.file)->trim()}"
        return item.n > 0
    }
}
fn assert_(ok: bool) { if not ok { throw Broken "not the running job" } }
fn main(what: string, number?: int) {
    let n = number ?? 1
    if what == "give" { echo Resize->dispatch(n: n, on: Later) }
    if what == "chain" { echo job.chain([Resize->prepare(n: 1), Resize->prepare(n: n, on: Later)])->send() }
    if what == "add" { echo Resize->dispatch(n: n) }
    if what == "later" { echo Resize->dispatch(n: n, on: Later, delay: 1h) }
    if what == "mail" { echo jobs.Send->dispatch(to: "ann", token: "__MARK__")
        echo jobs.Send->dispatch(to: "no", token: "__MARK__") }
    if what == "handle" { echo Resize->handle({n: n, file: "size.txt"}) }
    if what == "other" { echo jobs.Send->handle({to: "no", token: "x"}) }
    if what == "all" { echo job.sendAll([Resize->prepare(n: n)]).length }
    if what == "batch" { echo job.batch("many", [Resize->prepare(n: 1), Resize->prepare(n: 0)], whenFinished: Resize->prepare(n: 5)).total }
}
'''.replace("__MARK__", MARK)
TEST = '''import "kscript/job" as job
import "./jobs.kscript" as jobs
import "./both.kscript" as both
fn testHandler() { assert(both.Resize->handle({n: 3, file: "size.txt"})) }
fn testDispatch() { assert(both.start(3) == 0) }
fn testRecord() { assert(job.fake()->add(both.Resize->prepare(n: 3))->count(both.Resize()) == 1) }
'''
BOTH = '''import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/io" as io
export queue Reading {}
export job Resize(queues: [Reading]) {
    n: int
    file: string = "size.txt"
    fn handle(item: Resize): bool { return io.readText(item.file)->trim() == "40x40" and item.n == 3 }
}
export fn start(n: int): int => Resize->dispatch(n: n)
'''


class App:
    def __init__(self, cli, provider, work):
        self.cli, self.work = cli, work
        private = work / "provider"
        private.mkdir(mode=0o700)
        self.service = Path(shutil.copy2(provider, private / f"kscript-services{SUFFIX}"))
        self.config = private / "kscript-services.json"
        self.config.touch(mode=0o600)
        self.app = work / "app"
        self.app.mkdir()
        for name in NAMES:
            shutil.copytree(ROOT / "libraries" / f"kscript-{name}", self.app / f"kscript-{name}")
            newer.loosen(self.app / f"kscript-{name}")
        (self.app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
            f"kscript/{name}": {"path": f"kscript-{name}", **({"service": True} if name in GRANTED else {})} for name in NAMES}}), encoding="utf-8")
        for name, text in (("jobs.kscript", JOBS), ("main.kscript", MAIN), ("both.kscript", BOTH), ("app.test.kscript", TEST), ("size.txt", "40x40\n")):
            (self.app / name).write_text(text, encoding="utf-8")
        self.env = {name: value for name, value in os.environ.items() if name != "KSCRIPT_ENV" and not name.startswith("KSCRIPT_TEST")}
        self.env["KSCRIPT_HOME"] = str(work / "home")
        self.store = None
        # Whether a worker of this compiler has `--max-time`, a time limit for a job and the rest of its release.
        help_ = subprocess.run([cli, "help", "worker"], capture_output=True, text=True).stdout
        self.newer = "--max-time" in help_

    def call(self, *words, code=0, service=None, read=True, env={}):
        args = [str(word) for word in words]
        if service is not False:
            args += ["--service", str(service or self.service)]
        if read:
            args += ["--read", str(self.app)]
        done = subprocess.run(args, cwd=self.app, env=self.env | env, capture_output=True, timeout=120)
        out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        assert done.returncode == code, (args, done.returncode, out, err)
        # A field reaches nothing but the store and `kscript queue show`. With `--jobs now` the
        # program itself throws, and its message is shown as always.
        if "show" not in args and "now" not in args:
            assert MARK not in out + err, args
        return out, err

    def kscript(self, *words, **more):
        return self.call(self.cli, *words, **more)

    def run(self, *words, **more):
        return json.loads(self.kscript("run", "main.kscript", *words, **more)[0])["result"]["output"].split("\n")

    def refused(self, *words, code=3, **more):
        out, err = self.kscript(*words, code=code, **more)
        return json.loads(out)["diagnostics"][0]

    def queue(self, *words, code=0, **more):
        result = json.loads(self.kscript("queue", *words, code=code, read=False, **more)[0])["result"]
        assert result["exitCode"] == code
        return result

    def counts(self, **more):
        return {row["queue"]: tuple(row[name] for name in ("ready", "delayed", "running", "failed")) for row in self.queue(**more)["queues"]}

    def lines(self, text):
        return [json.loads(line) for line in text.split("\n") if line]

    def work_once(self, worker, code=0, *more, **options):
        """What the worker did, as job, ID, attempt and result, from its JSON lines."""
        built = worker[0] != self.cli
        words = ["once", *(["--log", "json"] if built else []), *more, *([] if built else ["--json"])]
        out, _ = self.call(*worker, *words, code=code, **options)
        found = self.lines("\n".join(line for line in out.split("\n") if line.startswith("{")))
        assert all(line["ms"] >= 0 and line["attempts"] >= line["attempt"] for line in found)
        return [(line["job"], line["id"], line["attempt"], line["result"], line["reason"]) for line in found]


def begin(app, args):
    """Start a worker in a group of its own, as a service manager does."""
    return subprocess.Popen([str(arg) for arg in args], cwd=app.app, env=app.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)


def until(check):
    end = time.monotonic() + 60
    while not (found := check()):
        assert time.monotonic() < end
        time.sleep(0.05)
    return found


def jobs(app, workers):
    """Everything a worker does, on the VM and as a built program with the same words."""
    for worker in workers:
        app.fresh()
        assert app.work_once(worker) == []
        first = int(app.run("add")[0])
        # The handler reads a file, which no library of the project may do.
        assert app.work_once(worker) == [("Resize", first, 1, "done", "")]
        wrong, broken = int(app.run("add", 0)[0]), int(app.run("add", 8)[0])
        assert app.work_once(worker, 1) == [("Resize", wrong, 1, "failed", "failed"), ("Resize", broken, 1, "failed", "Broken")]
        ann, no = map(int, app.run("mail"))
        assert app.work_once(worker, 1) == [("Send", ann, 1, "retry", "Refused"), ("Send", no, 1, "retry", "failed"),
                                            ("Send", ann, 2, "failed", "Refused"), ("Send", no, 2, "failed", "failed")]
        # Only the queues that were asked for, in that order.
        app.run("mail")
        add = int(app.run("add")[0])
        assert [line[0] for line in app.work_once(worker, 0, "--queue", "Reading")] == ["Resize"], add
        assert {line[0] for line in app.work_once(worker, 1, "--queue", "Mail,Reading")} == {"Send"}
        app.call(*worker, "once", "--queue", "nobody", code=2)
        app.call(*worker, "sometimes", code=2)
        out, _ = app.call(*worker, "list")
        assert all(name in out for name in ("Resize", "Send", "reading", "later", "mail"))
        out, _ = app.call(*worker, "list", *(["--json"] if worker[0] == app.cli else ["--log", "json"]))
        assert {each["queue"]: each["jobs"] for each in json.loads(out)["queues"]} == {"reading": ["Resize"], "later": ["Resize"], "mail": ["Send"]}
        # A handler without its right stops the worker, and the job stays.
        lost = int(app.run("add")[0])
        assert "KS_GRANT" in "".join(app.call(*worker, "once", code=3, read=False))
        assert app.counts()["reading"][2] == 1
        app.store.release()
        # Its queue tries a job once, so it is among the failed ones when the lease is over.
        assert app.work_once(worker) == [] and app.queue("failed", "Reading")["jobs"][-1]["id"] == lost
        app.queue("retry", lost)
        assert app.work_once(worker) == [("Resize", lost, 1, "done", "")]
        # Long numbers: the largest that has room, one more, and the digits of a text.
        largest = 'kjob1:Resize:{"file":"size.txt","n":9223372036854775807}'
        text = 'kjob1:Send:{"to":"no \\\\\\" 01234567890123456789012","token":"x"}'
        for queue, payload, reason in (("reading", largest, ""), ("reading", largest.replace("7}", "8}"), "rejected"), ("mail", text, "Refused")):
            app.fresh()
            app.store.add(queue, payload, 1)
            assert [line[4] for line in app.work_once(worker, 1 if reason else 0)] == [reason], payload
        app.fresh()
        # A stored job that this program does not have any more.
        app.store.add("reading", "kjob1:Gone:{}", 1)
        assert [line[3:] for line in app.work_once(worker, 1)] == [("failed", "unclaimed")]
        # A job that gives up is not tried again, though its queue has three attempts. It knows
        # its attempt while it runs.
        app.fresh()
        given = int(app.run("give", 6)[0])
        assert app.work_once(worker, 1) == [("Resize", given, 1, "failed", "JobGivenUp")]
        # It is listed as a letter, with a number of its own, as after a dead-letter queue.
        assert [(each["job"], each["attempts"]) for each in app.queue("failed", "Later")["jobs"]] == [("Resize", 1)]
        app.fresh()
        running = int(app.run("give", 11)[0])
        assert app.work_once(worker) == [("Resize", running, 1, "done", "")]
        # A chain: the next job is queued when the one before is done.
        app.fresh()
        head = int(app.run("chain", 2)[0])
        assert "then Resize" in app.queue("show", head)["text"]
        done = app.work_once(worker, 0, "--queue", "Reading,Later")
        assert [line[3] for line in done] == ["done", "done"] and done[0][1] == head, done
        assert sum(app.counts()[name][0] for name in ("reading", "later")) == 0
        # A batch: its last job runs after both, though one of them failed.
        app.fresh()
        assert app.run("batch") == ["2"]
        done = app.work_once(worker, 1)
        assert sorted(line[3] for line in done) == ["done", "done", "failed"] and done[-1][3] == "done"
        # The program starts to work on what comes later, and a stop lets the job that runs finish.
        app.fresh()
        process = begin(app, [*worker, "--service", app.service, "--read", app.app])
        try:
            seen = int(app.run("add")[0])
            until(lambda: app.counts()["reading"] == (0, 0, 0, 0))
            slow = int(app.run("add", 7)[0])
            until(lambda: app.counts()["reading"][2] == 1)
            if WINDOWS:
                process.kill()
            else:
                # To the whole group, as a terminal does: the service has a group of its own.
                os.killpg(process.pid, signal.SIGTERM)
                out, err = process.communicate(timeout=60)
                native = worker[0] != app.cli
                # A built program of an older compiler ends at once, and the job comes back.
                ended = native and not app.newer
                assert process.returncode == (-signal.SIGTERM if ended else 0 if native else 130), (process.returncode, out, err)
                assert f"#{seen} ".encode() in out and (ended or f"#{slow} ".encode() in out)
                assert app.counts()["reading"][:3] == ((0, 0, 1) if ended else (0, 0, 0))
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()


def steps(app, workers):
    """A handler that never ends uses up one job's steps, and the worker goes on."""
    app.fresh()
    endless = int(app.run("add", 9)[0])
    after = int(app.run("add")[0])
    out, err = app.kscript("worker", "once", "--json", code=1)
    assert [line["id"] for line in app.lines(out)] == [after] and "KS_STEP_LIMIT" in err
    assert app.counts()["reading"][2] == 1, endless


def processes(app):
    app.fresh()
    ids = {int(app.run("add")[0]) for _ in range(12)}
    out, _ = app.kscript("worker", "once", "--workers", 3, "--json")
    found = [line["id"] for line in app.lines(out)]
    assert sorted(found) == sorted(ids)
    for count in ("0", "17", "many"):
        assert app.refused("worker", "once", "--workers", count, code=2)["code"] == "KS_USAGE"
    if WINDOWS:
        return
    process = begin(app, [app.cli, "worker", "--workers", "2", "--service", app.service, "--read", app.app, "--json"])
    try:
        app.run("add", 7), app.run("add", 7)
        until(lambda: app.counts()["reading"][2] == 2)
        process.send_signal(signal.SIGINT)
        out, err = process.communicate(timeout=60)
        assert process.returncode == 130 and len(app.lines(out.decode())) == 2, (process.returncode, out, err)
        assert app.counts()["reading"] == (0, 0, 0, 0)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def queues(app):
    """kscript queue. Its worker is the one of the other tests."""
    app.fresh()
    empty = (0, 0, 0, 0)
    assert app.counts() == {name: empty for name in ("reading", "later", "lost", "mail")}
    for word in ("list", "failed"):
        assert app.queue(word)["jobs"] == []
    later = int(app.run("later")[0])
    [waits] = app.queue("list")["jobs"]
    assert (waits["id"], waits["queue"], waits["job"], waits["attempts"]) == (later, "later", "Resize", 0)
    assert 3500 < waits["dueInSeconds"] <= 3600 and app.queue("list", "Mail")["jobs"] == []
    ann, _ = map(int, app.run("mail"))
    app.work_once([app.cli, "worker"], 1)
    failed = app.queue("failed")["jobs"]
    # Under the queue where they failed, though another one keeps them.
    assert {(each["queue"], each["job"], each["error"]) for each in failed} == {("mail", "Send", "Refused"), ("mail", "Send", "")}
    first, second = (each["id"] for each in failed)
    for shown in (app.queue("list"), app.queue("failed"), app.queue()):
        assert MARK not in json.dumps(shown)
    shown = app.queue("show", first)["job"]
    assert json.loads(shown["fields"]) == {"to": "ann", "token": MARK} and shown["attempts"] == 2
    assert app.queue("show", later)["job"]["queue"] == "later"
    # Not found, no number, a queue that is not there, a word too many.
    app.queue("show", 999999, code=1)
    for words in (["show", "x"], ["show", "-1"], ["show"], ["show", "9" * 30], ["clear"], ["clear", "nobody"], ["list", "a", "b"], ["drop", "mail"], ["retry"]):
        app.queue(*words, code=2)
    # `retry` acts at once, and the job runs again with new attempts.
    app.queue("retry", first)
    app.queue("retry", first, code=1)
    assert [line[2] for line in app.work_once([app.cli, "worker"], 1)] == [1, 2]
    app.queue("retry", "--all")
    assert app.counts()["mail"][0] + app.counts()["lost"][0] > 0
    app.work_once([app.cli, "worker"], 1)
    app.queue("delete", app.queue("failed")["jobs"][0]["id"])
    assert len(app.queue("failed")["jobs"]) == 1
    # These two say what they would do first.
    assert app.queue("delete", "--all")["count"] == 1 and len(app.queue("failed")["jobs"]) == 1
    assert app.queue("delete", "--all", "--yes")["count"] == 1 and app.queue("failed")["jobs"] == []
    for _ in range(3):
        app.run("later")
    app.run("add")
    assert app.queue("clear", "Later")["count"] == 4 and app.counts()["later"][1] == 4
    assert app.queue("clear", "Later", "--yes")["count"] == 4
    assert app.counts() == {"reading": (1, 0, 0, 0), "later": empty, "lost": empty, "mail": empty}
    # A dead-letter queue may have jobs of its own. None of the three uses up an attempt of them.
    app.run("mail")
    app.work_once([app.cli, "worker", "--queue", "Mail"], 1)
    app.store.add("lost", 'kjob1:Resize:{"n":1}', 3)
    own = lambda: [(each["id"], each["attempts"]) for each in app.queue("list", "Lost")["jobs"] if each["job"] == "Resize"]
    before = own()
    assert [attempts for _, attempts in before] == [0, 0, 0]
    assert len(app.queue("failed")["jobs"]) == 2 and own() == before
    assert app.queue("retry", "--all")["count"] == 2 and own() == before
    app.work_once([app.cli, "worker", "--queue", "Mail"], 1)
    assert app.queue("delete", "--all", "--yes")["count"] == 2 and own() == before
    # A second page.
    app.store.add("later", "kjob1:Resize:{}", 101)
    page = app.queue("list", "later")
    more = app.queue("list", "later", "--after", page["jobs"][-1]["id"])
    assert (len(page["jobs"]), len(more["jobs"])) == (100, 1)
    assert app.refused("queue", env={"KSCRIPT_ENV": "prod"})["code"].startswith("KS_")


def at_once(app, binary):
    """The application calls its handler. Nothing is stored, and no service is there."""
    app.fresh()
    assert app.run("handle", 3, service=False) == ["resized 3 to 40x40", "true"]
    out, _ = app.call(binary, "handle", 3, service=False)
    assert out.split() == ["resized", "3", "to", "40x40", "true"]
    assert app.refused("run", "main.kscript", "handle", 3, service=False, read=False)["code"] == "KS_GRANT"
    now = ("--jobs", "now")
    assert app.run("add", 3, *now, service=False) == ["resized 3 to 40x40", "0"]
    assert app.run("later", 3, *now, service=False) == ["resized 3 to 40x40", "0"]
    # The error of the handler comes to the line that dispatches, and a job has one attempt.
    for words in (["add", 0], ["add", 8], ["mail"], ["all"], ["batch"]):
        assert app.refused("run", "main.kscript", *words, *now, service=False)["code"] == "KS_THROW", words
    # Also with a store: nothing may be queued by halves.
    assert app.refused("run", "main.kscript", "all", *now)["code"] == "KS_THROW"
    assert app.counts() == {name: (0, 0, 0, 0) for name in ("reading", "later", "lost", "mail")}
    for words in (["serve", "main.kscript"], ["build", "main.kscript", "--out", "x"], ["worker", "once"], ["queue"], ["schedule"]):
        assert app.refused(*words, *now, service=False, read=False)["code"] == "KS_JOBS_NOW", words
    assert app.refused("run", "main.kscript", "add", *now, service=False, env={"KSCRIPT_ENV": "prod"})["code"] == "KS_JOBS_NOW"
    out, _ = app.kscript("test", "app.test.kscript", *now, service=False)
    assert json.loads(out)["result"]["passed"] == 3
    out, _ = app.kscript("test", "app.test.kscript", service=False, code=1)
    assert [case["passed"] for case in json.loads(out)["result"]["cases"]] == [True, False, True]


def local(app, binary):
    """--service local: the program beside kscript, a store in the project, and what is refused."""
    beside = app.work / "bin"
    beside.mkdir(mode=0o700)
    cli = Path(shutil.copy2(app.cli, beside / f"kscript{SUFFIX}"))
    use = {"service": "local"}

    def kscript(*words, **more):
        return app.call(cli, *words, **(use | more))

    def refused(*words, **more):
        found = json.loads(kscript(*words, code=3, **more)[0])["diagnostics"][0]
        assert found["code"] == "KS_LOCAL_SERVICE", found
        return found

    refused("run", "main.kscript", "add")
    provider = Path(shutil.copy2(app.service, beside / f"kscript-services{SUFFIX}"))
    catalogue = json.dumps({"schemaVersion": 1, "files": {}}).encode()
    (beside / "kscript-libraries-v1.json").write_bytes(catalogue)
    # Without the index of a release nothing says which program is right.
    refused("run", "main.kscript", "add")
    system = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}[platform.system()]
    cpu = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}[platform.machine().lower()]
    index = {"schemaVersion": 1, "registry": "orimovo/kscript-libraries", "channel": "prerelease", "tag": "catalog/1.1", "sha256": {
        "kscript-libraries-v1.json": sha256(catalogue).hexdigest(), f"kscript-services-{system}-{cpu}{SUFFIX}": sha256(provider.read_bytes()).hexdigest()}}
    (beside / "kscript-registry-v1.json").write_text(json.dumps(index), encoding="utf-8")
    made = app.app / ".kscript/services"
    assert not made.exists()
    first, said = kscript("run", "main.kscript", "add")
    second, again = kscript("run", "main.kscript", "add")
    assert said and not again and "output" in json.loads(first)["result"] and "output" in json.loads(second)["result"]
    # One store for every command, whichever folder it starts in.
    assert json.loads(kscript("queue", read=False)[0])["result"]["queues"][0]["ready"] == 2
    out, _ = kscript("worker", "once", "--json")
    assert [line["result"] for line in app.lines(out)] == ["done", "done"]
    settings = json.loads((made / "kscript-services.json").read_text(encoding="utf-8"))
    assert list(settings) == ["jobs"] and Path(settings["jobs"]).samefile(made / "jobs.sqlite")
    assert (made / ".gitignore").read_text() == "*\n"
    if not WINDOWS:
        assert made.stat().st_mode & 0o777 == 0o700
        assert all(each.stat().st_mode & 0o077 == 0 for each in made.iterdir())
        # What a project brings along is not used: neither its program nor its settings.
        (made / "kscript-services").write_text("#!/bin/sh\necho used > used\n")
        (made / "kscript-services.json").write_text(json.dumps(settings | {"database": "/tmp/x"}))
        made.chmod(0o755)
        kscript("run", "main.kscript", "add")
        assert not (made / "used").exists() and made.stat().st_mode & 0o777 == 0o700
        assert json.loads((made / "kscript-services.json").read_text()) == settings
        # A link in the place of a file, of the folder or of its parent.
        outer = made.parent
        for place in (made / "jobs.sqlite", made / "kscript-services.json", made / "kscript-services", made, outer):
            aside = app.app / "aside"
            place.rename(aside)
            place.symlink_to(aside)
            refused("run", "main.kscript", "add")
            place.unlink()
            aside.rename(place)
        (made / "jobs.sqlite").rename(app.app / "aside")
        os.link(app.app / "aside", made / "jobs.sqlite")
        refused("run", "main.kscript", "add")
        (app.app / "aside").unlink()
    # The provider refuses what its settings do not name.
    (app.app / "more.kscript").write_text('import "kscript/service" as service\necho service.call(["database.query", "SELECT 1", "[]"]).code\n', encoding="utf-8")
    assert json.loads(kscript("run", "more.kscript")[0])["result"]["output"] == "denied"
    refused("run", "main.kscript", "add", "--edit", app.app)
    refused("build", "main.kscript", "--out", "x", read=False)
    refused("run", "main.kscript", "add", env={"KSCRIPT_ENV": "prod"})
    # Tests get a store of their own, which is gone afterwards.
    before = json.loads(kscript("queue", read=False)[0])["result"]["queues"]
    out, _ = kscript("test", "app.test.kscript", code=1)
    assert [case["passed"] for case in json.loads(out)["result"]["cases"]] == [True, False, True]
    assert json.loads(kscript("queue", read=False)[0])["result"]["queues"] == before
    # A built program has no word for it.
    app.call(binary, "add", code=3, service="local")
    # Another program under the same name.
    with provider.open("ab") as file:
        file.write(b"x")
    refused("run", "main.kscript", "add")


LIMITED = '''import "kscript/job" as job
import "kscript/queue" as queue
queue Slow(retries: 2, backoff: 0s, lease: 30s) {}
job Sleep(queues: [Slow], timeout: 1s) {
    n: int
    note: string = "__MARK__"
    fn handle(item: Sleep): bool {
        if item.n == 1 { wait(20s) }
        if item.n == 2 {
            while true { wait(1ms) }
        }
        echo "version one slept {item.n}"
        return true
    }
    fn failed(item: Sleep, why: queue.Reason) {
        echo "gave up on {item.n}: {why.code}"
    }
}
job Boom(queues: [Slow]) {
    n: int
    fn handle(item: Boom): bool { throw Broken "no" }
    fn failed(item: Boom, why: queue.Reason) {
        echo "lost {item.n}: {why.error}"
        if item.n == 1 { throw Broken "the hook too" }
    }
}
queue Short(retries: 1, backoff: 0s, lease: 9s) {}
queue Brief(retries: 1, backoff: 0s, lease: 2s) {}
// No `timeout:`, so the lease of the queue gives the time.
job Nap(queues: [Short]) {
    n: int
    fn handle(item: Nap): bool {
        if item.n > 0 { wait(20s) }
        return true
    }
    fn failed(item: Nap, why: queue.Reason) {
        echo "nap {item.n}: {why.code}"
        if item.n == 2 {
            wait(30s)
            echo "the hook went on"
        }
    }
}
job Blink(queues: [Brief]) {
    n: int
    fn handle(item: Blink): bool {
        wait(20s)
        return true
    }
}
fn main(what: string, number: int) {
    if what == "nap" { echo Nap->dispatch(n: number) }
    if what == "blink" { echo Blink->dispatch(n: number) }
    if what == "sleep" { echo Sleep->dispatch(n: number) }
    if what == "boom" { echo Boom->dispatch(n: number) }
}
'''.replace("__MARK__", MARK)


def limited(app, built):
    """A time limit for a job, `failed`, `--max-time`, a changed file and a store that is away."""
    main = app.app / "main.kscript"
    main.write_text(LIMITED, encoding="utf-8")
    app.kscript("build", "worker", "--out", built, service=False, read=False)
    for worker in ([app.cli, "worker"], [str(built)]):
        native = worker[0] != app.cli
        words = ["once", *(["--log", "json"] if native else ["--json"])]
        for number in (1, 2):
            app.fresh()
            slow = int(app.run("sleep", number)[0])
            out, err = app.call(*worker, *words, code=1)
            said = out + err
            done = app.lines("\n".join(line for line in out.split("\n") if line.startswith('{"at":')))
            assert [(line["id"], line["attempt"], line["result"], line["reason"]) for line in done] == [(slow, 1, "retry", "timeout"), (slow, 2, "failed", "timeout")], said
            # Neither the payload nor the lease of a timed job reaches a log, and nothing of it is written down.
            assert MARK not in said and "lease" not in err, said
            assert app.store.rows("SELECT count(*) FROM jobs WHERE name LIKE 'ks-held%'") == [("0",)]
            # Once, after the last attempt.
            assert said.count(f"gave up on {number}: timeout") == 1, said
            assert [(each["job"], each["code"]) for each in app.queue("failed")["jobs"]] == [("Sleep", "timeout")]
        for none in ("0", "-1"):
            app.call(*worker, f"--max-time={none}", code=2)
        for number in (0, 1):
            app.fresh()
            app.run("boom", number)
            out, err = app.call(*worker, *words, code=1)
            assert (out + err).count(f"lost {number}: Broken") == 1, (out, err)
            assert ("failed() threw Broken" in out + err) == (number == 1), (out, err)
        # Without `timeout:` a job has the lease less 5 seconds, never under 1, and `failed` the
        # whole lease.
        for what, number, seconds in (("nap", 1, 4), ("blink", 1, 1), ("nap", 2, 13)):
            app.fresh()
            job = int(app.run(what, number)[0])
            begun = time.monotonic()
            out, err = app.call(*worker, *words, code=1)
            took = time.monotonic() - begun
            said = out + err
            assert [(each["job"], each["code"]) for each in app.queue("failed")["jobs"]] == [("Nap" if what == "nap" else "Blink", "timeout")], said
            assert seconds <= took < seconds + 6, (what, number, took, said)
            # With `--json`, a turn that ends in an error says the error and not its lines.
            if number == 2:
                assert "task ran out of time" in said and "the hook went on" not in said, said
            elif what == "nap":
                assert said.count(f"nap {number}: timeout") == 1, said
        # A job within its time, and a worker that ends by itself between two jobs.
        app.fresh()
        app.run("sleep", 0)
        begun = time.monotonic()
        out, err = app.call(*worker, "--max-time", "3")
        assert "version one slept 0" in out + err and 3 <= time.monotonic() - begun < 30, (out, err)
        assert app.counts()["slow"] == (0, 0, 0, 0)
    if WINDOWS:
        return

    def next_job():
        app.run("sleep", 0)
        until(lambda: app.counts()["slow"] == (0, 0, 0, 0))

    # Killed in a timed job: the store has the job and no copy of it.
    app.fresh()
    app.run("sleep", 1)
    process = begin(app, [app.cli, "worker", "--service", app.service, "--read", app.app])
    try:
        until(lambda: app.counts()["slow"][2] == 1)
        process.kill()
        process.communicate()
        assert app.store.rows("SELECT count(*) FROM jobs WHERE payload LIKE '%" + MARK + "%'") == [("1",)]
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()

    # A running worker takes up a changed file, and keeps the old one while it does not load.
    app.fresh()
    process = begin(app, [app.cli, "worker", "--service", app.service, "--read", app.app])
    try:
        next_job()
        main.write_text(LIMITED.replace("version one", "version two"), encoding="utf-8")
        time.sleep(3)
        next_job()
        main.write_text(LIMITED.replace("version one", "version three") + "nonsense(", encoding="utf-8")
        time.sleep(3)
        # `kscript queue` cannot read the broken file, so wait and then look.
        app.store.add("slow", 'kjob1:Sleep:{"n":0,"note":"x"}', 1)
        time.sleep(5)
        process.send_signal(signal.SIGTERM)
        out, err = process.communicate(timeout=60)
        assert out.count(b"version one") == 1 and out.count(b"version two") == 2, (out, err)
        assert b"do not load" in err, err
    finally:
        main.write_text(LIMITED, encoding="utf-8")
        if process.poll() is None:
            process.kill()
            process.communicate()
    # A built worker goes on when its store is away for a while.
    app.fresh()
    process = begin(app, [built, "--service", app.service])
    hidden = app.config.with_suffix(".away")
    try:
        next_job()
        app.config.rename(hidden)
        provider = until(lambda: subprocess.run(["pgrep", "-P", str(process.pid)], capture_output=True, text=True).stdout.split())
        os.kill(int(provider[0]), signal.SIGKILL)
        time.sleep(3)
        assert process.poll() is None, process.communicate()
        hidden.rename(app.config)
        next_job()
        process.send_signal(signal.SIGTERM)
        out, err = process.communicate(timeout=60)
        assert process.returncode == 0 and b"KS_" in err, (process.returncode, out, err)
    finally:
        if hidden.exists():
            hidden.rename(app.config)
        if process.poll() is None:
            process.kill()
            process.communicate()


def documented(app):
    """The first example of the worker's README, and the jobs that ran before."""
    guide = (ROOT / "libraries/kscript-worker/README.md").read_text(encoding="utf-8")
    files = dict(zip(("jobs.kscript", "main.kscript"), re.findall(r"```kscript fragment\n(.*?)```", guide, re.S)))
    commands = re.search(r"```sh\n(.*?)```", guide, re.S)[1].splitlines()
    old = {name: (app.app / name).read_text(encoding="utf-8") for name in files}
    for name, text in files.items():
        (app.app / name).write_text(text, encoding="utf-8")
    out = [app.kscript(*command.replace(" --service local", "").split()[1:])[0] for command in commands]
    assert len(out) == 2 and "Dune" in out[1], out
    for name, text in old.items():
        (app.app / name).write_text(text, encoding="utf-8")


STORES = ("sqlite", "postgres", "redis")


def selected_places(work, databases, only):
    if only is None:
        return places(work, databases)
    if only == "sqlite":
        return [work]
    if only == "postgres" and databases and all(url.startswith(("postgresql://", "postgres://")) for url in databases):
        return databases
    redis = os.environ.get("KSCRIPT_TEST_REDIS", "")
    if only == "redis" and redis.startswith(("redis://", "rediss://")):
        return [redis]
    raise SystemExit(f"Missing {only} store for the worker test")


def main():
    if sys.argv[1:] == ["--list"]:
        print(*STORES, sep="\n")
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("databases", nargs="*")
    parser.add_argument("--only", choices=STORES)
    args = parser.parse_args()
    cli, provider = str(args.cli.resolve()), args.provider.resolve()
    # Not the menu of `context`, which lists it only inside a project that has the package.
    if subprocess.run([cli, "help", "worker"], capture_output=True).returncode != 0:
        if args.only:
            raise SystemExit("The selected worker test requires kscript worker")
        print("::warning title=Skipped test::skipped: this compiler has no kscript worker")
        return
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        selected = selected_places(work, args.databases, args.only)
        app = App(cli, provider, work)
        binary, worker = app.app / f"program{SUFFIX}", app.app / f"built{SUFFIX}"
        app.kscript("build", "main.kscript", "--out", binary, service=False, read=False)
        app.kscript("build", "worker", "--out", worker, service=False, read=False)
        for place in selected:
            stores = []

            def fresh():
                for store in stores:
                    store.drop()
                stores[:] = [Store(place).write(app.config)]
                app.store = stores[0]
                # The first call makes the tables.
                app.queue()

            app.fresh = fresh
            jobs(app, ([cli, "worker"], [str(worker)]))
            processes(app)
            queues(app)
            if place is app.work:
                steps(app, None)
                app.fresh()
                documented(app)
                at_once(app, binary)
                local(app, binary)
                if app.newer:
                    text = (app.app / "main.kscript").read_text(encoding="utf-8")
                    limited(app, app.app / f"limited{SUFFIX}")
                    (app.app / "main.kscript").write_text(text, encoding="utf-8")
            for store in stores:
                store.drop()
            print("tested on", "SQLite" if place is app.work else str(place).split(":")[0])


if __name__ == "__main__":
    main()
