"""Run with python3 -B tests/process_run.py /path/to/kscript.

The granted program is this Python. What it is asked to do stands in each case.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-process"
PYTHON = str(Path(sys.executable).resolve())
WINDOWS = os.name == "nt"
# Python does not start without this one there.
KEEP = ', keep: ["SYSTEMROOT"]' if WINDOWS else ""
SECRET = "do-not-print-this"
LOOK = (
    "import os, sys; print(os.path.basename(os.getcwd()), os.environ.get('CI'), "
    "len(os.environ.get('TOKEN', '')), 'HOME' in os.environ, sys.stdin.read().split())"
)
TALK = "import sys, time; print('one', flush=True); print('odd', file=sys.stderr, flush=True); time.sleep(float(sys.argv[1])); print('two')"


# Says something, sleeps, and leaves a file that shows it was not ended.
NAP = (
    "import sys, time; print('one', flush=True); print('odd', file=sys.stderr, flush=True); "
    "time.sleep(float(sys.argv[1])); open(sys.argv[2], 'w').close(); sys.exit(3)"
)
# Stays until the test makes the file `released`, then leaves a file that shows it was
# not ended. No start is too slow for that: the file is made after every run is over.
# The limit ends one that escaped from a run of this test that failed.
HOLD = """import os, sys, time
end = time.monotonic() + 600
while not os.path.exists('released') and time.monotonic() < end:
    time.sleep(0.05)
open(sys.argv[1], 'w').close()
"""
# Starts HOLD as its own program, says so with a file, and stays.
PARENT = (
    "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]]); "
    "open(sys.argv[3], 'w').close(); time.sleep(60)"
)


def begin(seconds, marker, more=""):
    """A start of NAP, which leaves `marker` after so many seconds."""
    return f"""process.start({json.dumps(['-c', NAP, seconds, marker])}{more}, folder: "site"{KEEP})"""


def held(marker):
    """A start of HOLD, which must be ended before it can leave `marker`."""
    return f"""process.start({json.dumps(['-c', HOLD, marker])}, folder: "site"{KEEP})"""


def call(code, *args, more=""):
    """A call of the granted Python with this code."""
    return f"process.run({json.dumps(['-c', code, *args])}{more}{KEEP if 'keep:' not in more else ''})"


SCRIPT = f"""import "kscript/process" as process

fn main(what: string) {{
    if what == "plain" => echo {call(LOOK)}.output
    if what == "all" => echo {call(LOOK, more=', program: "py", folder: "site", env: {CI: "yes"}, keep: [' + ('"SYSTEMROOT", ' if WINDOWS else '') + '"TOKEN", "NOT_SET"], input: "b a", timeout: 1m')}.output
    if what == "quiet" => show("0")
    if what == "slow" => show("60")
    if what == "unnamed" => echo {call("print(1)", more=', program: "sh"')}.code
    if what == "outside" => echo {call(LOOK, more=', folder: ".."')}.code
    if what == "missing" => echo {call(LOOK, more=', folder: "none"')}.code
    if what == "loader" => echo {call(LOOK, more=', env: {LD_PRELOAD: "x"}')}.code
    if what == "ungranted" => echo {call(LOOK, more=', keep: ["USER"]')}.code
    if what == "input" => echo {call("import sys; print(len(sys.stdin.read()))", more=', input: "x"->repeat(1048000)')}.output
    if what == "failed" => echo {call("import sys; sys.exit(3)")}.code
    if what == "waits" {{
        let done = {begin("0", "waited")}->wait(1m)
        echo "{{done.code}} {{done.output->trim()}} {{done.errors->trim()}}"
    }}
    if what == "stops" => echo {held("stopped")}->stop().code
    if what == "kills" => echo {held("killed")}->kill().code
    if what == "tree" => tree()
    if what == "left" => echo {held("left")}.id > 0
    if what == "early" => echo {held("early")}->wait(100ms).code
    if what == "on" => on()
    if what == "twice" {{
        let one = {begin("0", "twice")}
        echo one->wait(1m).code
        echo one->wait(1m).code
    }}
    if what == "eight" => many(8)
    if what == "nine" => many(9)
    if what == "other" => echo {begin("0", "other", more=', program: "sh"')}.id
}}

// A wait that is too short is caught, and the program runs on.
fn on() {{
    let one = {begin("2", "on")}
    try {{ echo one->wait(100ms).code }} catch Timeout {{ echo "running" }}
    echo one->wait(1m).code
}}

// Waits until the program says that it has started its own, then stops it.
fn tree() {{
    let one = process.start({json.dumps(['-c', PARENT, HOLD, 'grandchild', 'parented'])}, folder: "site"{KEEP})
    process.run(["-c", "import os, time\\nwhile not os.path.exists('parented'): time.sleep(0.05)"], program: "py", folder: "site"{KEEP}, timeout: 1m)
    echo one->stop().code
}}

fn many(count: int) {{
    for i in 0..count {{
        let one = {held("many")}
    }}
    echo "started"
}}

