"""kscript/clock and kscript/random in a plain script and in the files of an
application, on the VM and as a standalone program, with no right, lock or flag:
python3 -B tests/clock.py /path/to/kscript."""

import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from local_packages import application

TESTS = Path(__file__).resolve().parent
NAMES = ["cache", "calendar", "clock", "random"]
# Windows can give this interpreter a time one step of 16 ms behind the program's.
STEP = 50
# Each needs one import.
PLAIN = '''import "kscript/clock" as clock

echo clock.millis()
echo clock.today()
'''
IDS = '''import "kscript/random" as random

echo random.between(1, 6)
echo random.uuid()
echo random.uuid7()
echo random.token(16)
echo random.hexToken(16)
echo random.pick([4, 5])
echo random.shuffle([1, 2, 3])->sum()
'''
MAIN = '''import "./stamp.kscript" as stamp

echo stamp.line()
'''
STAMP = '''import "kscript/calendar" as calendar
import "kscript/clock" as clock
import "kscript/random" as random

export fn line(): string => "{calendar.formatDateTime(clock.now())} {random.uuid7()} {random.fraction()}"
'''
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-%s[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        cases = (TESTS / "clock.test.kscript").read_text(encoding="utf-8")
        app = application(root / "app", NAMES, {"plain.kscript": PLAIN, "ids.kscript": IDS, "main.kscript": MAIN,
                                                "stamp.kscript": STAMP, "clock.test.kscript": cases})
        env = dict(os.environ, KSCRIPT_HOME=str(root / "home"))

        def cli(*args):
            proc = subprocess.run([kscript, *args], cwd=app, env=env, capture_output=True,
                                  encoding="utf-8", timeout=120)
            assert proc.returncode == 0, (args, proc.stdout, proc.stderr)
            return json.loads(proc.stdout)["result"]

        def both(entry, check):
            began = int(time.time() * 1000)
            check(cli("run", entry)["output"].splitlines(), began)
            exe = root / (Path(entry).stem + (".exe" if os.name == "nt" else ""))
            cli("build", entry, "--out", str(exe))
            began = int(time.time() * 1000)
            proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, encoding="utf-8", timeout=30)
            assert proc.returncode == 0, proc
            check(proc.stdout.splitlines(), began)

        def timed(lines, began):
            assert began <= int(lines[0]) <= time.time() * 1000 + STEP, (began, lines)
            assert str(time.gmtime(int(lines[0]) // 1000).tm_year) in lines[1], lines

        def drawn(lines, _):
            assert 1 <= int(lines[0]) <= 6, lines
            assert re.fullmatch(UUID % "4", lines[1]) and re.fullmatch(UUID % "7", lines[2]), lines
            # Written again it is the same text, so its last sign holds no bits of its own.
            token = base64.urlsafe_b64decode(lines[3] + "==")
            assert len(token) == 16 and base64.urlsafe_b64encode(token) == lines[3].encode() + b"==", lines
            assert len(bytes.fromhex(lines[4])) == 16 and lines[5] in ("4", "5") and lines[6] == "6", lines

        def stamped(lines, began):
            stamp, key, fraction = lines[0].split()
            assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp), lines
            made = int(key.replace("-", "")[:12], 16)
            assert re.fullmatch(UUID % "7", key) and began <= made <= time.time() * 1000 + STEP, (began, lines)
            assert 0 <= float(fraction) < 1, lines

        both("plain.kscript", timed)
        both("ids.kscript", drawn)
        both("main.kscript", stamped)
        assert not (app / "kscript.lock").exists() or "host" not in (app / "kscript.lock").read_text()
        report = cli("test", "clock.test.kscript", "--json")
        assert report["passed"] >= 5 and report["failed"] == 0, report
    print("kscript/clock and kscript/random work with no right")


if __name__ == "__main__":
    main()
