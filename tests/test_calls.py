"""The test calls of kscript/test and kscript/client, as docs/testing.md of kscript-lang writes them.

Run with python3 -B tests/test_calls.py /path/to/kscript. Nothing connects: no
services program is given, and the fake answers every web call.
"""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from local_packages import application

# More than the 1 MiB that test.run keeps of a stream.
LOUD = """fn main() {
    for _ in 0..2000 {
        echo "x"->repeat(600)
    }
}
"""

REPORT = """fn main(weekly: bool = false) {
    let name = terminal.ask("Name?")
    echo "Report for {name}"
    if weekly {
        echo "Weekly"
    }
    echo "Done"
}
"""

# From docs/testing.md, then the rest of its tables.
PASSES = """import "kscript/client" as client
import "kscript/test" as test

fn rates(): string => client.get("https://api.example.com/rates").body

fn testRates() {
    client.fake([client.reply("https://api.example.com/rates", body: "[1]")])
    assert(rates() == "[1]")
    assert(client.sent()[0].method == "GET")
}

fn testMethodStatusAndHeaders() {
    let url = "https://api.example.com/orders"
    client.fake([
        client.reply(url, body: "made", status: 201, headers: [["X-Id", "7"]], method: "POST"),
        client.reply(url, body: "all"),
    ])
    let made = client.request("POST", url, "new", headers: [["X-Key", "1"]])
    assert(made.status == 201)
    assert(made.body == "made")
    assert(client.get(url).body == "all")
    let sent = client.sent()
    assert(sent.length == 2)
    assert(sent[0].url == url)
    assert(sent[0].body == "new")
    assert(sent[0].headers.length > 0)
    assert(sent[1].method == "GET")
}

fn testStartAndRetry() {
    client.fake([client.reply("https://api.example.com/slow", body: "late")])
    let task = client.start("GET", "https://api.example.com/slow")
    assert(client.result(task)?.body == "late")
    assert(client.retry(fn() => client.get("https://api.example.com/slow"), wait: 1h).body == "late")
}

fn testReport() {
    let ran = test.run("report.kscript", input: "Ann\\n", args: ["--weekly"])
    test.equal(ran.code, 0)
    test.contains(ran.output, "Ann")
    test.contains(ran.output, "Weekly")
    test.contains(ran.errors, "Name?")
}

fn testSources() {
    test.equal(test.check("report.kscript"), [])
}

fn testMistakeHasItsLine() {
    let found = test.check("broken.kscript")
    assert(found[0].code == "KS_NAME")
    assert(found[0].line == 2)
    assert(found[0].message != "")
    assert(found[0].file->endsWith("broken.kscript"))
}

fn banner() { echo "KScript" }

fn total(): int => [1, 2, 3]->sum()

fn testBanner() {
    test.equal(test.output(banner), "KScript\\n")
}

fn testQuick() {
    test.within(fn() => total(), steps: 10000, memory: 1000000)
}
"""

# A package that the application trusts with the network. It still may not fake
# the client, nor read what the application sent.
PACKAGE = """import "kscript/client" as client

{call}
"""

# One call of each per file: the compiler refuses the whole file.
GRANTS = {
    "fake.test.kscript": 'import "acme/other" as other\n\nfn testPackageFakes() {\n    other.faked()\n}\n',
    "sent.test.kscript": 'import "acme/other" as other\n\nfn testPackageReads() {\n    other.read()\n}\n',
}

# Each of these fails, with this code.
FAILS = """import "kscript/client" as client
import "kscript/test" as test

fn testNoReply() {
    client.fake([client.reply("https://api.example.com/rates")])
    client.get("https://api.example.com/other")
}

fn testOtherMethod() {
    client.fake([client.reply("https://api.example.com/rates", method: "POST")])
    client.get("https://api.example.com/rates")
}

fn testDownload() {
    client.fake([client.reply("https://api.example.com/rates")])
    client.download("https://api.example.com/rates", "rates.json")
}

fn count(to: int): int {
    var total = 0
    for i in 0..to {
        total += i
    }
    return total
}

fn testTooManySteps() {
    test.within(fn() => count(1000), steps: 100)
}

fn testTooMuchMemory() {
    test.within(fn() => held(), memory: 1000)
}

fn held() {
    var lines: list<string> = []
    for i in 0..100000 {
        lines->push("line {i}")
    }
}

fn testTooMuchOutput() {
    test.run("loud.kscript")
}

fn testOutsideTheProject() {
    test.run("../outside.kscript")
}
"""

