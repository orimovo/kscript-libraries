"""What a publishing run takes of libraries/withdrawn.json and libraries/rights.json.
Both are checked here too, so that a pull request shows a bad entry."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import publish  # noqa: E402
from publish import Stop  # noqa: E402


class Withdrawals(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "libraries").mkdir()

    def write(self, name, content):
        (self.root / "libraries" / name).write_text(content)

    def withdrawn(self, reason):
        self.write("withdrawn.json", json.dumps([dict(name="kscript/demo", version="1.0.0", reason=reason)]))
        return publish.asked_withdrawals(self.root)

    def test_the_files_of_this_tree_are_taken(self):
        publish.asked_withdrawals()
        publish.declared_rights()

    def test_a_reason_is_one_readable_line_of_at_most_500_bytes(self):
        # Two bytes each, so the limit is in bytes and not in letters.
        for good in ("broken", "é" * 250):
            self.withdrawn(good)
        for bad in ("é" * 250 + "a", "", "   ", "two\nlines", "a\ttab", "a\x7f", "a\x85", "a\u2028b", "a\u2029",
                    "a\u200bb", "a\u202eb", "a\ufeff", "\ud800", 7, None):
            with self.subTest(reason=bad), self.assertRaisesRegex(Stop, "has to be one line"):
                self.withdrawn(bad)

    def test_an_entry_has_its_three_fields_and_no_other(self):
        for content in ("{}", '[{"name": "kscript/demo", "version": "1.0.0"}]', '["x"]',
                        '[{"name": "kscript/demo", "version": 1, "reason": "broken"}]'):
            self.write("withdrawn.json", content)
            with self.subTest(content=content), self.assertRaisesRegex(Stop, "libraries/withdrawn.json"):
                publish.asked_withdrawals(self.root)

    def test_only_rights_that_released_versions_know(self):
        self.write("rights.json", json.dumps({"kscript/demo": list(publish.RIGHT_NAMES)}))
        publish.declared_rights(self.root)
        for wanted in (["network"], ["write", "write"], "write", [["write"]]):
            self.write("rights.json", json.dumps({"kscript/demo": wanted}))
            with self.subTest(wanted=wanted), self.assertRaisesRegex(Stop, "libraries/rights.json"):
                publish.declared_rights(self.root)


if __name__ == "__main__":
    unittest.main()
