"""Offline tests of signed registry discovery. No signer, network or credentials required."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import signed_source as source


class SignedSource(unittest.TestCase):
    def setUp(self):
        self.tag, self.pin = "catalog/1300.2", "catalog/509.1"
        self.env = dict(GITHUB_REPOSITORY=source.REPO, GITHUB_REPOSITORY_ID="42", GITHUB_REF="refs/heads/main",
                        GITHUB_EVENT_NAME="push", GITHUB_SHA="b" * 40, GITHUB_RUN_NUMBER="1301",
                        KSCRIPT_REGISTRY_PUBLIC_KEY="c" * 64)
        self.named = dict(tag=self.pin, linuxX64Sha256=hashlib.sha256(b"pinned").hexdigest())
        self.run = dict(id=18700, run_number=1300, run_attempt=2, head_sha="a" * 40, path=source.WORKFLOW,
                        repository=dict(id=42), head_repository=dict(id=42), head_branch="main",
                        event="push", status="completed", conclusion="success")
        self.jobs = [dict(name=name, run_id=18700, run_attempt=2, head_sha="a" * 40, conclusion="success",
                          runner_group_id=0, runner_group_name="GitHub Actions")
                     for name in ("ci-ok", "tag", "publish")]
        self.jobs[-1]["steps"] = [dict(name=name, conclusion="success") for name in (
            "Sign with the approved signer", "Verify the complete signed index",
            "Publish the tested catalogue in main history order")]
        self.release = dict(tag_name=self.tag, draft=False, prerelease=True, published_at="yesterday", assets=[])
        self.ref = dict(type="commit", sha="a" * 40)
        self.catalogue = dict(schemaVersion=1, programs={"desktop": {}, "services": {}})
        self.index = dict(schemaVersion=1, registry=source.REPO, tag=self.tag, channel="prerelease", sha256={})
        self.expected = {}
        for platform in source.PLATFORMS:
            for kind in ("services", "desktop", "registry"):
                name = f"kscript-{kind}-{platform}" + (".exe" if platform.startswith("windows") else "")
                digest = hashlib.sha256(name.encode()).hexdigest()
                self.expected[name] = digest
                self.release["assets"].append(dict(name=name, state="uploaded", id=10+len(self.expected), size=500))
                if kind != "registry":
                    self.catalogue["programs"][kind][platform] = dict(name=name, sha256=digest, size=500, tag=self.tag)
                if kind != "desktop":
                    self.index["sha256"][name] = digest

    def result(self, *, fail=None, calls=None):
        payloads = {source.INDEX: json.dumps(self.index).encode(), source.CATALOGUE: json.dumps(self.catalogue).encode(),
                    "kscript-registry-v1.sig": b"x" * 64, "kscript-ide.vsix": b"vsix"}
        assets = [dict(name=k, id=i, state="uploaded", size=len(v)) for i, (k, v) in enumerate(payloads.items(), 1)]
        signer = dict(name=source.VERIFIER, id=5, state="uploaded", size=6)
        pages = {
            "actions/workflows/libraries.yml/runs?branch=main&event=push&status=success&per_page=1":
                dict(workflow_runs=[self.run]),
            "actions/runs/18700/attempts/2/jobs?per_page=100": dict(total_count=3, jobs=self.jobs),
            f"git/ref/tags/{self.tag}": dict(object=self.ref),
            f"releases/tags/{self.pin}": dict(self.release, tag_name=self.pin, assets=[signer]),
            f"releases/tags/{self.tag}": dict(self.release, assets=self.release["assets"] + assets),
        }

        def request(endpoint, limit=None, *, binary=False):
            if binary:
                self.assertEqual(limit, len(blobs[endpoint]))
                return blobs[endpoint]
            return json.dumps(pages[endpoint]).encode()

        def execute(args, **kwargs):
            if args[0] == "git":
                self.assertEqual(args[1:3], ["merge-base", "--is-ancestor"])
                if fail == "ancestry":
                    raise subprocess.CalledProcessError(1, args)
            else:
                if calls is not None:
                    calls.append(args[1])
                self.assertEqual(args[0].read_bytes(), b"pinned")
                self.assertEqual(args[1], "verify")
                self.assertEqual(args[3], "prerelease" if self.release["prerelease"] else "stable")
                self.assertEqual(args[4:6], [self.tag, self.env["KSCRIPT_REGISTRY_PUBLIC_KEY"]])
                self.assertNotIn(args[2], args[6].parents)
                self.assertEqual(args[7:], ["catalogue"])
                self.assertEqual(kwargs["env"], {})
                self.assertTrue(kwargs["check"])
                if fail == "signature":
                    raise subprocess.CalledProcessError(1, args)

        blobs = {f"releases/assets/{i}": v for i, v in enumerate([*payloads.values(), b"pinned"], 1)}
        output = io.StringIO()
        with patch.dict(os.environ, self.env, clear=True), patch.object(source, "request", side_effect=request), \
                patch.object(source.subprocess, "run", side_effect=execute), redirect_stdout(output), \
                patch.object(source.signer_pin, "load", side_effect=lambda: dict(self.named)), \
                redirect_stderr(io.StringIO()):
            source.main()
        line, = output.getvalue().splitlines()
        self.assertTrue(line.startswith("source="))
        return json.loads(line[len("source="):])

    def test_binds_all_platforms_to_actual_run_and_attempt(self):
        for preview, channel in ((True, "prerelease"), (False, "stable")):
            self.release["prerelease"] = preview
            self.index["channel"] = channel
            calls = []
            self.assertEqual(self.result(calls=calls),
                             dict(sha="a" * 40, tag=self.tag, run=18700, attempt=2, files=self.expected))
            self.assertEqual(calls, ["verify"])

    def test_untrusted_or_incomplete_runs_do_not_execute_a_verifier(self):
        for target, field, invalid in (
                (self.env, "GITHUB_EVENT_NAME", "workflow_dispatch"), (self.env, "GITHUB_REF", "refs/heads/other"),
                (self.named, "linuxX64Sha256", "d" * 64), (self.env, "KSCRIPT_REGISTRY_PUBLIC_KEY", ""),
                (self.run["head_repository"], "id", 77), (self.run, "head_branch", "other"),
                (self.run, "event", "pull_request"), (self.run, "conclusion", "failure"),
                (self.run, "path", ".github/workflows/other.yml"), (self.run, "run_number", 1301),
                (self.jobs[0], "conclusion", "failure"), (self.jobs[1], "run_id", 42),
                (self.jobs[2], "run_attempt", 1), (self.jobs[2], "head_sha", "f" * 40),
                (self.jobs[2], "runner_group_id", 1), (self.jobs[2]["steps"][1], "conclusion", "skipped"),
                (self.ref, "sha", "f" * 40), (self.ref, "type", "tag"), (self.release, "draft", True),
                (self.release, "published_at", None)):
            with self.subTest(field=field), patch.dict(target, {field: invalid}):
                calls = []
                self.assertEqual(self.result(calls=calls), {})
                self.assertFalse(calls)
        self.assertEqual(self.result(fail="ancestry"), {})

    def test_no_partial_inventory_on_signature_or_manifest_failure(self):
        self.assertEqual(self.result(fail="signature"), {})
        for target, field, invalid in (
                (self.index, "channel", "stable"), (self.index, "tag", "catalog/999.2"),
                (self.index["sha256"], source.VERIFIER, "invalid"),
                (self.catalogue["programs"]["desktop"]["macos-x64"], "tag", "catalog/1000.1"),
                (self.catalogue["programs"]["desktop"]["linux-x64"], "name", "../kscript"),
                (self.catalogue["programs"]["services"]["linux-x64"], "sha256", "e" * 64),
                (self.release["assets"][0], "size", source.NATIVE_LIMIT + 1)):
            with self.subTest(field=field), patch.dict(target, {field: invalid}):
                self.assertEqual(self.result(), {})

    def test_invalid_or_oversized_metadata_cannot_produce_output(self):
        with self.assertRaises(ValueError):
            source.unique([("name", "good"), ("name", "duplicate")])
        with patch.dict(os.environ, GH_TOKEN="fixture", HOME="/tmp", PATH="/bin"), \
                patch.object(source.subprocess, "run", side_effect=lambda *a, **k: k["stdout"].write(b"bad")):
            with self.assertRaises(ValueError):
                source.request("releases/assets/9", 2, binary=True)


if __name__ == "__main__":
    unittest.main()
