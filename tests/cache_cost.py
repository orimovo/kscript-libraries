"""Run with python3 -B tests/cache_cost.py /path/to/kscript.

A put on a full store of kscript/cache must not sort or scan the store, so its
cost in steps grows with the logarithm of the entries, not with their number."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
# 500 new keys on a full store. A put that reads every key needs 4 million steps
# at 256 entries, and this one a few ten thousand.
# The budget at 256 was 500,000. Since a built-in costs steps by what it does
# (kscript-lang#1054), the 500 puts take 751,952: a copy of the store is a step
# an entry. Twice that still fails.
CHECK = """import "kscript/cache" as cache
import "kscript/test" as test

fn newKeys(capacity: int, steps: int) {
  var full = cache.memory(capacity)
  for key in 1..=capacity { full->put("filler {key}", "x", 0, 1h) }
  test.within(steps: steps, run: fn() {
    var store = full
    for run in 1..=500 { store->put("new {run}", "x", run, 1h) }
    assert(store->lookup("new 500", 500) == "x")
    assert(store->lookup("filler 1", 500) == null)
  })
}

// The same 500 keys in one call copy the store once: 59,590 steps with
// kscript-lang#1054, where the loop takes 816,387.
fn testAFullStoreInBulk() {
  var full = cache.memory(256)
  for key in 1..=256 { full->put("filler {key}", "x", 0, 1h) }
  test.within(steps: 200000, run: fn() {
    var values: map<string> = {}
    for run in 1..=500 { values["new {run}"] = "x" }
    let store = full->putAll(values, 500, 1h)
    assert(store->lookup("new 500", 500) == "x")
    assert(store->lookup("filler 1", 500) == null)
  })
}

fn testAFullStoreOf32() { newKeys(32, SMALL) }
fn testAFullStoreOf256() { newKeys(256, LARGE) }
"""


def check(kscript, root, small, large):
    app = root / "app"
    for name in ("kscript-cache", "kscript-test"):
        shutil.copytree(LIBRARIES / name, app / name)
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/cache": {"path": "kscript-cache"},
                                                   "kscript/test": {"path": "kscript-test"}}}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    script = CHECK.replace("SMALL", str(small)).replace("LARGE", str(large))
    (app / "cost.test.kscript").write_text(script, encoding="utf-8", newline="\n")
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"))
    done = subprocess.run([kscript, "test", "cost.test.kscript", "--json"], cwd=app, env=env,
                          capture_output=True, timeout=120)
    return json.loads(done.stdout)["result"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=lambda value: str(Path(value).resolve()))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        result = check(args.kscript, Path(folder), 400000, 1000000)
    assert result["passed"] == 3 and result["failed"] == 0, result
    print("cache cost checks passed")


if __name__ == "__main__":
    main()
