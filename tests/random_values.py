"""Check kscript/random on the VM and standalone, and that a package needs a right to use it.

Run with python3 -B tests/random_values.py /path/to/kscript.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MAIN = '''import "kscript/random" as random
import "acme/dice" as dice

fn must(right: bool) { if not right => throw Wrong "Not as expected" }
for turn in 0..100 {
    let n = random.int(-2, 2)
    must(n >= -2 and n <= 2 and random.fraction() < 1)
}
must(random.token(16).length == 22 and random.token().length == 43 and random.token() != random.token())
let cards = random.shuffle(["a", "b", "c"])
must(cards->sortBy(fn(card: string) => card) == ["a", "b", "c"] and random.pick(cards) in cards)
CALL
echo "done"
'''
DICE = '''import "kscript/random" as random
export fn throwOne(): int => random.int(1, 6)
export fn throwAll(count: int): list<int> => (1..=count)->map(fn(n: int) => random.int(1, 6))
'''


def exercise(cli, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    shutil.copytree(ROOT / "libraries/kscript-random", root / "kscript-random")
    (root / "dice/src").mkdir(parents=True)
    (root / "dice/src/index.kscript").write_text(DICE, encoding="utf-8")
    (root / "dice/kscript.json").write_text(json.dumps({
        "schemaVersion": 1, "name": "acme/dice", "kind": "library", "version": "1.0.0", "exports": {".": "src/index.kscript"},
        "dependencies": {"kscript/random": {"shared": True}}, "capabilities": []}), encoding="utf-8")
    source, binary = root / "main.kscript", root / ("main.exe" if os.name == "nt" else "main")

    def run(command, *, code=None):
        done = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=300)
        assert bool(done.returncode) == bool(code), done
        if code:
            assert code.encode() in done.stdout + done.stderr, done
        return done.stdout.decode("utf-8")

    def project(call, rights, *, code=None, at="lock"):
        source.write_text(MAIN.replace("CALL", call), encoding="utf-8")
        (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
            "kscript/random": {"path": "kscript-random"}, "acme/dice": {"path": "dice", **({"host": rights} if rights else {})}}}), encoding="utf-8")
        run([cli, "lock", source], code=code if at == "lock" else None)
        if code and at == "lock":
            return
        assert code or json.loads(run([cli, "run", source, "--locked"]))["result"]["output"] == "done"
        if code:
            run([cli, "run", source, "--locked"], code=code)
        binary.unlink(missing_ok=True)
        run([cli, "build", source, "--out", binary, "--locked"])
        assert code or run([binary]) == "done\n"
        if code:
            run([binary], code=code)

    use = "must(dice.throwOne() <= 6 and dice.throwAll(3).length == 3)"
    project(use, ["random"])
    project(use, [], code="KS_GRANT")
    project(use, ["clock"], code="KS_GRANT")
    project('random.fix("x")', ["random"], code="KS_TEST_ONLY")
    for call in ("random.int(6, 1)", "random.pick([])", "random.token(1025)"):
        project(f"let drawn = {call}", ["random"], code="KS_THROW", at="run")
        project(f"let drawn = {call} catch random.RandomError => null\nmust(drawn == null)", ["random"])
    print("Random values agree on the VM and standalone, and a package needs the right")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(directory).resolve())
