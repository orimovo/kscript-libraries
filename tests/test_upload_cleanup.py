"""Check the directory assertion without waiting on the filesystem."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from web import check_uploads


class UploadCleanup(unittest.TestCase):
    def setUp(self):
        self.folder = Mock()
        self.saved = {Path("p100.png"), Path("p2500000.png")}
        self.busy = self.saved | {Path(".kscript-10-123-4.tmp")}

    @patch("web.time.sleep")
    def test_delayed_removal(self, sleep):
        self.folder.iterdir.side_effect = [self.busy, self.saved]
        check_uploads(self.folder, self.saved)
        sleep.assert_called_once()

    @patch("web.time.sleep")
    def test_stale_temp_is_an_error(self, sleep):
        self.folder.iterdir.return_value = self.busy
        with self.assertRaisesRegex(AssertionError, "kscript-10"):
            check_uploads(self.folder, self.saved)
        self.assertLessEqual(sleep.call_count, 40)

    @patch("web.time.sleep")
    def test_fail_immediately_on_missing_or_unexpected_files(self, sleep):
        for observed in (set(), self.busy | {Path("old.png")}, self.saved | {Path(".kscript-user.tmp")}):
            with self.subTest(observed=observed), self.assertRaises(AssertionError):
                self.folder.iterdir.return_value = observed
                check_uploads(self.folder, self.saved)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
