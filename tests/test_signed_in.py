"""The expected 500 may be logged after another worker has answered /seen."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import signed_in


class FailureLog(unittest.TestCase):
    def exercise(self, noisy=False, missing=False):
        lines = []
        pending = None
        denied = 0

        def send(client, path, expected=200, **kwargs):
            nonlocal pending, denied
            if path == "/":
                self.assertEqual(expected, 500)
                pending = None if missing else 2
            elif path == "/seen":
                client.cookies = ["theme=x; Secure"]
                return '{"site":"none"}'
            else:
                self.assertEqual((path, expected), ("/me", 401))
                denied += 1
                if noisy and denied == 120:
                    lines.append("unterminated denial log")

        def logged(*, complete=True):
            nonlocal pending
            if pending:
                pending -= 1
                if not pending:
                    lines.append(json.dumps(dict(logger="http", level="error", method="GET",
                                                 route="/", status=500, error="AuthService")))
            if complete and noisy and denied == 120:
                return lines[:-1]
            return lines.copy()

        with patch.object(signed_in.Client, "send", send), patch.object(signed_in.time, "sleep"):
            signed_in.without_a_site(("127.0.0.1", 4321), logged)
        self.assertEqual((len(lines), denied), (6, 120))

    def test_only_complete_records_are_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "log")
            message = "naïve".encode()
            path.write_bytes(b"ready\n" + message[:3])
            self.assertEqual(signed_in.log_lines(path), ["ready"])
            path.write_bytes(b"ready\n" + message)
            self.assertEqual(signed_in.log_lines(path, complete=False), ["ready", "naïve"])
            path.write_bytes(b"ready\n" + message + b"\r\n")
            self.assertEqual(signed_in.log_lines(path), ["ready", "naïve"])

    def test_missing_failure_times_out(self):
        with patch.object(signed_in.time, "monotonic", side_effect=[0, 6]):
            with self.assertRaisesRegex(AssertionError, "Missing log"):
                self.exercise(missing=True)

    def test_delayed_failure_is_accounted_for(self):
        self.exercise()

    def test_denial_log_is_still_a_failure(self):
        with self.assertRaisesRegex(AssertionError, "Unexpected log during denied requests"):
            self.exercise(noisy=True)


if __name__ == "__main__":
    unittest.main()
