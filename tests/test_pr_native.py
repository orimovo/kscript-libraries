"""Preflight transfers executables while native assertions stay in the gate."""
import io
import json
import os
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


class Native(unittest.TestCase):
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
                self.assertIn("clippy --locked --all-targets", ran[0])
                if fail == "local":
                    self.assertEqual(len(ran), 2)
                    self.assertIn("test --locked --no-fail-fast", ran[1])
                    self.assertNotIn("--doc", ran[1])
                elif fail != "clippy":
                    self.assertEqual(ran[1:-1], tools)
                    self.assertIn("--doc", ran[-1])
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

    def test_release_and_main_always_build_locally(self):
        full = (ROOT / ".github/workflows/libraries.yml").read_text()
        key = full.split("      - &native-key\n")[1].split("      - &native-reuse")[0]
        for guard in ("refs/heads/mergify/merge-queue/", "github.ref != 'refs/heads/main'",
                      "!inputs.stable_editor", "inputs.release_sha == ''", "inputs.compiler == ''"):
            self.assertIn(guard, key)
        self.assertNotIn("native-reuse", full.split("\n  tag:\n")[1])
        self.assertEqual(full.count("      - *native-install"), 5)
        self.assertNotIn(": write", (ROOT / ".github/workflows/prebuild.yml").read_text())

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
                result = subprocess.run(["bash", ROOT / "tools/companions.sh"], env=env, cwd=root,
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
            result = subprocess.run(["bash", ROOT / "tools/window_program.sh", "macos-arm64", "--check-only"],
                                    cwd=root, env=env, timeout=10)
            self.assertEqual(result.returncode, 9)
            self.assertEqual((root / "ran").read_text().splitlines(), ["clippy", "test"])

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
