"""Which pull requests start the service tests."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from service_touched import libraries, touched


class Touched(unittest.TestCase):
    def test_a_change_to_what_the_service_tests_test_starts_them(self):
        for path in ("services/src/main.rs", "providers/kscript-server/index.kscript",
                     "libraries/kscript-sql/src/index.kscript", "libraries/kscript-worker/kscript.json",
                     "libraries/kscript-run/src/index.kscript", "libraries/kscript.json", "tests/storage.py",
                     "tests/storage-keys.test.kscript", "examples/board/main.kscript", "tools/test_list.sh",
                     ".github/workflows/quick.yml"):
            self.assertTrue(touched(["README.md", path]), path)

    def test_other_changes_do_not(self):
        self.assertFalse(touched(["README.md", "progress/note.md", "libraries/kscript-math/src/index.kscript",
                                  "tests/cut_release.py", "tests/test_service_touched.py", ".mergify.yml"]))
        self.assertFalse(touched([]))

    def test_every_package_that_needs_the_service_is_found(self):
        # Through another package too: job reaches the service by its queue.
        self.assertLessEqual({"kscript-service", "kscript-sql", "kscript-queue", "kscript-job"}, libraries())
        self.assertNotIn("kscript-math", libraries())

    def test_a_pull_request_runs_them_only_when_touched(self):
        workflow = (ROOT / ".github/workflows/quick.yml").read_text(encoding="utf-8")
        self.assertIn("python3 -B tools/service_touched.py", workflow)
        self.assertIn("    needs: touched\n    if: needs.touched.outputs.services == 'true'\n"
                      "    uses: ./.github/workflows/branch-services.yml\n", workflow)


if __name__ == "__main__":
    unittest.main()
