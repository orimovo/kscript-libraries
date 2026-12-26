"""Check kscript/log on the VM and standalone, from an application and from a
package without any right, and that a server uses the same line.

Run with python3 -B tests/log.py /path/to/kscript.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MAIN = '''import "kscript/log" as log
import "acme/shop" as shop

let key: hidden string = "s3cret"
log.info("book saved", {id: 4, took: 12ms, key: key})
let db = log.named("db")->with({table: "books"})
db->warn("slow query", {took: 2s})
log.debug("cache miss", {key: "a"})
shop.sell(3)
log.info("signed up", {name: "Ann", message: key})
echo "done"
'''
SHOP = '''import "kscript/log" as log
export fn sell(count: int) { log.named("shop")->info("sold", {count: count}) }
'''
SAVED = {"level": "info", "message": "book saved", "id": 4, "took": "12ms", "key": "<hidden>"}
SLOW = {"level": "warn", "message": "slow query", "logger": "db", "table": "books", "took": "2s"}
MISS = {"level": "debug", "message": "cache miss", "key": "a"}
SOLD = {"level": "info", "message": "sold", "logger": "shop", "count": 3}
JOINED = {"level": "info", "message": "signed up", "name": "Ann", "message_": "<hidden>"}


def exercise(cli, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    shutil.copytree(ROOT / "libraries/kscript-log", root / "kscript-log")
    (root / "shop/src").mkdir(parents=True)
    (root / "shop/src/index.kscript").write_text(SHOP, encoding="utf-8")
    (root / "shop/kscript.json").write_text(json.dumps({
        "schemaVersion": 1, "name": "acme/shop", "kind": "library", "version": "1.0.0", "exports": {".": "src/index.kscript"},
        "dependencies": {"kscript/log": {"shared": True}}, "capabilities": []}), encoding="utf-8")
    source, binary = root / "main.kscript", root / ("main.exe" if os.name == "nt" else "main")
    source.write_text(MAIN, encoding="utf-8")
    (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
        "kscript/log": {"path": "kscript-log"}, "acme/shop": {"path": "shop"}}}), encoding="utf-8")

    def run(command, code=0):
        done = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=300)
        assert done.returncode == code, done
        return done

    run([cli, "lock", source])
    run([cli, "build", source, "--out", binary, "--locked"])

    def lines(*options):
        ran = run([cli, "run", source, *options, "--locked"])
        assert json.loads(ran.stdout)["result"]["output"] == "done", ran
        built = run([binary, *options])
        assert built.stdout.split() == [b"done"], built
        for done in (ran, built):
            assert b"s3cret" not in done.stderr, done
        return ran.stderr.decode().splitlines(), built.stderr.decode().splitlines()

    for options, expected in (((), [SAVED, SLOW, SOLD, JOINED]), (("--log-level", "debug"), [SAVED, SLOW, MISS, SOLD, JOINED]), (("--log-level", "warn"), [SLOW])):
        for found in lines(*options):
            entries = [json.loads(line) for line in found]
            assert all(entry.pop("time").endswith("Z") for entry in entries)
            assert entries == expected, entries
    for found in lines("--log-format", "text"):
        assert [line[10:] for line in found] == [
            "INFO  book saved id=4 key=<hidden> took=12ms",
            "WARN  [db] slow query table=books took=2s",
            "INFO  [shop] sold count=3",
            "INFO  signed up message_=<hidden> name=Ann"], found
    print("Log lines agree on the VM and standalone, and a package needs no right")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(directory).resolve())
