"""Compare kscript/timezone with Python's zoneinfo, on the VM and standalone.

Run with python3 -B tests/timezone.py /path/to/kscript.
Offsets are compared for every zone when this machine has the release that the package holds.
Otherwise only the past of zones that no longer change is. Cron lines are compared with a simulation
that looks at every single minute.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
from zoneinfo import TZPATH, ZoneInfo, available_timezones


ROOT = Path(__file__).resolve().parents[1]
FIRST, LAST = 946684800, 2240611200
STEADY = ["Europe/London", "Europe/Paris", "America/New_York", "America/Los_Angeles", "Australia/Sydney",
          "Australia/Lord_Howe", "Asia/Tokyo", "Asia/Kolkata", "Pacific/Auckland", "Asia/Kathmandu"]
OFFSETS = '''import "kscript/calendar" as calendar
import "kscript/timezone" as timezone
fn all(zone: string, moments: string): string => moments->split(" ")->map(fn(at) => timezone.offsetAt(zone, at->toInt()))->join(" ")
fn summers(zone: string, moments: string): string => moments->split(" ")->map(fn(at) => timezone.isSummerTime(zone, calendar.fromUnix(at->toInt()) ?? throw Bad "A moment"))->join(" ")
'''
LINES = '''import "kscript/timezone" as timezone
fn ticks(cron: string, zone: string, from: int, until: int): string {
    var found = []
    var at = from
    while true {
        let next = timezone.nextCron(cron, zone, at, until)
        if next == null or found.length == 12 => return found->join(" ")
        // The way back finds the same time and none in between.
        if timezone.lastCron(cron, zone, next, at) != next or timezone.lastCron(cron, zone, next - 1, at) != null => return "disagree at {next}"
        found = found->push(next)
        at = next
    }
    return ""
}
'''


def release():
    for folder in TZPATH:
        path = Path(folder) / "tzdata.zi"
        if path.is_file():
            with path.open(encoding="utf-8") as text:
                return re.match(r"# version (\w+)", text.readline())[1]
    return None


def offset(zone, at):
    return int(datetime.fromtimestamp(at, zone).utcoffset().total_seconds()) // 60


def field(text, low, high):
    allowed = set()
    for item in text.split(","):
        span, _, step = item.partition("/")
        start, _, stop = span.partition("-")
        start, stop = (low, high) if span == "*" else (int(start), int(stop) if stop else high if step else int(start))
        allowed.update(range(start, stop + 1, int(step or 1)))
    return allowed


def simulate(cron, zone, start, until):
    """Every minute after `start` at which the line runs, by looking at all of them."""
    fields = cron.split(" ")
    minutes, hours, days, months = (field(text, *ends) for text, ends in zip(fields, [(0, 59), (0, 23), (1, 31), (1, 12)]))
    weekdays = {day % 7 for day in field(fields[4], 0, 7)}
    names_hours = not fields[1].startswith("*")

    def matches(local):
        day, weekday = local.day in days, local.isoweekday() % 7 in weekdays
        right = day and weekday if "*" in (fields[2], fields[4]) else day or weekday
        return right and local.month in months and local.hour in hours and local.minute in minutes

    found = []
    for at in range(start - start % 60 + 60, until + 1, 60):
        local = datetime.fromtimestamp(at, zone)
        before = datetime.fromtimestamp(at - 60, zone)
        naive, last = local.replace(tzinfo=None), before.replace(tzinfo=None)
        runs = matches(local) and not (names_hours and local.fold)
        if names_hours and naive - last > timedelta(minutes=1):
            skipped = int((naive - last).total_seconds() // 60)
            runs = runs or any(matches(last + timedelta(minutes=step)) for step in range(1, skipped))
        if runs:
            found.append(at)
    return found


def exercise(cli, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
    names = ("calendar", "timezone")
    for name in names:
        shutil.copytree(ROOT / "libraries" / f"kscript-{name}", root / f"kscript-{name}")
    (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
        f"kscript/{name}": {"path": f"kscript-{name}"} for name in names}}), encoding="utf-8")

    def outputs(name, text):
        source = root / f"{name}.test.kscript"
        source.write_text(text, encoding="utf-8", newline="\n")
        binary = root / (name + (".exe" if os.name == "nt" else ""))
        for args in (["lock", source], ["build", source, "--out", binary, "--locked"]):
            done = subprocess.run([cli, *args], cwd=root, env=env, capture_output=True, timeout=300)
            assert not done.returncode, done
        for command in ([cli, "run", source, "--locked"], [binary]):
            done = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=120)
            assert not done.returncode, done
            yield json.loads(done.stdout)["result"]["output"] if command[0] == cli else done.stdout.decode("utf-8")

    for output in outputs("examples", (ROOT / "tests/timezone.test.kscript").read_text(encoding="utf-8")):
        assert output.strip() == ""

    chance = random.Random(2026)
    held = re.search(r'release: string = "(\w+)"', (ROOT / "libraries/kscript-timezone/src/zones.kscript").read_text(encoding="utf-8"))[1]
    known = available_timezones()
    same = release() == held
    zones = sorted(known - {"Factory", "localtime"}) if same else [name for name in STEADY if name in known]
    end = LAST if same else int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    if zones:
        moments = {name: sorted(chance.randrange(FIRST, end) for _ in range(12)) for name in zones}
        text = OFFSETS + "".join(f'echo all("{name}", "{" ".join(map(str, at))}")\n' for name, at in moments.items())
        expected = [" ".join(str(offset(ZoneInfo(name), at)) for at in moments[name]) for name in zones]
        for output in outputs("offsets", text):
            assert output.split("\n")[:len(zones)] == expected
        # Zones without a rule of their own for what the winter or the summer is.
        steady = [name for name in STEADY if name in known]
        text = OFFSETS + "".join(f'echo summers("{name}", "{" ".join(map(str, moments[name]))}")\n' for name in steady)
        expected = [" ".join("true" if datetime.fromtimestamp(at, ZoneInfo(name)).dst() else "false" for at in moments[name])
                    for name in steady]
        for output in outputs("summers", text):
            assert output.split("\n")[:len(steady)] == expected, (output, expected)

    # Around the changes of four zones, and at any other time.
    cases = []
    changes = {"Europe/London": ["2025-03-30", "2025-10-26"], "America/New_York": ["2025-03-09", "2025-11-02"],
               "Australia/Sydney": ["2025-04-06", "2025-10-05"], "Australia/Lord_Howe": ["2025-04-06", "2025-10-05"]}
    for name, days in changes.items():
        if name not in known:
            continue
        for day in [*days, "2025-07-15"]:
            start = int(datetime.fromisoformat(day + "T00:00:00+00:00").timestamp()) - 86400
            for cron in ["30 1 * * *", "15 2 * * *", "0 2 * * *", "*/20 1-3 * * *", "* 2 * * *", "*/30 * * * *", "10 */2 * * *",
                         "0 1,2,3 * * 0", "45 0-23 * * *", f"{chance.randrange(60)} {chance.randrange(4)} 1-20/2 * 0,3"]:
                cases.append((cron, name, start + chance.randrange(86400), start + 3 * 86400))
    text = LINES + "".join(f'echo ticks("{cron}", "{name}", {start}, {until})\n' for cron, name, start, until in cases)
    expected = [" ".join(map(str, simulate(cron, ZoneInfo(name), start, until)[:12])) for cron, name, start, until in cases]
    for output in outputs("lines", text):
        for case, got, wanted in zip(cases, output.split("\n"), expected, strict=False):
            assert got == wanted, (case, got, wanted)
    print(f"{len(zones)} zones and {len(cases)} cron lines agree on the VM and standalone. The package holds {held}, this machine {release()}")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(directory).resolve())
