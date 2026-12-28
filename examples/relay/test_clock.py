"""Check the accelerated fixture without starting a host or sleeping."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch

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

    def test_virtual_clock_requires_live_peers_and_a_matching_scan(self):
        server, side = Mock(), Mock()
        silent = ([], [], [])
        ack = ([server.stderr], [], [])
        read = patch.object(check.os, "read", return_value=b"SOCKET_CLOCK 300001\n")
        reply = read.start()
        self.addCleanup(read.stop)
        with patch.object(check.select, "select", side_effect=[silent, ack]):
            check.advance(server, 300001, side)
        server.stdin.write.assert_called_once_with((300001).to_bytes(4, "big"))
        reply.return_value = b"SOCKET_"
        with patch.object(check.select, "select", side_effect=[silent, ack, silent]), self.assertRaises(AssertionError):
            check.advance(server, 300001, side)
        for replies in (([side.stream], [], []), silent, ack):
            with self.subTest(replies=replies), self.assertRaises(AssertionError):
                reply.return_value = b"SOCKET_CLOCK 300000\n"
                with patch.object(check.select, "select", side_effect=[silent, replies]):
                    check.advance(server, 300001, side)
        with patch.object(check.select, "select", return_value=([side.stream], [], [])), self.assertRaises(AssertionError):
            check.advance(server, 300001, side)

    @patch.object(check.select, "select", return_value=([], [], []))
    @patch.object(check, "advance")
    def test_traffic_resets_only_the_active_pair(self, advance, select):
        clock, run = Mock(), Mock()
        idle, active = (Mock(), Mock()), (Mock(), Mock())
        for pair in (idle, active):
            pair[0].closed.return_value = 1008
            pair[1].closed.return_value = 1000
        check.virtual_idle(clock, run, idle, active)
        run.forwards.assert_called_once_with(*active)
        self.assertEqual(advance.call_args_list, [
            call(clock, step, *idle, *active) for step in (299_999, 300_000, 300_001)
        ] + [call(clock, step, *active) for step in (599_999, 600_000)])
        for peer in (*idle, *active):
            peer.closed.assert_called_once_with(timeout=8)

        active[0].closed.return_value = 1000
        with self.assertRaises(AssertionError):
            check.virtual_idle(clock, run, idle, active)
        select.side_effect = [([], [], []), ([active[1].stream], [], [])]
        with self.assertRaisesRegex(AssertionError, "idle closed early"):
            check.virtual_idle(clock, run, idle, active)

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