fn show(seconds: string) {{
    echo "before"
    let done = process.run({json.dumps(['-c', TALK])[:-1]}, seconds], show{KEEP}, timeout: 2s)
    echo "{{done.code}} [{{done.output}}{{done.errors}}]"
}}
"""


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    env = {**os.environ, "TOKEN": SECRET, "HOME": "/not/given"}
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder).resolve()
        shutil.copytree(PACKAGE, app / PACKAGE.name)
        (app / "data/site").mkdir(parents=True)
        manifest = {"schemaVersion": 1, "dependencies": {"kscript/process": {"path": PACKAGE.name}}}
        (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        (app / "main.kscript").write_text(SCRIPT, encoding="utf-8")

        def started(*args):
            return subprocess.run(args, cwd=app, env=env, capture_output=True, text=True, timeout=120)

        locked = started(kscript, "lock", "main.kscript")
        assert locked.returncode == 0, locked
        program = str(app / ("app" + (".exe" if WINDOWS else "")))
        built = started(kscript, "build", "main.kscript", "--out", program)
        assert built.returncode == 0, built
        grants = ["--read", "data", "--read-env", "TOKEN", "--read-env", "NOT_SET"]
        if WINDOWS:
            grants += ["--read-env", "SYSTEMROOT"]
        one = [*grants, "--exec", f"py={PYTHON}"]
        two = [*one, "--exec", f"other={PYTHON}"]
        beside = Path(PYTHON).parent.name
        for start in ([kscript, "main.kscript"], [program]):
            for what, flags, expected in [
                ("plain", one, f"{beside} None 0 False []"),
                ("all", two, f"site yes {len(SECRET)} False ['b', 'a']"),
                ("all", one, f"site yes {len(SECRET)} False ['b', 'a']"),
                ("failed", one, "3"),
                ("input", one, "1048000"),
                ("plain", two, "KS_PROGRAM"),
                ("unnamed", two, "KS_PROGRAM"),
                ("unnamed", grants, "KS_GRANT"),
                ("outside", one, "KS_GRANT"),
                ("missing", one, "KS_FILE_MISSING"),
                ("loader", one, "KS_ARGUMENT"),
                ("ungranted", one, "KS_GRANT"),
                ("plain", [*one, "--exec", f"py={PYTHON}"], "KS_GRANT"),
                ("plain", [*grants, "--exec", f"PY={PYTHON}"], "KS_GRANT"),
            ]:
                done = started(*start, *flags, "--", what)
                case = (start, what, flags, done)
                if expected.startswith("KS_"):
                    assert done.returncode == 3 and expected in done.stdout + done.stderr, case
                else:
                    assert done.returncode == 0 and done.stdout.strip() == expected, case
                assert SECRET not in done.stdout + done.stderr, what

            # What it writes comes between the lines of the script, as it is written.
            done = started(*start, *one, "--", "quiet")
            assert done.returncode == 0, done
            assert done.stdout.splitlines() == ["before", "one", "two", "0 []"], done
            assert done.stderr.splitlines() == ["odd"], done
            begun = time.monotonic()
            done = started(*start, *one, "--", "slow")
            assert time.monotonic() - begun < 30, "the program was not stopped"
            assert done.returncode == 3 and "KS_PROCESS_TIMEOUT" in done.stderr, done
            assert done.stdout.splitlines() == ["before", "one"], done

        # A program beside the script.
        for what, flags, expected in [
            ("waits", one, "3 one odd"),
            ("stops", one, "130"),
            ("kills", one, "130"),
            ("tree", one, "130"),
            ("left", one, "true"),
            ("eight", one, "started"),
            ("early", one, "KS_PROCESS_TIMEOUT"),
            ("on", one, "running\n3"),
            ("twice", one, "KS_ARGUMENT"),
            ("nine", one, "KS_VALUE_LIMIT"),
            ("waits", grants, "KS_GRANT"),
            ("other", two, "KS_PROGRAM"),
        ]:
            done = started(kscript, "main.kscript", *flags, "--", what)
            if expected.startswith("KS_"):
                assert done.returncode == 3 and expected in done.stdout + done.stderr, (what, done)
            else:
                assert done.returncode == 0 and done.stdout.strip() == expected, (what, done)
        # Each was ended, by a call or with its run: one that still ran would leave its file now.
        done = started(kscript, "main.kscript", *one, "--", "waits")
        assert done.returncode == 0, done
        here = app / "data/site"
        (here / "released").touch()
        # HOLD itself does leave its file once released.
        subprocess.run([PYTHON, "-c", HOLD, "control"], cwd=here, check=True, timeout=60)
        assert (here / "control").exists()
        time.sleep(6)
        assert (here / "waited").exists(), "a program that was waited for did not end"
        left = [n for n in ("stopped", "killed", "grandchild", "left", "early", "many") if (here / n).exists()]
        assert not left, f"still ran: {left}"
        # A built program has no `start`.
        done = started(program, *one, "--", "waits")
        assert done.returncode == 3 and "KS_START" in done.stdout + done.stderr, done

        # A result that is one document holds what the program wrote too.
        done = started(kscript, "run", "main.kscript", *one, "--", "quiet")
        assert done.returncode == 0, done
        result = json.loads(done.stdout)["result"]["output"]
        assert result.splitlines() == ["before", "one", "two", "0 []"], done
        assert done.stderr.splitlines() == ["odd"], done
    print("process ok")


if __name__ == "__main__":
    main()