CODES = {
    "testNoReply": "KS_TEST_FAKE",
    "testOtherMethod": "KS_TEST_FAKE",
    "testDownload": "KS_TEST_FAKE",
    "testTooManySteps": "KS_THROW",
    "testTooMuchMemory": "KS_MEMORY",
    "testTooMuchOutput": "KS_VALUE_LIMIT",
    "testOutsideTheProject": "KS_TEST_FILE",
}


def call(app, kscript, *args):
    return subprocess.run([kscript, *args, "--json"], cwd=app, capture_output=True,
                          encoding="utf-8", timeout=120)


def cases(app, kscript, file):
    proc = call(app, kscript, "test", file)
    result = json.loads(proc.stdout)["result"]
    assert result["cases"], proc.stdout
    return result["cases"], proc.stdout


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as temp:
        app = application(Path(temp).resolve() / "app", ["test", "client", "terminal"], {
            "report.kscript": 'import "kscript/terminal" as terminal\n' + REPORT,
            "broken.kscript": "fn main() {\n    echo missing\n}\n",
            "loud.kscript": LOUD,
            **GRANTS,
            "passes.test.kscript": PASSES,
            "fails.test.kscript": FAILS,
        })
        other = app / "other"
        other.mkdir()
        (other / "kscript.json").write_text(json.dumps({
            "schemaVersion": 1, "name": "acme/other", "kind": "library", "version": "1.0.0",
            "exports": {".": "index.kscript"}, "capabilities": [],
            "dependencies": {"kscript/client": {"shared": True}}}), encoding="utf-8")
        (other / "index.kscript").write_text(PACKAGE.format(call=""), encoding="utf-8", newline="\n")
        # client.download saves a file, so the client and what it calls through may write.
        manifest = json.loads((app / "kscript.json").read_text(encoding="utf-8"))
        manifest["dependencies"]["acme/other"] = {"path": "other"}
        for name in ("acme/other", "kscript/client", "kscript/service"):
            manifest["dependencies"][name].update(service=True, write=True)
        (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        for arguments in (("lock", "--tests"), ("lock", "report.kscript"), ("lock", "loud.kscript")):
            locked = call(app, kscript, *arguments)
            assert locked.returncode == 0, locked.stdout
        passed, printed = cases(app, kscript, "passes.test.kscript")
        assert all(case["passed"] for case in passed), printed
        assert len(passed) == PASSES.count("\nfn test"), printed
        failed, printed = cases(app, kscript, "fails.test.kscript")
        codes = {case["name"]: (case.get("diagnostic") or {}).get("code") for case in failed}
        assert not any(case["passed"] for case in failed), printed
        assert codes == CODES, printed
        steps = next(case["diagnostic"] for case in failed if case["name"] == "testTooManySteps")
        assert steps["expected"] == "100" and int(steps["actual"]) > 100, printed
        for file, call_of_package in (
                ("fake.test.kscript", 'export fn faked() { client.fake([client.reply("https://api.example.com/rates")]) }'),
                ("sent.test.kscript", "export fn read(): int => client.sent().length")):
            (other / "index.kscript").write_text(PACKAGE.format(call=call_of_package), encoding="utf-8", newline="\n")
            locked = call(app, kscript, "lock", "--tests")
            assert locked.returncode == 0, locked.stdout
            refused, printed = cases(app, kscript, file)
            assert [case["diagnostic"]["code"] for case in refused] == ["KS_GRANT"], printed
    print("test calls: ok")


if __name__ == "__main__":
    main()
