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

        # A result that is one document holds what the program wrote too.
        done = started(kscript, "run", "main.kscript", *one, "--", "quiet")
        assert done.returncode == 0, done
        result = json.loads(done.stdout)["result"]["output"]
        assert result.splitlines() == ["before", "one", "two", "0 []"], done
        assert done.stderr.splitlines() == ["odd"], done
    print("process ok")


if __name__ == "__main__":
    main()
