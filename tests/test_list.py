"""tools/test_list.sh, with made-up lists, in the bash of this system."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "tools/test_list.sh"


@unittest.skipIf(sys.platform == "win32", "The exit statuses in question are those of the old bash of macOS")
class Lists(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "tools").mkdir()
        (self.root / "tests").mkdir()
        shutil.copy2(HELPER, self.root / "tools")
        note = "import sys\nwith open('ran', 'a') as file: print(sys.argv[0], file=file)\n"
        for name in ("worker_deaths", "workers", "other"):
            (self.root / f"tests/{name}.py").write_text(note, encoding="utf-8")
        (self.root / "tests/bad.py").write_text("raise SystemExit(7)\n", encoding="utf-8")

    def run_list(self, lines, part=""):
        """The exit status of a list with these lines, and the tests that ran."""
        (self.root / "list.sh").write_text(f"set -euo pipefail\nsource tools/test_list.sh\n{lines}\nlist_slowest\n", encoding="utf-8")
        (self.root / "ran").unlink(missing_ok=True)
        env = {"PATH": os.environ["PATH"], "KSCRIPT_TEST_PART": part}
        done = subprocess.run(["bash", "list.sh"], cwd=self.root, env=env, capture_output=True, timeout=60)
        ran = self.root / "ran"
        return done.returncode, ran.read_text(encoding="utf-8").split() if ran.exists() else []

    def test_the_parts_together_run_every_test_once(self):
        names = ["tests/worker_deaths.py", "tests/workers.py", "tests/other.py"]
        lines = "\n".join(f"python3 -B {name}" for name in names)
        seen = []
        for part in ("deaths", "queues", "rest"):
            code, ran = self.run_list(lines, part)
            self.assertEqual(code, 0, part)
            seen += ran
        self.assertEqual(seen, names)
        self.assertEqual(self.run_list(lines), (0, names))

    def test_a_failure_ends_the_list_with_its_status(self):
        self.assertEqual(self.run_list("python3 -B tests/bad.py\npython3 -B tests/other.py"), (7, []))

    def test_a_list_that_the_shell_cannot_finish_fails(self):
        # With a trap on EXIT, the old bash of macOS ends such a list with success.
        for line in ('echo "$unset_name"', "echo ${other.name}"):
            with self.subTest(line):
                code, _ = self.run_list(f"python3 -B tests/other.py\n{line}\npython3 -B tests/workers.py")
                self.assertNotEqual(code, 0)

    def test_a_part_that_runs_nothing_or_is_not_known_fails(self):
        self.assertNotEqual(self.run_list("python3 -B tests/other.py", "deaths")[0], 0)
        self.assertNotEqual(self.run_list("python3 -B tests/other.py", "fast"), (0, ["tests/other.py"]))


if __name__ == "__main__":
    unittest.main()
