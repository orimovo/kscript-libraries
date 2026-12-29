"""Run the locked calendar example and unit cases on the VM and as standalone programs."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


EXAMPLE = Path(__file__).resolve().parent
PACKAGE = EXAMPLE.parents[1] / "libraries" / "kscript-calendar"
IMPORT = 'import "kscript/calendar" as calendar\n'

sys.path.insert(0, str(EXAMPLE.parents[1] / "tests"))
from locks import committed  # noqa: E402


def check(kscript, root):
    app = shutil.copytree(EXAMPLE, root / "app")
    package = shutil.copytree(PACKAGE, app / PACKAGE.name)
    entry = app / "main.kscript"
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(root / "config"))

    def cli(command, *args, error=None):
        proc = subprocess.run([kscript, command, entry.name, *args, "--locked"],
                              cwd=app, env=env, capture_output=True, timeout=120)
        assert (proc.returncode == 0) == (error is None), (command, proc)
        data = json.loads(proc.stdout)
        if error:
            assert data["diagnostics"][0]["code"] == error, (entry.read_text(), data)
        else:
            return data["result"]

    def parity(name, expected):
        cli("check")
        actual = cli("run")["output"]
        assert actual == expected, (actual, expected)
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", exe)
        proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)
        assert proc.returncode == 0 and proc.stdout.decode() == expected + "\n", proc

    committed(kscript, app, "lock", entry.name, env=env)
    graph = cli("tree", "--why", "kscript/calendar")
    assert graph["origin"] == "local" and graph["effectiveGrants"] == [], graph
    output = "2024-02-29T18:45:00Z\n2024-03-02\nSaturday, 2 March 2024"
    parity("example", output)
    # Run assertions under the test entry's own lock after verifying the shipped example.
    entry = entry.rename(app / "example.test.kscript")
    subprocess.run([kscript, "lock", entry.name], cwd=app, env=env, check=True,
                   capture_output=True, timeout=120)
    with entry.open("a", encoding="utf-8", newline="\n") as source:
        source.write("""
let sample = itinerary("2024-03-01T00:15:00+05:30", transitDays: 2)
assert(calendar.formatDateTime(sample?.departure) == "2024-02-29T18:45:00Z")
assert(calendar.dayOfWeek(sample?.arrival) == 6)
assert(itinerary("2023-02-29T12:00:00Z", 1) == null)
assert(itinerary("2024-03-01T12:00:00Z", -1) == null)
assert(itinerary("0001-01-01T00:00:00+00:01", 1) == null)
assert(itinerary("9999-12-31T12:00:00Z", 1) == null)
let overnight = itinerary("2024-02-29T23:30:00-02:00", transitDays: 0)
assert(calendar.formatDate(overnight?.arrival) == "2024-03-01")
echo "passed"
""")
    parity("itinerary", "passed")

    # Reuse the package cases through the public import, keeping the test lock.
    tests = (package / "src" / "calendar.test.kscript").read_text(encoding="utf-8")
    names = re.findall(r"^fn (test\w+)\(\)", tests, re.MULTILINE)
    assert names
    body = tests.removeprefix('import "./index.kscript" as calendar\n')
    entry.write_text(IMPORT + body + "".join(f"\n{name}()" for name in names) + '\necho "passed"\n',
                     encoding="utf-8", newline="\n")
    parity("cases", "passed")

    for call, code in (
        ("calendar.parseDate(2024)", "KS_TYPE"),
        ("calendar.formatDate({year: 2000, month: 13})", "KS_FIELD"),
        ('calendar.firstDay(null, "decade")', "KS_ENUM"),
        ("calendar.add(null, 90)", "KS_TYPE"),
        ("calendar.fromDayIndex(0)", "KS_PRIVATE"),
        ('hostRead("secret")', "KS_CALL"),
    ):
        entry.write_text(IMPORT + "echo " + call + "\n", encoding="utf-8", newline="\n")
        cli("check", error=code)
    entry.write_text(IMPORT + 'echo calendar.parseDate("1970-01-01")\n', encoding="utf-8", newline="\n")
    with (package / "src" / "index.kscript").open("a", encoding="utf-8") as source:
        source.write("\n// changed after lock\n")
    cli("run", error="KS_LOCK_DRIFT")
    print(f"Locked calendar example and {len(names)} cases passed on VM and standalone without grants.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
