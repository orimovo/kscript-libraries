"""Check the accelerated fixture without starting a host or sleeping."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import check


class RelayClock(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Path(folder.name) / "main.kscript"
        self.source = (check.EXAMPLE / "main.kscript").read_text(encoding="utf-8")
        self.app.write_text(self.source, encoding="utf-8")

    def test_only_the_two_deadlines_change(self):
        self.assertEqual(check.deadlines(self.app, True), (30, 300))
        self.assertEqual(self.source, self.app.read_text(encoding="utf-8"))
        self.assertEqual(check.deadlines(self.app, False), (5, 30))
        expected = self.source.replace("unpaired = 30000", "unpaired = 5000")
        expected = expected.replace("idleLimit = 300000", "idleLimit = 30000")
        self.assertEqual(expected, self.app.read_text(encoding="utf-8"))

    def test_changed_contract_is_not_silently_replaced(self):
        for token in ("unpaired = 30000", "idleLimit = 300000", "idle: idleLimit", "socket.timer"):
            with self.subTest(token=token), self.assertRaises(AssertionError):
                self.app.write_text(self.source.replace(token, "changed", 1), encoding="utf-8")
                check.deadlines(self.app, False)

    def test_first_close_time_and_both_codes_are_checked(self):
        side, other = Mock(), Mock()
        for elapsed, first, second, valid in (
            (29, 1008, 1000, False), (30, 1008, 1000, True), (30, 1000, 1008, True),
            (30, 1000, 1000, False), (30, 1008, 4408, False), (51, 1008, 1000, False),
        ):
            side.closed.return_value, other.closed.return_value = first, second
            with self.subTest(elapsed=elapsed, first=first, second=second), \
                    patch.object(check.time, "monotonic", side_effect=[0, elapsed]), \
                    patch.object(check.select, "select", return_value=([other.stream], [], [])):
                if valid:
                    check.idle_close(0, 30, side, other)
                else:
                    with self.assertRaises(AssertionError):
                        check.idle_close(0, 30, side, other)


if __name__ == "__main__":
    unittest.main()
