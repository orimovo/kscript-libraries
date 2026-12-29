"""Queues on a named connection: `queue Q(connection: "slow")` with `jobsNamed` in kscript-services.json.

Run with python3 -B tests/queue_connections.py /path/to/kscript /path/to/kscript-services.
First every queue is on the named store and there is no `jobs` store, so a call that forgets the
connection is refused. Then both stores, whose job numbers are their own.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import newer


ROOT = Path(__file__).resolve().parents[1]
SUFFIX = ".exe" if os.name == "nt" else ""
NAMES = ("calendar", "convert", "csv", "io", "job", "json", "queue", "schedule", "service", "timezone", "worker")
GRANTED = ("job", "queue", "schedule", "worker")

QUEUES = '''queue Lost(connection: "slow") {}
queue Mail(retries: 2, backoff: 0s, deadLetter: Lost, connection: "slow") {}
queue Later(retries: 3, backoff: 0s, connection: "slow") {}
queue Reading(retries: 1__DEFAULT__) {}
'''
MAIN = '''import "kscript/calendar" as calendar
import "kscript/job" as job
import "kscript/queue" as queue
import "kscript/schedule" as schedule
__QUEUES__
job Resize(queues: [Reading, Later]) {
    n: int
    fn handle(item: Resize): bool {
        if item.n == 6 { return job.giveUp("no 6") }
        if item.n == 11 {
            let now = job.current()
            if now?.attempt != 1 or "{now?.queue}" != "later" { throw Broken "not the running job" }
        }
        return item.n > 0
    }
}
job Send(queues: [Mail]) {
    to: string
    fn handle(item: Send): bool { return false }
}
fn main(what: string, number?: int) {
    let n = number ?? 1
    if what == "add" { echo Resize->dispatch(n: n) }
    if what == "give" { echo Resize->dispatch(n: n, on: Later) }
    if what == "later" { echo Resize->dispatch(n: n, on: Later, delay: 1h) }
    if what == "mail" { echo Send->dispatch(to: "ann") }
    if what == "send" { echo Resize->prepare(n: n, on: Later)->send() }
    if what == "chain" { echo job.chain([Resize->prepare(n: 1), Resize->prepare(n: n, on: Later)])->send() }
    if what == "twin" {
        echo job.chain([Resize->prepare(n: 1), Resize->prepare(n: 2, on: Later)])->send()
        echo job.chain([Resize->prepare(n: 1, on: Later), Resize->prepare(n: n, on: Later)])->send()
    }
    if what == "at" {
        let moment = calendar.fromUnix(queue.clock("slow")->divFloor(1000) + 3600)
        echo Resize->dispatch(n: n, on: Later, at: moment)
        echo Resize->prepare(n: n, on: Later, at: moment)->send()
    }
    if what == "batch" { echo job.batch("many", [Resize->prepare(n: 1, on: Later), Resize->prepare(n: 0, on: Later)], whenFinished: Resize->prepare(n: 5, on: Later)).total }
    if what == "tick" { echo schedule.runDue([schedule.job(Resize->prepare(n: 1, on: Later), every: 1h)])[0].fired }
}
'''


# The methods of a queue block, which only the top level of a file reaches.
METHODS = '''import "kscript/job" as job
import "kscript/queue" as queue
queue Lost(connection: "slow") {}
queue Flaky(retries: 2, backoff: 0s, deadLetter: Lost, connection: "slow") {}
queue Timed(retries: 3, retryFor: 1h, connection: "slow") {}
queue Once(retries: 1, backoff: 0s, connection: "slow") {}
job Noop(queues: [Flaky]) {
    n: int
    fn handle(item: Noop): bool { return true }
}
let failing = fn(payload: string): queue.Answer => {ok: false, code: "failed"}

let id = queue.enqueue(Flaky.name, "a", maxAttempts: 2, connection: "slow")
assert(Flaky->size() == 1 and Flaky->waiting()->map(fn(row) => row.id) == [id])
let first = Flaky->work(failing, maxIdlePolls: 1)
let second = Flaky->work(failing, maxIdlePolls: 1)
assert(Flaky->size() == 0 and Lost->counts().ready == 1)
assert(Lost->clear() == 1)

let timed = queue.enqueue(Timed.name, "b", maxAttempts: 3, connection: "slow")
let tried = Timed->work(failing, maxIdlePolls: 1)
assert(Timed->counts().delayed == 1 and Timed->clear() == 1)

let once = queue.enqueue(Once.name, "c", maxAttempts: 1, connection: "slow")
let ran = Once->work(failing, maxIdlePolls: 1)
let failed = Once->failures()
assert(failed.length == 1 and Once->rerun(failed[0].id))
let again = Once->work(failing, maxIdlePolls: 1)
assert(Once->rerunAll() == 1)
let third = Once->work(failing, maxIdlePolls: 1)
assert(Once->forget(Once->failures()[0].id))
let more = queue.enqueue(Once.name, "d", maxAttempts: 1, connection: "slow")
let fourth = Once->work(failing, maxIdlePolls: 1)
assert(Once->forgetAll(olderThan: 1h) == 0 and Once->forgetAll() == 1)

let sent = Noop->dispatch(n: 2)
assert(job.fake()->collect(Flaky)->count(Noop) == 1)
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
        self.env = {name: value for name, value in os.environ.items() if name != "KSCRIPT_ENV" and not name.startswith("KSCRIPT_TEST")}
        self.env["KSCRIPT_HOME"] = str(work / "home")

    def project(self, both, name):
        """New stores, with `Reading` in the `jobs` store when `both`."""
        settings = {"jobsNamed": {"slow": str(self.work / f"{name}-slow.db")}}
        if both:
            settings["jobs"] = str(self.work / f"{name}-main.db")
        self.config.write_text(json.dumps(settings), encoding="utf-8")
        queues = QUEUES.replace("__DEFAULT__", "" if both else ', connection: "slow"')
        (self.app / "main.kscript").write_text(MAIN.replace("__QUEUES__", queues), encoding="utf-8")
        self.kscript("lock", "main.kscript", service=False, read=False)

    def kscript(self, *words, code=0, service=True, read=True):
        args = [str(self.cli), *(str(word) for word in words)]
        if service:
            args += ["--service", str(self.service)]
        if read:
            args += ["--read", str(self.app)]
        done = subprocess.run(args, cwd=self.app, env=self.env, capture_output=True, timeout=120)
        out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        assert done.returncode == code, (args, done.returncode, out, err)
        return out

    def run(self, *words, code=0):
        out = self.kscript("run", "main.kscript", *words, code=code)
        return json.loads(out)["result"]["output"].split("\n") if code == 0 else out

    def queue(self, *words, code=0):
        result = json.loads(self.kscript("queue", *words, code=code, read=False))["result"]
        assert result["exitCode"] == code, result
        return result

    def counts(self):
        return {row["queue"]: tuple(row[name] for name in ("ready", "delayed", "running", "failed")) for row in self.queue()["queues"]}

    def work_once(self, code=0):
        out = self.kscript("worker", "once", "--json", code=code)
        lines = [json.loads(line) for line in out.split("\n") if line.startswith("{")]
        return [(line["job"], line["id"], line["attempt"], line["result"]) for line in lines]


def named_only(app):
    app.project(False, "one")
    first = int(app.run("add")[0])
    assert app.work_once() == [("Resize", first, 1, "done")]
    wrong = int(app.run("add", 0)[0])
    assert app.work_once(1) == [("Resize", wrong, 1, "failed")]
    assert [row["id"] for row in app.queue("failed", "Reading")["jobs"]] == [wrong]
    app.queue("show", wrong)
    app.queue("retry", wrong)
    assert app.counts()["reading"] == (1, 0, 0, 0)
    assert app.work_once(1) == [("Resize", wrong, 1, "failed")]
    app.queue("delete", wrong)
    assert app.counts()["reading"] == (0, 0, 0, 0)

    # Both attempts, then the letter in the dead-letter queue, then back and away.
    mail = int(app.run("mail")[0])
    assert app.work_once(1) == [("Send", mail, 1, "retry"), ("Send", mail, 2, "failed")]
    letters = app.queue("failed")["jobs"] or []
    waiting = app.queue("list", "Lost")["jobs"]
    assert len(letters) + len(waiting) == 1, (letters, waiting)

    given = int(app.run("give", 6)[0])
    assert app.work_once(1) == [("Resize", given, 1, "failed")]
    running = int(app.run("give", 11)[0])
    assert app.work_once() == [("Resize", running, 1, "done")]
    app.run("chain", 2)
    assert [line[3] for line in app.work_once()] == ["done", "done"]
    app.run("later", 3)
    assert app.counts()["later"][1] == 1
    assert [row["queue"] for row in app.queue("list", "Later")["jobs"]] == ["later"]
    assert app.queue("clear", "Later")["count"] == 1
    app.queue("clear", "Later", "--yes")
    assert app.counts()["later"][:3] == (0, 0, 0)
    app.run("send", 2)
    assert [line[3] for line in app.work_once()] == ["done"]
    # The moment of `at:` is read by the clock of the store that gets the job.
    assert len(app.run("at", 4)) == 2
    assert app.counts()["later"][:3] == (0, 2, 0)


def methods(app):
    app.project(False, "four")
    (app.app / "methods.test.kscript").write_text(METHODS, encoding="utf-8")
    app.kscript("test", "methods.test.kscript")


def both_stores(app):
    app.project(True, "two")
    here, there = int(app.run("add", 0)[0]), int(app.run("give", 6)[0])
    assert here == there == 1
    assert app.counts()["reading"][0] == 1 and app.counts()["later"][0] == 1
    # One number, two stores: the command asks which queue.
    app.queue("show", 1, code=2)
    assert app.queue("show", 1, "Later")["job"]["queue"] == "later"
    assert app.queue("show", 1, "Reading")["job"]["queue"] == "reading"
    assert [line[3] for line in app.work_once(1)] == ["failed", "failed"]
    assert len(app.queue("failed")["jobs"]) == 2

    # A batch whose jobs are in the named store, its records in the store of `jobs`.
    assert app.run("batch") == ["2"]
    done = app.work_once(1)
    assert sorted(line[3] for line in done if line[3] != "retry") == ["done", "done", "failed"], done

    assert app.run("tick") == ["true"]
    assert app.counts()["later"][0] == 1
    assert [line[3] for line in app.work_once()] == ["done"]


def twin_chains(app):
    """Two stores give their jobs the same numbers. A chain from each keeps its own next step."""
    for name, number in (("five", 2), ("six", 3)):
        app.project(True, name)
        first, second = app.run("twin", number)
        assert first == second == "1", (first, second)
        done = []
        for _ in range(6):
            done += [line[3] for line in app.work_once()]
        assert done == ["done"] * 4, (number, done)
        assert app.counts()["later"] == (0, 0, 0, 0)


def environments(app):
    """Each environment has a provider folder of its own, with the service program and its
    settings. The same program then keeps other connections and other failed jobs, and the
    worker of an environment takes the queues in the order that its command names."""
    app.project(True, "staging")
    staging = app.service
    other = app.work / "production"
    other.mkdir(mode=0o700)
    production = Path(shutil.copy2(staging, other / staging.name))
    config = other / app.config.name
    config.touch(mode=0o600)
    config.write_text(json.dumps({"jobs": str(app.work / "production-main.db"),
                                  "jobsNamed": {"slow": str(app.work / "production-slow.db")}}), encoding="utf-8")

    app.run("add", 0)
    assert app.work_once(1) == [("Resize", 1, 1, "failed")]
    app.run("add")
    app.run("give", 1)
    assert app.counts()["reading"] == (1, 0, 0, 1) and app.counts()["later"][0] == 1

    app.service = production
    assert app.counts()["reading"] == (0, 0, 0, 0) and app.counts()["later"][0] == 0
    assert not app.queue("failed")["jobs"]
    for order in (["later", "reading"], ["reading", "later"]):
        app.run("give", 2)
        app.run("add", 3)
        names = ",".join(name.title() for name in order)
        done = app.kscript("worker", "once", "--queue", names, "--json")
        assert [json.loads(line)["queue"] for line in done.split("\n") if line.startswith("{")] == order, done

    app.service = staging
    assert app.counts()["reading"] == (1, 0, 0, 1) and app.counts()["later"][0] == 1
    assert [row["queue"] for row in app.queue("failed")["jobs"]] == ["reading"]


def refused(app):
    app.project(False, "three")
    source = (app.app / "main.kscript").read_text(encoding="utf-8")
    for found, put in (('connection: "slow") {}\nqueue Mail', 'connection: "slow") {}\nqueue Nowhere(connection: "missing") {}\nqueue Mail'),):
        (app.app / "main.kscript").write_text(source.replace(found, put).replace("queues: [Reading, Later]", "queues: [Nowhere]").replace("on: Later", "on: Nowhere"), encoding="utf-8")
    out = app.run("add", code=3)
    assert "jobsNamed" in out, out
    # A dead-letter queue is in the same store as the queues that name it.
    (app.app / "main.kscript").write_text(source.replace('queue Lost(connection: "slow")', "queue Lost()"), encoding="utf-8")
    out = app.run("add", code=3)
    assert "KS_THROW" in out, out


def main():
    cli, provider = (Path(word).resolve() for word in sys.argv[1:3])
    with tempfile.TemporaryDirectory() as folder:
        app = App(cli, provider, Path(folder).resolve())
        named_only(app)
        methods(app)
        both_stores(app)
        twin_chains(app)
        environments(app)
        refused(app)
    print("queue connection checks passed")


if __name__ == "__main__":
    main()
