"""Run the actual package list with stand-ins for python and python3."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
STARTS = ["tests/failure_log.py", "tests/web.py", "tests/reload.py", "tests/io_files.py"]
STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$NOTES/ran"
if [ -n "$MEET" ]; then
    case " $MEET " in
        *" $2 "*)
            touch "$NOTES/${2##*/}"
            left=200
            for other in $MEET; do
                while [ ! -f "$NOTES/${other##*/}" ]; do
                    left=$((left - 1))
                    [ "$left" -gt 0 ] || exit 8
                    sleep 0.02
                done
            done ;;
    esac
fi
case " $FAIL " in *" $2 "*) exit 7 ;; esac
"""


class Schedule(unittest.TestCase):
    def schedule(self, system="Windows", **overrides):
        with tempfile.TemporaryDirectory() as folder:
            for command in ("python", "python3"):
                path = Path(folder, command)
                path.write_text(STUB, encoding="utf-8", newline="\n")
                path.chmod(0o755)
            env = {"PATH": folder + os.pathsep + os.environ["PATH"], "NOTES": folder,
                   "RUNNER_OS": system, **overrides}
            run = subprocess.run(["bash", "tools/test_packages.sh", "host"], cwd=ROOT, env=env,
                                 capture_output=True, text=True, timeout=30)
            return run.returncode, Path(folder, "ran").read_text().splitlines(), run.stderr

    def test_unix_overlaps_four_groups_without_changing_the_list(self):
        for system in ("Linux", "macOS"):
            with self.subTest(system=system):
                code, serial, _ = self.schedule(system, ECOSYSTEM_OUTPUT="record")
                self.assertEqual(code, 0)
                self.assertEqual(serial.count("-B tests/live.py host"), 1)
                code, parallel, log = self.schedule(system, MEET=" ".join(STARTS))
                self.assertEqual(code, 0, log)
                self.assertCountEqual(parallel, serial)
                self.assertEqual(log.count("pass  "), len(serial))
                code, parallel, log = self.schedule(system, FAIL=" ".join(STARTS), KSCRIPT_TEST_CARRY_ON="1")
                self.assertEqual(code, 1)
                self.assertCountEqual(parallel, serial)
                self.assertCountEqual(log.split("Failed tests:\n")[1].split(), STARTS)

    def test_windows_overlaps_four_groups_and_runs_the_same_commands_once(self):
        code, serial, _ = self.schedule("Linux", ECOSYSTEM_OUTPUT="record")
        self.assertEqual(code, 0)
        self.assertEqual(len(serial), len(set(serial)))
        expected = [line.replace(" host", " host.exe") for line in serial]
        self.assertEqual(self.schedule(ECOSYSTEM_OUTPUT="record")[:2], (0, expected))
        code, windows, log = self.schedule(MEET=" ".join(STARTS))
        self.assertEqual(code, 0, log)
        self.assertCountEqual(windows, expected)
        self.assertEqual(log.count("pass  "), len(expected))

    def test_any_group_can_fail_and_carry_on_still_reports_all(self):
        for script in STARTS:
            with self.subTest(script=script):
                self.assertEqual(self.schedule(FAIL=script)[0], 7)
        code, windows, log = self.schedule(FAIL=" ".join(STARTS), KSCRIPT_TEST_CARRY_ON="1")
        self.assertEqual(code, 1)
        self.assertCountEqual(windows, self.schedule(ECOSYSTEM_OUTPUT="record")[1])
        self.assertCountEqual(log.split("Failed tests:\n")[1].split(), STARTS)


if __name__ == "__main__":
    unittest.main()
