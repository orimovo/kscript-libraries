"""Test the cleanup allowlist and re-run races without making any delete calls."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import artifact_cleanup as cleanup

RUN = dict(id=8, path=".github/workflows/ci.yml", status="completed", conclusion="success",
           head_branch="topic", event="workflow_dispatch", run_attempt=1, head_sha="rev",
           repository={"id": 2}, head_repository={"id": 2})


def item(name, **changes):
    origin = dict(repository_id=2, head_repository_id=2, id=8, head_sha="rev")
    origin.update(changes)
    return dict(id=14, name=name, workflow_run=origin, expired=False, size_in_bytes=50)


class Cleanup(unittest.TestCase):
    def collect(self, run, *responses):
        with patch.object(cleanup, "pages", side_effect=responses):
            return list(cleanup.candidates(run, 2, "owner"))

    def test_only_completed_transfers_from_this_run(self):
        for workflow, name in (("ci.yml", "scurry-linux-host-1"), ("libraries.yml", "host-linux-x64-" + "a"*40),
                               ("branch.yml", "service-tests-2")):
            run = dict(RUN, path=".github/workflows/" + workflow)
            artifacts = [item(name), item(name, id=7), item(name, head_repository_id=9), item(name, head_sha="other"),
                         item("native-linux-x64"), item("release-catalog"), item("scurry-linux-host-1-timings"),
                         item("logs"), dict(item(name), expired=True)]
            snapshot = [dict(artifacts=artifacts)]
            self.assertEqual(self.collect(run, snapshot, [run]), [(14, 50)])
            for current in (dict(run, run_attempt=2), dict(run, status="queued")):
                self.assertEqual(self.collect(run, snapshot, [current]), [])

    def test_preserve_failed_jobs_and_release_runs(self):
        for change in (dict(head_repository={"id": 3}), dict(status="in_progress"), dict(conclusion="failure"),
                       dict(path=".github/workflows/release.yml")):
            self.assertEqual(self.collect(dict(RUN, **change)), [])

    def test_keep_live_head_until_superseded_or_closed(self):
        run = dict(RUN, path=".github/workflows/prebuild.yml", event="pull_request")
        history = [dict(workflow_runs=[run])]
        snapshot = [dict(artifacts=[item("scurry-preflight-" + "f"*64 + "-1"), item("release-catalog")])]
        self.assertEqual(self.collect(run, history, [[dict(head=dict(sha="rev"))]]), [])
        for live in ([], [dict(head=dict(sha="new"))]):
            self.assertEqual(self.collect(run, history, [live], snapshot, [run]), [(14, 50)])


if __name__ == "__main__":
    unittest.main()
