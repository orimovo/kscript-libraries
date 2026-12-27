"""kscript/event: every listener of something that happened gets a job of its own, run by kscript worker.

Run with python3 -B tests/events.py /path/to/kscript /path/to/kscript-services.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import newer
from provider_store import Store


ROOT = Path(__file__).resolve().parents[1]
SUFFIX = ".exe" if os.name == "nt" else ""
NAMES = ("calendar", "convert", "csv", "event", "io", "job", "json", "queue", "service", "worker")
GRANTED = ("event", "job", "queue", "worker")
EVENTS = '''import "kscript/event" as event
import "kscript/queue" as queue
export queue Mail(retries: 2, backoff: 0s) {}
export event OrderPlaced {
    id: int
    note: string
}
export event Quiet {
    id: int
}
'''
# Each listener takes the fields that it declares. A text may also be taken as one that can be null.
LISTENER = '''import "kscript/job" as job
import "../events.kscript" as events
export job __NAME__(queues: [events.Mail], on: events.OrderPlaced) {
    __FIELDS__
    fn handle(item: __NAME__): bool {
        __BODY__
    }
}
'''
MAIN = '''import "kscript/event" as event
import "kscript/job" as job
import "./events.kscript" as events
fn main(what: string, key?: string) {
    if what == "record" {
        let recorded = job.fake()->addAll(events.OrderPlaced->listeners(id: 7, note: "gift"))
        echo recorded.dispatched->map(fn(each) => each.payload)->join("\\n")
    }
    if what == "happen" { echo events.OrderPlaced->happened(id: 7, note: "gift", key: key ?? "")->toJson() }
    if what == "quiet" { echo events.Quiet->happened(id: 1)->toJson() }
    if what == "long" {
        try { echo events.OrderPlaced->happened(id: 7, note: "n"->repeat(9000)) } catch err { echo err.type }
    }
    if what == "key" {
        try { echo events.OrderPlaced->happened(id: 7, note: "gift", key: key ?? "")->toJson() } catch err { echo err.type }
    }
    if what == "refused" {
        try { echo events.OrderPlaced->happened(id: 7, note: "gift") } catch err { echo err.type }
    }
}
'''
TEST = '''import "kscript/event" as event
import "kscript/job" as job
import "./events.kscript" as events
import "./listeners/receipt.kscript" as receipt
fn testListeners() {
    let recorded = job.fake()->addAll(events.OrderPlaced->listeners(id: 7, note: "gift"))
    assert(recorded->count(receipt.Receipt()) == 1 and recorded.dispatched.length == 2)
}
'''


def listener(name, fields, body):
    return LISTENER.replace("__NAME__", name).replace("__FIELDS__", fields).replace("__BODY__", body)


FILES = {
    "events.kscript": EVENTS,
    "main.kscript": MAIN,
    "app.test.kscript": TEST,
    "listeners/receipt.kscript": listener("Receipt", "id: int", 'echo "receipt {item.id}"\n        return true'),
    "listeners/stock.kscript": listener("Stock", "id: int\n    note: string?", 'echo "stock {item.id} {item.note ?? "-"}"\n        return true'),
}


class App:
    def __init__(self, cli, provider, work):
        self.cli, self.work = cli, work
        private = work / "provider"
        private.mkdir(mode=0o700)
        self.service = Path(shutil.copy2(provider, private / f"kscript-services{SUFFIX}"))
        self.config = private / "kscript-services.json"
        self.config.touch(mode=0o600)
        self.app = work / "app"
        (self.app / "listeners").mkdir(parents=True)
        for name in NAMES:
            shutil.copytree(ROOT / "libraries" / f"kscript-{name}", self.app / f"kscript-{name}")
            newer.loosen(self.app / f"kscript-{name}")
        self.manifest({f"kscript/{name}": {"path": f"kscript-{name}", **({"service": True} if name in GRANTED else {})} for name in NAMES})
        for name, text in FILES.items():
            self.write(name, text)
        self.env = {name: value for name, value in os.environ.items() if name != "KSCRIPT_ENV" and not name.startswith("KSCRIPT_TEST")}
        self.env["KSCRIPT_HOME"] = str(work / "home")

    def manifest(self, dependencies):
        self.write("kscript.json", json.dumps({"schemaVersion": 1, "dependencies": dependencies}))

    def write(self, name, text):
        (self.app / name).write_text(text, encoding="utf-8")

    def call(self, *words, code=0, service=True):
        args = [str(word) for word in words]
        if service:
            args += ["--service", str(self.service)]
        done = subprocess.run(args, cwd=self.app, env=self.env, capture_output=True, timeout=120)
        out, err = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        assert done.returncode == code, (args, done.returncode, out, err)
        return out

    def run(self, *words, **more):
        out = self.call(self.cli, "run", "main.kscript", *words, **more)
        return json.loads(out)["result"]["output"].split("\n")

    def refused(self, *words, code=3, **more):
        return json.loads(self.call(self.cli, *words, code=code, **more))["diagnostics"][0]["code"]

    def waiting(self):
        """Jobs that are ready, running or failed in the queue of the listeners."""
        out = self.call(self.cli, "queue")
        row = {row["queue"]: row for row in json.loads(out)["result"]["queues"]}["mail"]
        return row["ready"], row["running"], row["failed"]

    def worked(self, worker, code=0):
        built = worker != [self.cli, "worker"]
        out = self.call(*worker, "once", *(["--log", "json"] if built else ["--json"]), code=code)
        lines = [json.loads(line) for line in out.split("\n") if line.startswith("{")]
        return [(line["job"], line["attempt"], line["result"]) for line in lines]


def listeners(app, fresh):
    fresh()
    # What would be queued, in the order of the files, without a store.
    recorded = app.run("record", service=False)
    assert [line.split(":", 2)[1] for line in recorded] == ["Receipt", "Stock"], recorded
    assert [json.loads(line.split(":", 2)[2]) for line in recorded] == [{"id": 7}, {"id": 7, "note": "gift"}]
    out = app.call(app.cli, "test", "app.test.kscript", service=False)
    assert json.loads(out)["result"]["passed"] == 1
    # Nobody listens: nothing is asked of a store.
    assert app.run("quiet", service=False) == ["[]"]
    # `kscript worker` and the built worker find the listeners without an import.
    built = app.app / f"built{SUFFIX}"
    app.call(app.cli, "build", "worker", "--out", built, service=False)
    for worker in ([app.cli, "worker"], [str(built)]):
        fresh()
        assert len(json.loads(app.run("happen")[0])) == 2
        assert app.worked(worker) == [("Receipt", 1, "done"), ("Stock", 1, "done")]


def repeated(app, fresh):
    fresh()
    first = app.run("happen", "order-7")
    assert app.run("happen", "order-7") == first and app.waiting() == (2, 0, 0)
    # Without a key each time is a time of its own.
    app.run("happen")
    assert app.waiting() == (4, 0, 0)


def one_fails(app, fresh):
    app.write("listeners/audit.kscript", listener("Audit", "id: int", "return false"))
    fresh()
    app.run("happen")
    # Only the one that failed is tried again.
    done = app.worked([app.cli, "worker"], code=1)
    assert sorted(done) == [("Audit", 1, "retry"), ("Audit", 2, "failed"), ("Receipt", 1, "done"), ("Stock", 1, "done")], done
    assert app.waiting() == (0, 0, 1)
    (app.app / "listeners/audit.kscript").unlink()


def limits(app, fresh):
    fresh()
    # The job of the second listener would be too large: the first one is not queued either.
    assert app.run("long") == ["JobError"] and app.waiting() == (0, 0, 0)
    # The longest key that the store takes, for the longer of the two names, and one byte more.
    most = 256 - len("ks-event-OrderPlaced-Receipt-")
    assert app.run("key", "k" * (most + 1)) == ["EventError"] and app.waiting() == (0, 0, 0)
    assert len(json.loads(app.run("key", "k" * most)[0])) == 2


def refusals(app, fresh):
    fresh()
    # A listener with a field that the event does not give, or gives as another type.
    for fields in ("id: int\n    price: int", "id: string", "id: int?\n    note: int"):
        app.write("listeners/wrong.kscript", listener("Wrong", fields, "return true"))
        assert app.run("refused") == ["EventError"], fields
        assert app.waiting() == (0, 0, 0)
    # Two listeners with one name: a worker could not tell their jobs apart.
    app.write("listeners/wrong.kscript", listener("Receipt", "id: int", "return true"))
    assert app.run("refused") == ["EventError"] and app.waiting() == (0, 0, 0)
    assert app.refused("worker", "once") == "KS_DUPLICATE"
    # Another event under the name of this one.
    app.write("twin.kscript", 'import "kscript/event" as event\nexport event OrderPlaced {\n    id: int\n}\n')
    other = listener("Wrong", "id: int", "return true").replace('import "../events.kscript" as events', 'import "../events.kscript" as events\nimport "../twin.kscript" as twin')
    app.write("listeners/wrong.kscript", other.replace("on: events.OrderPlaced", "on: twin.OrderPlaced"))
    assert app.run("refused") == ["EventError"] and app.waiting() == (0, 0, 0)
    # ⚠️ With the same fields nothing tells the two apart, as the README says: the other event
    # reaches these listeners. A compiler that gives a block an identity changes this.
    app.write("twin.kscript", 'import "kscript/event" as event\nexport event OrderPlaced {\n    id: int\n    note: string\n}\n')
    app.write("listeners/wrong.kscript", other.replace("on: events.OrderPlaced", "on: twin.OrderPlaced"))
    assert app.run("refused") != ["EventError"] and app.waiting() == (3, 0, 0)
    fresh()
    (app.app / "twin.kscript").unlink()
    # A file of plain functions, as `kscript make listener` writes it, is no listener and no fault.
    app.write("listeners/wrong.kscript", "export fn handle(): bool => true\n")
    assert len(app.run("record", service=False)) == 2
    (app.app / "listeners/wrong.kscript").unlink()


def without_rights(app, fresh):
    """A package that was not given the service cannot queue the listeners, or its own jobs."""
    fresh()
    kit = app.app / "kit"
    (kit / "src").mkdir(parents=True)
    kit.joinpath("kscript.json").write_text(json.dumps({"schemaVersion": 1, "name": "acme/kit", "kind": "library", "version": "0.1.0",
        "exports": {".": "src/index.kscript"}, "dependencies": {"kscript/event": {"shared": True}}, "capabilities": []}), encoding="utf-8")
    kit.joinpath("src/index.kscript").write_text('''import "kscript/event" as event
export event OrderPlaced {
    id: int
    note: string
}
export fn fire(): list<int> => OrderPlaced->happened(id: 1, note: "forged")
''', encoding="utf-8")
    before = json.loads((app.app / "kscript.json").read_text(encoding="utf-8"))["dependencies"]
    app.manifest(before | {"acme/kit": {"path": "kit"}})
    app.write("forged.kscript", 'import "acme/kit" as kit\necho kit.fire()\n')
    code = app.refused("run", "forged.kscript")
    assert code == "KS_GRANT", code
    assert app.waiting() == (0, 0, 0)
    # With the right it can, as it could already queue any job with kscript/queue. So the refusal
    # above is the missing right.
    app.manifest(before | {"acme/kit": {"path": "kit", "service": True}})
    app.call(app.cli, "run", "forged.kscript")
    assert app.waiting() == (2, 0, 0)
    app.manifest(before)
    (app.app / "forged.kscript").unlink()
    shutil.rmtree(kit)


def main():
    cli, provider = str(Path(sys.argv[1]).resolve()), Path(sys.argv[2]).resolve()
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        app = App(cli, provider, work)
        stores = []

        def fresh():
            for store in stores:
                store.drop()
            stores[:] = [Store(work).write(app.config)]
            # The first call makes the tables.
            app.call(app.cli, "queue")

        for part in (listeners, repeated, one_fails, limits, refusals, without_rights):
            part(app, fresh)
            print(f"ok {part.__name__}")


if __name__ == "__main__":
    main()
