"""Run the actual package list with stand-ins for python and python3."""

import json
import sys
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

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


def windows_packages(*words):
    """What tools/windows_packages.kscript prints."""
    done = subprocess.run([shutil.which("bash"), "tools/kscript_tool.sh", "windows_packages", *map(str, words)],
                          cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        raise ValueError(done.stdout + done.stderr)
    return done.stdout


def plan(names, times):
    words = "\n".join(names), json.dumps(times)
    return [windows_packages("plan", worker, *words).splitlines() for worker in range(4)]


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

    def test_linux_examples_overlap_documents_and_fail_the_run(self):
        code, serial, _ = self.schedule("Linux", ECOSYSTEM_OUTPUT="record")
        self.assertEqual(code, 0)
        self.assertEqual(self.schedule("Linux", KSCRIPT_TEST_PART="rest")[:2], (0, serial))
        code, parallel, log = self.schedule("Linux", MEET="tests/documents.py tests/library_examples.py")
        self.assertEqual(code, 0, log)
        self.assertCountEqual(parallel, serial)
        moved = ["tests/docs.py", "tests/office.py", "tests/debug.py", "tests/ide/grammar.py",
                 "tests/ide/check.py", "tests/test_list.py", "tests/test_library_examples.py",
                 "tests/library_examples.py"]
        for script in moved + ["tests/file_uploads.py"]:
            with self.subTest(script=script):
                self.assertEqual(self.schedule("Linux", FAIL=script)[0], 7)
        code, parallel, log = self.schedule("Linux", FAIL=" ".join(moved), KSCRIPT_TEST_CARRY_ON="1")
        self.assertEqual(code, 1)
        self.assertCountEqual(parallel, serial)
        self.assertCountEqual(log.split("Failed tests:\n")[1].splitlines(),
                              [name + (" --editor" if name == "tests/ide/check.py" else "") for name in moved])

    def test_mac_producer_cannot_replace_stale_state_or_reuse_another_bundle(self):
        from scurry_packages import finish_producer

        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            producer = temp / "scurry"
            producer.mkdir()
            (producer / "name").write_text("scurry-mac-packages-1")
            with self.assertRaises(ValueError):
                finish_producer(temp, "2")
            original = producer / "published"
            (producer / "name").rename(original)
            (producer / "name").symlink_to(original)
            with self.assertRaises(ValueError):
                finish_producer(temp, "1")
            (producer / "name").unlink()
            original.rename(producer / "name")
            saved = temp / "mac-package-producer"
            saved.mkdir()
            with self.assertRaises(FileExistsError):
                finish_producer(temp, "1")
            saved.rmdir()
            finish_producer(temp, "1")
            producer.mkdir()
            self.assertEqual((saved / "scurry/name").read_text(), "scurry-mac-packages-1")
            self.assertEqual(list(producer.iterdir()), [])

    def test_mac_worker_downloads_a_fresh_host_even_on_the_producer(self):
        from scurry_packages import bundle

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            host = root / "toolchain/target/release/kscript"
            host.parent.mkdir(parents=True)
            host.write_text("shared")
            host.chmod(0o755)
            archive = root / "archive"
            bundle(archive, host.parent)
            host.write_text("producer")
            (root / "tools").mkdir()
            (root / "tools/test_packages.sh").write_text(
                'set -eu\ntest -x "$1"\ntest "$(cat "$1")" = shared\n'
                'echo "$1" > executable\n'
                'printf "1\\t%s\\n" "$(cat "$KSCRIPT_SERVICE_SELECTION")" > "$KSCRIPT_SERVICE_TIMINGS"\n')
            (root / "plan").write_text(json.dumps([["local"], ["remote"]]))
            env = dict(os.environ, SCURRY_INDEX="0", SCURRY_ARCHIVE=str(archive),
                       SCURRY_PLAN="plan", SCURRY_RESULT="result")
            command = [sys.executable, "-B", ROOT / "tools/scurry_packages.py", "run"]
            subprocess.run(command, cwd=root, env=env, check=True)
            self.assertEqual(json.loads((root / "result").read_text()), {"local": 1.0})
            self.assertFalse(Path((root / "executable").read_text().strip()).exists())
            self.assertEqual(host.read_text(), "producer")
            # A missing download must fail even when the producer's binary still exists.
            (root / "result").unlink()
            archive.unlink()
            failed = subprocess.run(command, cwd=root, env=env, capture_output=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse((root / "result").exists())

    def test_mac_workers_report_each_selected_command_once(self):
        import yaml

        config = yaml.safe_load((ROOT / ".scurry/packages.yml").read_text())
        self.assertEqual(config["workers"], 3)
        self.assertEqual(config["history-platform"], "macOS-ARM64")
        self.assertEqual(config["slots"], 2)
        self.assertEqual(config["exclusive"], ["tests/failure_log.py"])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            listing = root / "inventory"
            env = dict(os.environ, RUNNER_OS="macOS", KSCRIPT_SERVICE_LIST=str(listing))
            subprocess.run(["bash", "tools/test_packages.sh", "host"], cwd=ROOT, env=env, check=True)
            names = listing.read_text().splitlines()
            # Exercise the shell's selection and receipts independently of Scurry's changing weights.
            others = [name for name in names if name not in config["exclusive"]]
            groups = [config["exclusive"], others[::2], others[1::2]]
            commands = []
            for index, group in enumerate(groups):
                selection, receipts = root / "selected", root / str(index)
                selection.write_text("".join(name + "\n" for name in group))
                code, ran, log = self.schedule("macOS", KSCRIPT_SERVICE_SELECTION=str(selection),
                                               KSCRIPT_SERVICE_TIMINGS=str(receipts))
                self.assertEqual(code, 0, log)
                commands.extend(ran)
                observed = [row.split("\t", 1)[1] for row in receipts.read_text().splitlines()]
                self.assertCountEqual(observed, group)
            self.assertCountEqual(commands, self.schedule("macOS", ECOSYSTEM_OUTPUT="record")[1])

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

    def test_windows_timings_spread_the_slow_serial_file_checks(self):
        times = json.loads((ROOT / ".scurry/windows.json").read_text())
        groups = plan(times, times)
        # The native build already occupies a worker. The other three workers
        # previously put all five of these sequential file checks on one.
        self.assertIn(["tests/failure_log.py"], groups)
        slow = {"tests/process_run.py", "tests/documents.py", "tests/live.py",
                "tests/docs.py", "tests/office.py"}
        self.assertEqual(sum(bool(slow.intersection(group)) for group in groups), 3)

    def test_windows_workers_run_the_complete_list_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            listing = root / "inventory"
            env = dict(os.environ, RUNNER_OS="Windows", KSCRIPT_SERVICE_LIST=str(listing))
            subprocess.run(["bash", "tools/test_packages.sh", "host"], cwd=ROOT, env=env, check=True)
            names = listing.read_text().splitlines()
            times = json.loads((ROOT / ".scurry/windows.json").read_text())
            groups = plan(names, times)
            self.assertEqual(len(groups), 4)
            self.assertEqual(groups, plan(names[::-1], times))
            expected = self.schedule(ECOSYSTEM_OUTPUT="record")[1]
            commands = []
            for index, group in enumerate(groups):
                selection, receipts = root / "selected", root / str(index)
                selection.write_text("".join(name + "\n" for name in group))
                code, ran, log = self.schedule(KSCRIPT_SERVICE_SELECTION=str(selection),
                                               KSCRIPT_SERVICE_TIMINGS=str(receipts))
                self.assertEqual(code, 0, log)
                commands.extend(ran)
                rows = receipts.read_text().splitlines()
                words = "verify", index, "\n".join(names), json.dumps(times)
                windows_packages(*words, "--receipts", "\n".join(rows))
                for invalid in (rows[1:], rows + rows[:1]):
                    with self.assertRaises(ValueError):
                        windows_packages(*words, "--receipts", "\n".join(invalid))
            self.assertCountEqual(commands, expected)
            self.assertCountEqual(sum(plan(names + ["new"], times), []), names + ["new"])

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
