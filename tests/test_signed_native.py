"""The only reusable release bytes have both a signed hash and a matching main receipt."""
from contextlib import chdir, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import signed_native as native


class SignedNative(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(chdir(folder.name))
        self.key = "a" * 64
        self.env = dict(GITHUB_REPOSITORY=native.REPO, GITHUB_REPOSITORY_ID="20",
                        GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="push",
                        GITHUB_RUN_ID="900", GITHUB_RUN_NUMBER="60", GITHUB_RUN_ATTEMPT="2",
                        GITHUB_SHA="b" * 40, NATIVE_ROLE="build", PLATFORM="linux-x64",
                        RUNNER_OS="Linux", RUNNER_ARCH="X64", ImageVersion="20261229.1",
                        RUSTUP_TOOLCHAIN="1.91.1", NATIVE_KEY=self.key)
        self.role, self.platform = "build", "linux-x64"
        names = [name for platform in native.PLATFORMS for role in ("build", "window")
                 for name in native.pr_native.files(role, platform)]
        self.files = {name: hashlib.sha256(name.encode()).hexdigest() for name in names}
        self.source = dict(tag="catalog/60.2", run=900, attempt=2, sha="b" * 40, files=self.files)
        self.run = dict(id=900, run_number=60, run_attempt=2, head_sha="b" * 40,
                        repository=dict(id=20), head_repository=dict(id=20), path=native.WORKFLOW,
                        event="push", head_branch="main", status="completed", conclusion="success")
        self.job = dict(id=44, name="companion-linux-build", run_id=900, run_attempt=2, head_sha="b" * 40,
                        status="completed", conclusion="success", runner_group_id=0,
                        runner_group_name="GitHub Actions", labels=["ubuntu-24.04"],
                        steps=[dict(name="Record native build identity", conclusion="success")])
        self.jobs = dict(total_count=1, jobs=[self.job])
        self.assets = [dict(name=name, id=i, size=len(name), state="uploaded") for i, name in enumerate(names, 1)]
        self.release = dict(tag_name="catalog/60.2", draft=False, published_at="today", assets=self.assets)
        self.payload = {item["id"]: item["name"].encode() for item in self.assets}
        self.downloads = []
        self.log = self.record()
        self.destination = Path("prebuilt-native")

    def record(self):
        folder = Path("target-artifacts")
        folder.mkdir(exist_ok=True)
        for name in native.pr_native.files(self.role, self.platform):
            (folder / name).write_bytes(name.encode())
        output = io.StringIO()
        with patch.dict(os.environ, self.env, clear=True), redirect_stdout(output):
            native.main("record")
        return b"2026-12-29T09:25:22.1234567Z " + output.getvalue().strip().encode() + b"\r\n"

    def request(self, endpoint, token, deadline, limit, *, binary=False):
        self.assertEqual(token, "read")
        self.assertLessEqual(deadline - time.monotonic(), 30)
        if endpoint == "actions/jobs/44/logs":
            return self.log
        if binary:
            item = int(endpoint.removeprefix("releases/assets/"))
            self.downloads.append(item)
            return self.payload[item]
        return json.dumps({"actions/runs/900": self.run,
                           "actions/runs/900/attempts/2/jobs?per_page=100": self.jobs,
                           "releases/tags/catalog/60.2": self.release}[endpoint]).encode()

    def restore(self, source=None):
        env = dict(self.env, GITHUB_RUN_NUMBER="61", GITHUB_RUN_ID="905", GITHUB_SHA="c" * 40,
                   GH_TOKEN="read", SOURCE=json.dumps(self.source) if source is None else source)
        output = io.StringIO()
        with patch.dict(os.environ, env, clear=True), patch.object(native, "fingerprint", return_value=self.key), \
                patch.object(native, "request", self.request), redirect_stdout(output), redirect_stderr(io.StringIO()):
            native.main("restore")
        return output.getvalue().splitlines()

    def miss(self, source=None):
        self.assertEqual(self.restore(source), [f"key={self.key}"])
        self.assertFalse(self.destination.exists())

    def test_bound_pair_installed_together(self):
        # A previous clean build after a miss must be able to seed a hit.
        self.log = b"2026-12-29T09:25:22Z Signed native miss (ValueError). Building clean.\n" + self.log
        self.assertEqual(self.restore(), [f"key={self.key}", "mode=restored"])
        self.assertEqual(len(self.downloads), 2)
        for name in native.pr_native.files(self.role, self.platform):
            program = self.destination / name
            self.assertEqual(program.read_bytes(), name.encode())
            self.assertTrue(os.access(program, os.X_OK))

    def test_windows_desktop_uses_only_its_own_signed_exe(self):
        self.role, self.platform = "window", "windows-arm64"
        self.env.update(NATIVE_ROLE=self.role, PLATFORM=self.platform)
        self.job.update(labels=["windows-11-arm"], name="desktop / desktop (windows-11-arm, windows-arm64)")
        self.log = self.record()
        self.assertEqual(self.restore(), [f"key={self.key}", "mode=restored"])
        self.assertEqual([p.name for p in self.destination.iterdir()], ["kscript-desktop-windows-arm64.exe"])

    def test_invalid_or_absent_source_still_records_new_key(self):
        for source in ["{}", "{", "null", '{"run":900,"run":900}', json.dumps(dict(self.source, files=[])),
                       json.dumps(dict(self.source, tag="../other")), json.dumps(dict(self.source, attempt=True))]:
            self.miss(source)
        self.assertFalse(self.downloads)
        for name, value in [("GITHUB_EVENT_NAME", "workflow_dispatch"), ("GITHUB_REF", "refs/heads/topic"),
                            ("GITHUB_REPOSITORY", "fork/repo")]:
            with patch.dict(self.env, {name: value}):
                self.assertEqual(self.restore(), [])

    def test_require_complete_historical_job_and_main_workflow(self):
        for obj, changes in [
                (self.run, dict(path="other", head_repository={"id": 3}, event="pull_request",
                                head_branch="pr", run_attempt=1, run_number=61, conclusion="failure")),
                (self.job, dict(name="companion-linux", run_id=2, head_sha="d" * 40, run_attempt=1,
                                runner_group_id=1, runner_group_name="local", labels=["self-hosted"],
                                steps=[dict(name="Record native build identity", conclusion="skipped")],
                                conclusion="skipped")),
                (self.jobs, dict(total_count=101, jobs=[self.job, self.job]))]:
            for name, value in changes.items():
                with self.subTest(name=name), patch.dict(obj, {name: value}):
                    self.miss()
        self.assertFalse(self.downloads)

    def test_require_unique_timestamped_receipt_for_exact_key_run_sha_and_signed_files(self):
        original = self.log
        for self.log in (b"", original * 2, original[29:], original.replace(b"900.2", b"900.1"),
                         original.replace(b"b" * 40, b"d" * 40), original.replace(b"a" * 64, b"x" * 64),
                         original.replace(b"services", b"desktop"), original.replace(b"=", b"=1")):
            self.miss()
        self.log = original
        with patch.dict(self.files, {"kscript-services-linux-x64": "e" * 64}):
            self.miss()
        self.assertFalse(self.downloads)

    def test_partial_or_invalid_download_never_installs(self):
        item = next(a for a in self.assets if a["name"] == "kscript-registry-linux-x64")
        for value in (0, True, native.NATIVE_LIMIT + 1, item["size"] + 1):
            with patch.dict(item, size=value):
                self.miss()
        with patch.dict(self.payload, {item["id"]: b"x" * item["size"]}):
            self.miss()
        with patch.object(self, "request", side_effect=TimeoutError):
            self.miss()
        with patch.dict(self.release, assets=self.assets + [item]):
            self.miss()
        self.assertEqual({p.name for p in Path(".").iterdir()}, {"target-artifacts"})

    def test_role_inputs_cover_lock_vendor_recipe_and_toolchain_without_catalogue_churn(self):
        def git(*args):
            return subprocess.check_output(["git", *args]).strip().decode()
        git("init", "-q")
        def change(path):
            file = Path(path)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"change")
            git("add", path)
            git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "change")
            os.environ["GITHUB_SHA"] = git("rev-parse", "HEAD")
        def keys():
            return tuple(native.fingerprint(role, "linux-x64") for role in ("build", "window"))
        with patch.dict(os.environ, self.env), patch.object(native.pr_native, "key", return_value="tools"):
            change("Cargo.toml")
            for path, affected in [
                    ("libraries/package/entry.kscript", (False, False)), ("registry/Cargo.lock", (True, False)),
                    ("services/src/jobs.rs", (True, False)), ("desktop/vendor/epaint/lib.rs", (False, True)),
                    ("desktop/Cargo.lock", (False, True)), ("tools/debian12.sh", (True, True)),
                    (".cargo/config.toml", (True, True)), (native.WORKFLOW, (True, True)),
                    (".github/actions/signed-native/action.yml", (True, True))]:
                before = keys()
                change(path)
                self.assertEqual(tuple(a != b for a, b in zip(before, keys())), affected, path)
            before = keys()
            for name in ("ImageVersion", "RUSTUP_TOOLCHAIN", "LDFLAGS", "CARGO_INCREMENTAL",
                         "SOURCE_DATE_EPOCH", "RANLIB", "LIBRARY_PATH"):
                with patch.dict(os.environ, {name: "changed"}):
                    self.assertNotEqual(keys(), before)
            Path("registry/Cargo.lock").write_bytes(b"dirty")
            with self.assertRaises(subprocess.CalledProcessError):
                keys()


if __name__ == "__main__":
    unittest.main()
