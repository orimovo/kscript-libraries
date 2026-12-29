"""Preflight transfers executables while native assertions stay in the gate."""
import hashlib
import io
import zipfile
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import pr_native
from ci_groups import called, jobs, matrix
from preflight_groups import PACKAGE, groups


class Native(unittest.TestCase):
    def test_intel_harness_skips_only_reviewed_python_drivers(self):
        import intel_cache

        with tempfile.TemporaryDirectory() as temp:
            original = Path.cwd()
            os.chdir(temp)
            try:
                def git(*args):
                    return subprocess.check_output(["git", "-c", "user.name=Test",
                                                    "-c", "user.email=test@example.invalid",
                                                    "-c", "commit.gpgsign=false", *args])

                def commit(path, text):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
                    git("add", str(path))
                    git("commit", "-qm", "fixture")
                    return intel_cache.identity("test")

                git("init", "-q")
                read = intel_cache.read

                def tools(*args):
                    return read(*args) if args[0] == "git" else "toolchain"

                with patch.object(intel_cache, "read", tools), \
                        patch.dict(os.environ, RUNNER_ARCH="X64"):
                    rust = Path("services/src/main.rs")
                    driver = Path("tests/passkeys.py")
                    commit(rust, "fn main() {}")
                    source = git("ls-tree", "-r", "HEAD", "--", "services").rstrip()
                    reviewed = hashlib.sha256(source).hexdigest()
                    with patch.object(intel_cache, "TEST_RECIPE", reviewed):
                        first = commit(driver, "old")
                        self.assertEqual(first, commit(driver, "new"))
                        timestamp = driver.stat().st_mtime_ns
                        intel_cache.prepare("test", first)
                        self.assertEqual(driver.stat().st_mtime_ns, timestamp)
                        self.assertEqual(rust.stat().st_mtime, 946684800)
                        fixture = commit(Path("tests/fixtures/rc16.sqlite"), "data")
                        self.assertNotEqual(first, fixture)
                        unknown = commit(Path("tests/service.rs"), 'include_bytes!("passkeys.py");')
                        self.assertNotEqual(fixture, unknown)
                        self.assertNotEqual(unknown, commit(driver, "new input"))
            finally:
                os.chdir(original)

    def test_window_source_timestamps(self):
        import intel_cache
        import stat
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as temp, patch.object(intel_cache, "identity", return_value="key"):
            source = Path(temp).resolve() / "app.rs"
            source.write_text("fn main() {}")
            listing = b"100644 blob 0\t" + os.fsencode(source) + b"\0"
            with patch.object(subprocess, "check_output", return_value=listing):
                intel_cache.prepare("window", "key")
                self.assertEqual(source.stat().st_mtime, 946684800)
                real = Path.lstat
                def junction(path):
                    if path == source.parent:
                        return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                    return real(path)
                with patch.object(Path, "lstat", junction), patch.object(os, "utime") as change:
                    with self.assertRaises(ValueError):
                        intel_cache.prepare("window", "key")
                    change.assert_not_called()
                with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=2)), \
                        patch.object(os, "utime") as change:
                    with self.assertRaises(ValueError):
                        intel_cache.prepare("window", "key")
                    change.assert_not_called()

    def test_companion_producers_and_consumers_pair_every_profile(self):
        prebuild = PACKAGE.split("\n  native:\n")[1]
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        full = matrix("companions")
        pairs = [(os_name, platform, role)
                 for os_name, platform in (("ubuntu-24.04-arm", "linux-arm64"), ("macos-15", "macos-arm64"),
                                           ("macos-15-intel", "macos-x64"), ("windows-2022", "windows-x64"),
                                           ("windows-11-arm", "windows-arm64")) for role in ("build", "test")]
        targets = [("macos-15" if (platform, task) == ("macos-x64", "build") else runner, platform, task)
                   for runner, platform, task in pairs]
        self.assertCountEqual(re.findall(r"os: ([^,]+), platform: ([^,]+), task: (\w+) }", full), targets)
        producers = [(runner, platform, role) for _, runner, platform, _, roles in groups() for role in roles]
        companions = pairs + [("ubuntu-24.04", "linux-x64", task) for task in ("build", "test")]
        windows = [(runner, platform, "window") for runner, platform, role in companions if role == "build"]
        self.assertCountEqual(producers, companions + windows + [("macos-15-intel", "macos-x64", "window-tests")])
        for _, platform, _ in pairs:
            self.assertCountEqual(pr_native.files("build", platform) + pr_native.files("test", platform),
                                  pr_native.files("all", platform))
        # shared-key supersedes key in rust-cache. Match the names written by the main jobs.
        self.assertIn("format('{0}-companions', inputs.platform)", prebuild)
        self.assertIn("'linux-x64-companion-linux'", prebuild)
        self.assertIn("if: matrix.task != 'test'\n        uses: actions/upload-artifact@", full)
        self.assertIn("companions", workflow.split("\n  tag:\n")[1].split("needs:")[1].splitlines()[0])
        self.assertIn("companions (macos-15, macos-x64, build)", workflow.split("\n  programs:\n")[1])

    def test_intel_programs_reject_the_wrong_slice_and_deployment_target(self):
        import check_intel

        for fields in ("cmd LC_VERSION_MIN_MACOSX\n version 10.12",
                       "cmd LC_BUILD_VERSION\n platform MACOS\n minos 10.12"):
            with patch.object(check_intel, "read", side_effect=["x86_64", fields]):
                check_intel.verify("desktop")
            for arch, info in (("arm64", fields), ("x86_64 arm64", fields),
                               ("x86_64", fields.replace("10.12", "11.0")), ("x86_64", "")):
                with patch.object(check_intel, "read", side_effect=[arch, info]), self.assertRaises(ValueError):
                    check_intel.verify("services")
        with patch.object(check_intel, "read", side_effect=["x86_64", fields.replace("MACOS", "IOS")]), \
                self.assertRaises(ValueError):
            check_intel.verify("registry")

    @unittest.skipIf(sys.platform == "win32", "POSIX companion stand-ins")
    def test_intel_starts_each_companion_and_requires_both_to_pass(self):
        import check_intel

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for tool, option in (("services", "check"), ("registry", "--help")):
                file = root / f"kscript-{tool}-macos-x64"
                file.write_text('#!/bin/sh\n[ -f "$(dirname "$0")/kscript-services.json" ] || exit 17\n'
                                f'[ "$1" = "{option}" ] && [ "$FAIL" != "{tool}" ]\n')
            env = {"RUNNER_ARCH": "X64", "RUNNER_OS": "macOS"}
            # A normal 022 umask must not create a group-readable configuration.
            original = subprocess.run

            def check_private(args, **kwargs):
                config = Path(kwargs["cwd"]) / "kscript-services.json"
                self.assertEqual(config.stat().st_mode & 0o777, 0o600)
                self.assertEqual(config.stat().st_nlink, 1)
                self.assertEqual(config.read_text(), "{}")
                return original(args, **kwargs)

            previous = os.umask(0o022)
            try:
                with patch.dict(os.environ, env | {"FAIL": ""}), patch.object(
                        check_intel.subprocess, "run", side_effect=check_private):
                    check_intel.start(root)
            finally:
                os.umask(previous)
            for tool in ("services", "registry"):
                with patch.dict(os.environ, env | {"FAIL": tool}), self.assertRaises(subprocess.CalledProcessError):
                    check_intel.start(root)
            with patch.dict(os.environ, env | {"RUNNER_ARCH": "ARM64"}), self.assertRaises(ValueError):
                check_intel.start(root)

    def test_role_platform_flags_and_sdk_bound(self):
        with patch.object(pr_native, "read", return_value="version") as read:
            key = pr_native.key("test", "macos-x64")
            self.assertNotEqual(key, pr_native.key("build", "macos-x64"))
            self.assertNotEqual(key, pr_native.key("test", "macos-arm64"))
            with patch.dict(os.environ, RUSTFLAGS="-C debuginfo=0"):
                self.assertNotEqual(key, pr_native.key("test", "macos-x64"))
            read.side_effect = lambda *args: "other SDK" if args[0] == "xcrun" else "version"
            self.assertNotEqual(key, pr_native.key("test", "macos-x64"))

    @unittest.skipIf(sys.platform == "win32", "Apple Silicon stand-in")
    def test_cross_producers_stage_only_x64_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = dict(os.environ, PLATFORM="macos-x64", RUNNER_ARCH="ARM64", RUNNER_OS="macOS",
                       GITHUB_ENV=str(root / "env"), PATH=f"{root}:/usr/bin:/bin")
            rustup = root / "rustup"
            rustup.write_text('#!/bin/sh\n[ "$*" = "target add x86_64-apple-darwin" ]\n')
            rustup.chmod(0o755)
            def run(tool, *args):
                subprocess.run(["bash", ROOT / "tools" / tool, *args], env=env, cwd=root, check=True, timeout=10)
            run("intel_target.sh")
            self.assertEqual((root / "env").read_text(), "CARGO_BUILD_TARGET=x86_64-apple-darwin\n")
            env["CARGO_BUILD_TARGET"] = "x86_64-apple-darwin"
            cargo = root / "cargo"
            cargo.write_text('#!/bin/sh\n[ "$1" = build ] && [ "$CARGO_BUILD_TARGET" = x86_64-apple-darwin ]\n')
            cargo.chmod(0o755)
            for tool in ("services", "registry", "window", "toolchain"):
                base = root / ("toolchain/target" if tool == "toolchain" else f"target/{tool}")
                profile = "debug" if tool == "toolchain" else "release"
                name = {"window": "kscript-desktop", "toolchain": "kscript"}.get(tool, "kscript-" + tool)
                for target, content in [("", "arm"), ("x86_64-apple-darwin", "intel")]:
                    path = base / target / profile / name
                    path.parent.mkdir(parents=True)
                    path.write_text(content)
            run("companions.sh", "build")
            run("window_program.sh", "macos-x64", "--build-only")
            run("test_windows.sh", "macos-x64", "--build-only")
            for tool in ("services", "registry", "desktop"):
                self.assertEqual((root / f"target-artifacts/kscript-{tool}-macos-x64").read_text(), "intel")
            self.assertEqual((root / "toolchain/target/debug/kscript").read_text(), "intel")

    def test_cross_harness_keys_bind_owner_and_target(self):
        with patch.object(pr_native, "read", return_value="version"), patch.dict(os.environ, clear=True):
            native = pr_native.ci_keys("build", "macos-x64")
            self.assertEqual(set(native), {"key"})
            os.environ["CARGO_BUILD_TARGET"] = "x86_64-apple-darwin"
            for owner, test in (("build", "test"), ("window", "window-tests")):
                keys = pr_native.ci_keys(owner, "macos-x64")
                self.assertEqual(keys["test-role"], test)
                self.assertEqual(keys["harness"], pr_native.key(test, "macos-x64"))
                self.assertNotEqual(keys["harness"], keys["key"])
                self.assertNotEqual(keys["key"], native["key"])
                self.assertEqual(pr_native.ci_keys(test, "macos-x64"), {"receive": "true"})
            self.assertEqual(set(pr_native.ci_keys("test", "linux-x64")), {"key"})

    def test_merged_companions_relay_only_release_test_harnesses(self):
        full = matrix("companions")
        guards = full.split("- id: native-key")[1].split("shell: bash")[0]
        self.assertIn("github.event_name == 'push' && github.ref == 'refs/heads/main' && matrix.task == 'test'", guards)
        self.assertIn("inputs.compiler == '' && !inputs.stable_editor && inputs.release_sha == ''", guards)
        self.assertEqual(full.count("preflight-merged: ${{ github.ref == 'refs/heads/main' && matrix.task == 'test' }}"), 2)
        with patch.object(pr_native, "read", return_value="version"), patch.dict(os.environ, clear=True):
            arm = pr_native.key("test", "macos-arm64")
            with patch.dict(os.environ, CARGO_BUILD_TARGET="x86_64-apple-darwin"):
                intel = pr_native.key("test", "macos-x64")
            # Only the test worker may relay. Its own build must still target ARM.
            self.assertEqual(pr_native.ci_keys("test", "macos-arm64", merged=True),
                             {"key": arm, "test-role": "test", "harness": intel})
            self.assertNotIn("CARGO_BUILD_TARGET", os.environ)
            self.assertEqual(pr_native.ci_keys("test", "macos-arm64"), {"key": arm})
            self.assertEqual(pr_native.ci_keys("test", "macos-x64", merged=True), {"receive": "true"})
            self.assertEqual(pr_native.ci_keys("test", "linux-arm64", merged=True),
                             {"key": pr_native.key("test", "linux-arm64")})
            for role in ("build", "all", "window", "window-tests"):
                with self.assertRaises(ValueError):
                    pr_native.ci_keys(role, "macos-arm64", merged=True)

    def test_merged_desktop_only_receives_its_own_intel_harnesses(self):
        with patch.object(pr_native, "read", return_value="toolchain"), patch.dict(os.environ, clear=True):
            self.assertEqual(pr_native.ci_keys("window-tests", "macos-x64", merged=True), {"receive": "true"})
            for role in ("window", "all", "build"):
                with self.assertRaises(ValueError):
                    pr_native.ci_keys(role, "macos-x64", merged=True)
            with self.assertRaises(ValueError):
                pr_native.ci_keys("window-tests", "linux-x64", merged=True)
            os.environ["CARGO_BUILD_TARGET"] = "x86_64-apple-darwin"
            relay = pr_native.key("window-tests", "macos-x64")
            self.assertNotEqual(relay, pr_native.key("window", "macos-x64"))
            self.assertNotEqual(relay, pr_native.key("test", "macos-x64"))
            self.assertEqual(pr_native.ci_keys("test", "linux-x64", merged=True),
                             {"key": pr_native.key("test", "linux-x64")})

    def test_merged_test_lookup_is_isolated_from_native_producers(self):
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        all_jobs = jobs(workflow)
        linux, intel = all_jobs["companion-linux"], all_jobs["desktop-intel-tests"]
        relay = all_jobs["desktop-intel-host"]
        main_only = ("github.event_name == 'push' && github.ref == 'refs/heads/main' && "
                     "inputs.compiler == '' && !inputs.stable_editor && inputs.release_sha == ''")
        test_guard = linux.split("id: native-key")[1].split("shell: bash")[0]
        ship_guard = all_jobs["companion-linux-build"].split("id: native-key")[1].split("shell: bash")[0]
        # The only eligibility difference is the isolated main test lookup.
        self.assertEqual(" ".join(test_guard.split()).replace(f"({main_only}) || ", ""), " ".join(ship_guard.split()))
        self.assertIn("NATIVE_ROLE: test\n", linux)
        self.assertIn("preflight-merged: ${{ github.ref == 'refs/heads/main' }}", linux)
        self.assertIn("preflight-early: true", linux)
        self.assertIn("NATIVE_ROLE: window-tests", intel)
        self.assertIn("*test-native-key", intel)
        self.assertIn("*test-native-reuse", intel)
        # Share only dependency builds. The PR harness relay remains main-only.
        desktop_cache = ("github.event_name == 'push' && (github.ref == 'refs/heads/main' || "
                         "startsWith(github.ref, 'refs/heads/mergify/merge-queue/')) && "
                         "inputs.compiler == '' && !inputs.stable_editor && inputs.release_sha == ''")
        self.assertIn("if: >- " + desktop_cache + " run:", " ".join(intel.split()))
        self.assertIn("save-if: ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' }}", intel)
        self.assertIn("CARGO_PROFILE_DEV_DEBUG=0", intel)
        self.assertIn("intel-desktop-checks", intel)
        for job, command in ((linux, "tools/companions.sh test"), (intel, "tools/pr_native.py check-desktop")):
            self.assertLess(job.index("*native-install"), job.index(command))
            self.assertIn("NATIVE_MODE: ${{ steps.native-install.outputs.mode }}", job)
            self.assertIn("permissions: *native-permissions", job)
            self.assertNotIn("upload-artifact", job)
            self.assertNotIn("signed-native", job)
        for name in ("companion-linux-build", "desktop-intel-window", "programs", "tag", "publish"):
            self.assertNotIn("test-native-", all_jobs[name])
            self.assertNotIn("main-intel-tests", all_jobs[name])
            self.assertNotIn("test-bundle", all_jobs[name])
            self.assertNotIn("CARGO_PROFILE_DEV_DEBUG", all_jobs[name])
        handoff = relay.split("*cross-intel")[1].split("&desktop-source")[0]
        self.assertIn("id: test-key if: &main-intel-tests >- " + main_only + " shell: bash", " ".join(handoff.split()))
        self.assertEqual(handoff.count("if: *main-intel-tests"), 2)
        self.assertIn("NATIVE_ROLE: window-tests", handoff)
        self.assertIn("if: steps.test-key.outputs.key != ''", handoff)
        self.assertIn("preflight-key: ${{ steps.test-key.outputs.key }}", handoff)
        self.assertIn("preflight-merged: true", handoff)
        self.assertIn("preflight-early: true", handoff)
        self.assertIn("intel-window-tests-${{ github.run_attempt }}", handoff)
        self.assertIn("preflight-hit == 'true' && 'intel-harness.tar' || 'intel-harness.miss'", handoff)
        self.assertNotIn("native-install", relay)
        self.assertNotIn("check-desktop", relay)

    def test_intel_handoff_is_attempt_scoped_complete_and_x64_only(self):
        env = dict(GITHUB_RUN_ID="70", GITHUB_RUN_ATTEMPT="3", GITHUB_REPOSITORY="example/repo", RUNNER_ARCH="X64",
                   GITHUB_SHA="head", GITHUB_REPOSITORY_ID="5", GH_TOKEN="fixture")
        for role in ("test", "window-tests"):
            tests = pr_native.files(role, "macos-x64")
            def metadata(command, **kwargs):
                self.assertEqual(command[-1], f"repos/example/repo/actions/runs/70/artifacts?name=intel-{role}-3")
                self.assertEqual(kwargs["env"]["GH_TOKEN"], "fixture")
                origin = dict(id=69 if case == "run" else 70, head_sha="head", repository_id=5, head_repository_id=5)
                digest = "sha256:" + hashlib.sha256(data).hexdigest()
                item = dict(id=9, name=f"intel-{role}-2" if case == "attempt" else f"intel-{role}-3",
                            digest="other" if case == "digest" else digest, expired=False, workflow_run=origin,
                            size_in_bytes=len(data) + int(case == "size"))
                return json.dumps(dict(total_count=1, artifacts=[item]))
            def download(command, **kwargs):
                self.assertEqual(command[-1], "repos/example/repo/actions/artifacts/9/zip")
                self.assertEqual(kwargs["env"]["GH_TOKEN"], "fixture")
                kwargs["stdout"].write(data)
            def arch(*args):
                self.assertNotIn("GH_TOKEN", os.environ)
                return "arm64" if case == "wrong arch" else "x86_64"
            for case in ("ok", "run", "attempt", "digest", "size", "miss", "partial", "wrong arch"):
                tar, outer = io.BytesIO(), io.BytesIO()
                with tarfile.open(fileobj=tar, mode="w") as archive:
                    for test in tests[:-1] if case == "partial" else tests:
                        item = tarfile.TarInfo(test)
                        item.size = 1
                        archive.addfile(item, io.BytesIO(b"x"))
                with zipfile.ZipFile(outer, "w") as bundle:
                    bundle.writestr("intel-harness.miss" if case == "miss" else "intel-harness.tar", tar.getvalue())
                data = outer.getvalue()
                with self.subTest(role=role, case=case), tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env), \
                        patch.object(pr_native.subprocess, "check_output", side_effect=metadata), \
                        patch.object(pr_native.subprocess, "run", side_effect=download), \
                        patch.object(pr_native, "read", side_effect=arch):
                    cwd = Path.cwd()
                    os.chdir(tmp)
                    try:
                        if case == "partial":
                            with self.assertRaises(ValueError):
                                pr_native.receive(role, "macos-x64")
                        else:
                            self.assertEqual(pr_native.receive(role, "macos-x64"), case == "ok")
                        dest = Path("prebuilt-native")
                        self.assertEqual(dest.exists(), case == "ok")
                        if case == "ok":
                            self.assertCountEqual([f.name for f in dest.iterdir()], tests)
                    finally:
                        os.chdir(cwd)
        with patch.dict(os.environ, env), patch.object(pr_native.time, "monotonic", side_effect=[0, 46]):
            self.assertFalse(pr_native.receive("test", "macos-x64"))
        with self.assertRaises(ValueError):
            pr_native.receive("build", "macos-x64")

    def test_first_attempt_allows_a_late_intel_relay_but_stays_bounded(self):
        env = dict(GITHUB_RUN_ID="70", GITHUB_RUN_ATTEMPT="1", GITHUB_REPOSITORY="example/repo",
                   RUNNER_ARCH="X64", GITHUB_REF="refs/heads/main", GH_TOKEN="fixture")
        for status, calls in (("in_progress", 3), ("completed", 2), ("queued", 2)):
            jobs = {"jobs": [{"name": "companions / companions (macos-15, macos-arm64, test)", "status": status}]}
            with patch.dict(os.environ, env), patch.object(pr_native.time, "monotonic", side_effect=[0, 48, 52, 91]), \
                    patch.object(pr_native.time, "sleep"), patch.object(pr_native.subprocess, "check_output",
                    side_effect=['{"total_count":0}', json.dumps(jobs), '{"total_count":0}']) as poll:
                self.assertFalse(pr_native.receive("test", "macos-x64"))
                self.assertEqual(poll.call_count, calls)
                self.assertIn("/attempts/1/jobs?", poll.call_args_list[1].args[0][-1])

    def test_application_debug_cache_is_isolated_from_the_shipping_build(self):
        producer, worker = jobs(called("desktop")).values()
        self.assertNotIn("rust-cache@", producer)
        self.assertNotIn("-desktop-tests", producer)
        self.assertNotIn("CARGO_PROFILE_DEV_DEBUG", producer)
        cache = worker.split("compiler-pin", 1)[0]
        self.assertIn("if: runner.os == 'Windows'", cache)
        self.assertLess(cache.index("CARGO_PROFILE_DEV_DEBUG=0"), cache.index("Swatinem/rust-cache@"))
        self.assertIn("shared-key: ${{ env.PLATFORM }}-desktop-tests\n          workspaces: desktop", cache)
        self.assertIn("cache-bin: 'false'", cache)
        self.assertIn("save-if: ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' }}", cache)
        for option in ("--check-only", "--lint-only", "--prepare"):
            self.assertLess(worker.index(option), worker.index("wait-artifacts@"))
        self.assertLess(worker.index("actions/download-artifact@"), worker.index("--test-only"))

    def test_native_release_target_cache_is_separate_from_pr_transfers(self):
        desktop = matrix("desktop")
        # A shipping build of the desktop keeps and restores no release target.
        self.assertNotIn("WINDOW_ROLE", desktop)
        self.assertNotIn("actions/cache", desktop)
        producer, worker = jobs(called("desktop")).values()
        self.assertNotIn("compiler-pin", producer)
        self.assertNotIn("preflight-merged:", producer)
        self.assertNotIn("actions/cache/save@", worker)
        self.assertNotIn("upload-artifact@", worker)
        self.assertIn("matrix: &platforms", producer)
        self.assertIn("matrix: *platforms", worker)
        self.assertNotIn("needs:", worker)
        artifact = "native-desktop-${{ env.PLATFORM }}"
        self.assertIn("name: " + artifact, producer)
        self.assertIn("names: " + artifact, worker)
        self.assertIn("producers: desktop (${{ matrix.os }}, ${{ matrix.platform }})", worker)
        self.assertIn("name: " + artifact, worker)
        self.assertLess(worker.index("compiler-pin"), worker.index("tools/compilers.py checkout"))
        self.assertLess(worker.index("tools/compilers.py checkout"), worker.index("tools/pr_host.py install"))
        self.assertLess(worker.index("tools/pr_host.py install"), worker.index("--build-only"))
        self.assertLess(worker.index("--build-only"), worker.index("wait-artifacts@"))
        self.assertLess(worker.index("wait-artifacts@"), worker.index("actions/download-artifact@"))
        self.assertLess(worker.index("actions/download-artifact@"), worker.index("tools/test_windows.sh \"$PLATFORM\" --prebuilt"))
        companions = matrix("companions")
        self.assertNotIn("&& 'build'", companions)
        self.assertIn("MATCHED_KEY:", companions)
        for job in (companions, desktop):
            self.assertNotIn("restore-keys:", job)

    @unittest.skipIf(sys.platform == "win32", "Bash test harness")
    def test_window_checks_run_exactly_once_and_require_both_results(self):
        workflow = matrix("desktop")
        self.assertIn('run: bash tools/window_program.sh "$PLATFORM" --build-only', workflow)
        self.assertEqual(workflow.count("env: *window-mode"), 1)
        setup = workflow.split("name: Check the toolkit", 1)[1].split("      - uses:", 1)[0]
        setup = setup.split("run: |", 1)[1]
        gui = workflow.split("name: Open windows, and pack and open an app", 1)[1].split("run: |", 1)[1]
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp, "tools")
            tools.mkdir()
            (tools / "window_program.sh").write_bytes((ROOT / "tools/window_program.sh").read_bytes())
            cargo = Path(tmp, "cargo")
            cargo.write_text("""#!/bin/sh
echo "$1" >> ran
if [ "$RUNNER_OS" = Windows ]; then
  [ "$CARGO_PROFILE_DEV_DEBUG" = 0 ] || exit 11
else
  [ -z "$CARGO_PROFILE_DEV_DEBUG" ] || exit 12
fi
[ -z "$CARGO_HOME" ] || exit 13
if [ "$1" = clippy ]; then exit "$LINT_CODE"; fi
exit "$CHECK_CODE"
""")
            cargo.chmod(0o755)
            (tools / "test_windows.sh").write_text("""
if [[ "$2" == --prepare ]]; then echo prepare >> ran; exit "$PREP_CODE"; fi
[[ "$2" == --prebuilt && "$3" == --prepared ]] || exit 10
echo gui >> ran
exit "$GUI_CODE"
""")
            for system in ("Linux", "Windows", "macOS"):
                for failure in ("", "lint", "prep", "check", "gui"):
                    env = dict(PATH=f"{tmp}:/usr/bin:/bin", PLATFORM="sample", RUNNER_OS=system,
                               CHECK_CODE="0", GUI_CODE="0", LINT_CODE="0", PREP_CODE="0")
                    if system == "Windows":
                        env["CARGO_PROFILE_DEV_DEBUG"] = "0"
                    if failure:
                        env[failure.upper() + "_CODE"] = "7"
                    ran = Path(tmp, "ran")
                    ran.write_text("")
                    script = setup + "\necho wait >> ran\nexport CARGO_HOME=compiler CARGO_PROFILE_DEV_DEBUG=0\n" + gui
                    result = subprocess.run(["bash", "-eu", "-c", script], cwd=tmp, env=env, timeout=10)
                    self.assertEqual(result.returncode, 7 if failure else 0)
                    actual = ran.read_text().splitlines()
                    if system == "Windows":
                        self.assertCountEqual(actual[:2], ["clippy", "prepare"])
                        if failure in ("lint", "prep"):
                            self.assertEqual(len(actual), 2)
                        else:
                            self.assertEqual(actual[2], "wait")
                            self.assertCountEqual(actual[3:], ["test", "gui"])
                    elif failure == "lint":
                        self.assertEqual(actual, ["clippy"])
                    elif system == "Linux" and failure == "check":
                        self.assertEqual(actual, ["clippy", "test"])
                    else:
                        before = ["clippy", "test", "prepare"] if system == "Linux" else ["clippy", "prepare"]
                        if failure == "prep":
                            self.assertEqual(actual, before)
                        else:
                            self.assertEqual(actual[:len(before) + 1], before + ["wait"])
                            after = ["gui"] if system == "Linux" else ["test", "gui"]
                            self.assertCountEqual(actual[len(before) + 1:], after)

    @unittest.skipIf(sys.platform == "win32", "Bash test harness")
    def test_windows_lint_and_mesa_overlap_and_both_gate_the_wait(self):
        for platform in ("windows-arm64", "windows-x64"):
            with self.subTest(platform=platform):
                self.check_windows_overlap(platform)

    def check_windows_overlap(self, platform):
        step = matrix("desktop").split("name: Check the toolkit", 1)[1].split("      - uses:", 1)[0]
        setup = step.split("run: |", 1)[1]
        for lint, mesa in ((0, 0), (7, 0), (0, 8), (7, 8)):
            with self.subTest(lint=lint, mesa=mesa), tempfile.TemporaryDirectory() as tmp:
                tools = Path(tmp, "tools")
                tools.mkdir()
                for script, option, other, status in (
                    ("window_program", "--lint-only", "--prepare", lint),
                    ("test_windows", "--prepare", "--lint-only", mesa),
                ):
                    (tools / f"{script}.sh").write_text(f"""
[[ "$2" == {option} ]] || exit 9
echo "$2" >> ran
for i in {{1..100}}; do
  if grep -qx -- {other} ran; then echo done >> ran; exit {status}; fi
  sleep 0.02
done
exit 10
""")
                env = dict(PATH="/usr/bin:/bin", PLATFORM=platform, RUNNER_OS="Windows")
                result = subprocess.run(["bash", "-eu", "-c", setup + "\necho wait >> ran"],
                                        cwd=tmp, env=env, timeout=10)
                self.assertEqual(result.returncode, lint or mesa)
                actual = Path(tmp, "ran").read_text().splitlines()
                if not (lint or mesa):
                    self.assertEqual(actual.pop(), "wait")
                self.assertCountEqual(actual, ["--lint-only", "--prepare", "done", "done"])

    def test_preflight_pairs_exclude_only_progress_notes(self):
        keys = 0
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            lines = path.read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if line.strip().startswith("preflight-key:"):
                    self.assertEqual(lines[i + 1].strip(), "preflight-noninputs: progress", path)
                    keys += 1
        self.assertGreaterEqual(keys, 10)

    def test_cross_harnesses_are_sent_before_optional_program_builds(self):
        source = PACKAGE
        self.assertIn("inputs.platform == 'macos-x64' && 'macos-15' || inputs.os", source)
        self.assertIn("runs-on: *builder", source)
        self.assertEqual(source.count("run: bash tools/intel_target.sh"), 2)
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        self.assertIn("intel-${{ steps.native-key.outputs.test-role }}-${{ github.run_attempt }}", workflow)
        companions = matrix("companions")
        send = "name: intel-${{ steps.native-key.outputs.test-role }}-${{ github.run_attempt }}"
        self.assertLess(companions.index(send), companions.index("preflight-path: native.tar"))
        window = workflow.split("\n  desktop-intel-window:\n")[1].split("\n  desktop-intel-tests:\n")[0]
        self.assertLess(window.index(send), window.index("bash tools/window_program.sh"))
        self.assertIn("steps.native-key.outputs.receive == 'true'", workflow)

    def test_new_targets_cannot_be_silently_omitted(self):
        target = dict(name="kscript-services", kind=["bin"])
        package = dict(id="services", targets=[target])
        message = dict(reason="compiler-artifact", profile=dict(test=True),
                       executable="binary", package_id="services")
        with patch.object(pr_native, "read", side_effect=lambda *args: json.dumps(dict(packages=[package]))):
            self.assertEqual(pr_native.test_binary("services", [message]), Path("binary"))
            for messages in ([], [message, message], [dict(message, package_id="other")]):
                with self.assertRaises(ValueError):
                    pr_native.test_binary("services", messages)
            package["targets"].append(dict(name="another", kind=["lib"]))
            with self.assertRaises(ValueError):
                pr_native.test_binary("services", [message])

    def test_desktop_harnesses_cover_each_cargo_target_exactly_once(self):
        targets = [dict(name=name, kind=[kind], test=True)
                   for kind, name in (("lib", "kscript_desktop"), ("bin", "kscript-desktop"), ("test", "view"))]
        package = dict(id="desktop", targets=targets)
        messages = [dict(reason="compiler-artifact", package_id="desktop", profile=dict(test=True),
                         target=item, executable=item["name"]) for item in targets]
        with patch.object(pr_native, "read", side_effect=lambda *args: json.dumps(dict(packages=[package]))):
            self.assertCountEqual(pr_native.desktop_binaries(messages), pr_native.files("window-tests", "macos-x64"))
            for bad in (messages[:-1], messages + messages):
                with self.assertRaises(ValueError):
                    pr_native.desktop_binaries(bad)
            targets.append(dict(name="extra", kind=["test"], test=True))
            with self.assertRaises(ValueError):
                pr_native.desktop_binaries(messages)

    @unittest.skipIf(sys.platform == "win32", "POSIX Intel runner stand-ins")
    def test_intel_clippy_all_harnesses_and_docs_are_mandatory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "desktop").mkdir()
            (root / "prebuilt-native").mkdir()
            tools = pr_native.files("window-tests", "macos-x64")
            for name in tools:
                path = root / "prebuilt-native" / name
                path.write_text(f'#!/bin/sh\necho {name} >> ../ran\n[ "$FAIL" != "{name}" ]\n')
                path.chmod(0o755)
            cargo = root / "cargo"
            cargo.write_text('#!/bin/sh\necho "$*" >> ran\n[ "$FAIL" != "$1" ]\n')
            cargo.chmod(0o755)
            for fail in ("", *tools, "test", "clippy", "local"):
                env = dict(os.environ, NATIVE_ROLE="window-tests", PLATFORM="macos-x64", FAIL=fail,
                           PATH=f"{root}:/usr/bin:/bin", NATIVE_MODE="" if fail == "local" else "restored")
                result = subprocess.run([sys.executable, ROOT / "tools/pr_native.py", "check-desktop"],
                                        cwd=root, env=env, capture_output=True, timeout=10)
                self.assertEqual(result.returncode == 0, fail in ("", "local"))
                ran = (root / "ran").read_text().splitlines()
                cargo_runs = [line for line in ran if line not in tools]
                self.assertEqual(len(cargo_runs), 2)
                self.assertIn("clippy --locked --all-targets", cargo_runs[0])
                if fail == "local":
                    self.assertEqual(len(ran), 2)
                    self.assertIn("test --locked --no-fail-fast", ran[1])
                    self.assertNotIn("--doc", ran[1])
                else:
                    self.assertEqual([line for line in ran if line in tools], tools)
                    self.assertIn("--doc", cargo_runs[1])
                (root / "ran").unlink()

    def test_install_is_complete_or_absent(self):
        names = pr_native.files("all", "windows-arm64")
        self.assertEqual(set(names), {"kscript-services-windows-arm64.exe", "kscript-registry-windows-arm64.exe",
                                      "test-registry.exe", "test-services.exe"})
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "native.tar"
            dest = Path(directory) / "bin"
            for entries in (names[:-1], names + names, names + ["../extra"], ["link"]):
                with tarfile.open(archive, "w") as tar:
                    for name in entries:
                        entry = tarfile.TarInfo(name if name != "link" else names[0])
                        entry.size = 3
                        if name == "link":
                            entry.type = tarfile.SYMTYPE
                        tar.addfile(entry, io.BytesIO(b"app"))
                with self.assertRaises(ValueError):
                    pr_native.install(archive, names, dest)
                self.assertFalse(dest.exists())
            self.assertFalse((Path(directory) / "extra").exists())

    def test_release_and_main_always_build_shipping_binaries_locally(self):
        full = (ROOT / ".github/workflows/libraries.yml").read_text()
        key = full.split("      - &native-key\n")[1].split("      - &native-reuse")[0]
        for guard in ("refs/heads/mergify/merge-queue/", "github.ref != 'refs/heads/main'",
                      "!inputs.stable_editor", "inputs.release_sha == ''", "inputs.compiler == ''"):
            self.assertIn(guard, key)
        self.assertNotIn("native-reuse", full.split("\n  tag:\n")[1])
        self.assertEqual(full.count("      - *native-install"), 3)
        for name in ("companions", "desktop"):
            consumer = matrix(name).split("- id: native-key")[1].split("\n      - ", 1)[0].split("\n      # ", 1)[0]
            expected = key.split("id: native-key")[1].strip()
            if name == "companions":
                expected = expected.replace("if: >-\n", "if: >-\n"
                    "          (github.event_name == 'push' && github.ref == 'refs/heads/main' && matrix.task == 'test' &&\n"
                    "           inputs.compiler == '' && !inputs.stable_editor && inputs.release_sha == '') ||\n")
            self.assertEqual(expected, consumer.strip())
            self.assertIn("tools/pr_native.py", matrix(name).split("- id: native-install")[1])
        self.assertNotIn(": write", PACKAGE)

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-in for Windows test executables")
    def test_restored_tests_run_with_isolation_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for directory in ("services", "registry", "prebuilt-native"):
                (root / directory).mkdir()
            for name in pr_native.files("all", "windows-arm64"):
                tool = root / "prebuilt-native" / name
                tool.write_text('''#!/bin/sh
echo "${PWD##*/} $*" >> ../runs
echo "test result: ok. 1 passed;"
if [ "${PWD##*/}" = "$FAIL" ]; then exit 8; fi
''')
                tool.chmod(0o755)
            for fail in ("", "services", "registry"):
                env = dict(os.environ, PLATFORM="windows-arm64", RUNNER_OS="Windows",
                           NATIVE_MODE="restored", FAIL=fail, PATH="/usr/bin:/bin")
                script = ROOT / "tools/companions.sh"
                subprocess.run(["bash", script, "build"], env=env, cwd=root, check=True, timeout=10)
                result = subprocess.run(["bash", script, "test"], env=env, cwd=root,
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 8 if fail else 0)
                if not fail:
                    lock = "jobs::tests::a_key_stands_for_one_outstanding_job"
                    self.assertEqual((root / "runs").read_text().splitlines(),
                                     ["services --exact " + lock, "services --exact --skip " + lock, "registry "])
                stage = root / "target-artifacts"
                self.assertCountEqual([p.name for p in stage.iterdir()], pr_native.files("build", "windows-arm64"))
                for p in stage.iterdir():
                    p.unlink()
                stage.rmdir()

    @unittest.skipIf(sys.platform == "win32", "POSIX test harnesses")
    def test_linux_restored_tests_keep_package_cwd_and_propagate_tls_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for directory in ("services", "registry", "prebuilt-native"):
                (root / directory).mkdir()
            for name in pr_native.files("test", "linux-x64"):
                tool = root / "prebuilt-native" / name
                tool.write_text('#!/bin/sh\necho "${PWD##*/} $*" >> ../ran\nif [ "$1" = --ignored ]; then exit 7; fi\n')
                tool.chmod(0o755)
            env = dict(os.environ, RUNNER_OS="Linux", PLATFORM="linux-x64", NATIVE_MODE="restored")
            result = subprocess.run(["bash", ROOT / "tools/companions.sh", "test"], cwd=root, env=env, timeout=10)
            self.assertEqual(result.returncode, 7)
            self.assertEqual((root / "ran").read_text().splitlines(), [
                "services ", "registry ", "services --ignored --exact client::tls::https_certificate_validation"])

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-in for Cargo")
    def test_independent_toolkit_checks_run_all_tests_and_propagate_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cargo = root / "cargo"
            cargo.write_text('#!/bin/sh\necho "$1" >> ran\nif [ "$1" = test ]; then exit 9; fi\n')
            cargo.chmod(0o755)
            env = dict(os.environ, RUNNER_OS="macOS", PATH=f"{root}:/usr/bin:/bin")
            for option, expected, code in [
                ("--check-only", ["clippy", "test"], 9),
                ("--lint-only", ["clippy"], 0),
                ("--test-only", ["test"], 9),
            ]:
                (root / "ran").write_text("")
                result = subprocess.run(["bash", ROOT / "tools/window_program.sh", "macos-arm64", option],
                                        cwd=root, env=env, timeout=10)
                self.assertEqual(result.returncode, code)
                self.assertEqual((root / "ran").read_text().splitlines(), expected)

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-in for Cargo")
    def test_window_restore_runs_clippy_and_tests(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "prebuilt-native").mkdir()
            (root / "prebuilt-native/kscript-desktop-macos-x64").write_bytes(b"window")
            cargo = root / "cargo"
            cargo.write_text('#!/bin/sh\necho "$1" >> ran\n')
            cargo.chmod(0o755)
            env = dict(os.environ, RUNNER_OS="macOS", NATIVE_MODE="restored", PATH=f"{root}:/usr/bin:/bin")
            subprocess.run(["bash", ROOT / "tools/window_program.sh", "macos-x64"], cwd=root, env=env,
                           timeout=10, check=True)
            self.assertEqual((root / "ran").read_text().splitlines(), ["clippy", "test"])
            self.assertEqual((root / "target-artifacts/kscript-desktop-macos-x64").read_bytes(), b"window")


if __name__ == "__main__":
    unittest.main()
