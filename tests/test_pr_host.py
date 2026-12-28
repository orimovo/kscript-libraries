"""Check local Preflight inputs, archive installation and the queue fallback."""
import io
import os
import subprocess
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import pr_host
import package_rust
from ci_groups import matrix
from preflight_groups import CALLER, PACKAGE, groups
from scurry_packages import bundle, install


class Hosts(unittest.TestCase):
    def test_package_host_installs_only_the_pinned_native_toolchain(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(package_rust.subprocess, "run") as install:
            pin, output = Path(tmp, "rust-toolchain.toml"), Path(tmp, "env")
            package_rust.setup(pin, output)
            pin.write_text('[toolchain]\nchannel = "nightly"\n')
            package_rust.setup(pin, output)
            install.assert_not_called()
            self.assertFalse(output.exists())
            pin.write_text('[toolchain]\nchannel = "1.95.0"\ncomponents = ["rustfmt", "clippy"]\n'
                           'targets = ["aarch64-apple-darwin", "x86_64-unknown-linux-musl"]\n')
            output.write_text("OTHER=1\n")
            package_rust.setup(pin, output)
            install.assert_called_once_with(["rustup", "toolchain", "install", "1.95.0", "--profile",
                                             "minimal", "--no-self-update"], check=True)
            self.assertEqual(output.read_text(), "OTHER=1\nRUSTUP_TOOLCHAIN=1.95.0\n")
        workflows = ROOT / ".github/workflows"
        prepare = PACKAGE.split("\n  native:")[0]
        full = (workflows / "libraries.yml").read_text()
        self.assertLess(prepare.index("tools/package_rust.py"), prepare.index("Swatinem/rust-cache"))
        self.assertLess(full.index("tools/package_rust.py"), full.index("      - &compiler-key"))
        self.assertEqual(full.count("- *package-rust\n      - *compiler-key"), 2)
        windows = matrix("libraries")
        self.assertLess(windows.index("tools/package_rust.py"), windows.index("id: compiler-key"))
        self.assertIn("unset RUSTUP_TOOLCHAIN", windows)

    def test_compiler_and_toolchain_changes_always_miss(self):
        def key(compiler=b"sha", rust=b"rustc", cargo=b"cargo", profile="packages"):
            with patch.object(pr_host.subprocess, "check_output", side_effect=[compiler, rust, cargo]) as run:
                result = pr_host.compiler_key(profile)
                self.assertTrue(all(call.kwargs["cwd"] == "toolchain" for call in run.call_args_list))
                return result
        self.assertNotEqual(key(), key(profile="desktop"))
        self.assertNotEqual(key(), key(profile="cost"))
        self.assertEqual(len({key(), key(compiler=b"next"), key(rust=b"next"), key(cargo=b"next")}), 4)

        for profile, name, value in [("desktop", "CARGO_PROFILE_DEV_DEBUG", "0"),
                                     ("cost", "KSCRIPT_FAST_TARGET", "x86_64-unknown-linux-musl"),
                                     ("packages", "CARGO_PROFILE_RELEASE_LTO", "off")]:
            with patch.dict(os.environ, clear=True):
                baseline = key(profile=profile)
                os.environ[name] = value
                self.assertEqual(key(profile=profile), baseline)
                os.environ[name] = "different"
                self.assertNotEqual(key(profile=profile), baseline)
        before = key()
        with patch.dict(os.environ, RUSTFLAGS="-C target-cpu=native"):
            self.assertNotEqual(key(), before)

    def test_intel_desktop_key_distinguishes_apple_silicon_builds_and_sdk(self):
        def key(sdk):
            with patch.object(pr_host.subprocess, "check_output", side_effect=[b"sha", b"rustc", b"cargo", b"xcode", sdk]):
                return pr_host.compiler_key("desktop")
        with patch.dict(os.environ, clear=True):
            native = key(b"1")
            os.environ["CARGO_BUILD_TARGET"] = "x86_64-apple-darwin"
            self.assertNotEqual(native, key(b"1"))
            self.assertNotEqual(key(b"1"), key(b"2"))

    def test_every_profile_requires_exactly_its_executables(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "host.tar"
            dest = root / "target/release"
            for name in ("kscript", "kscript-fmt", "kscript-css"):
                path = root / name
                path.write_bytes(b"cli")
                path.chmod(0o755)
                bundle(archive, root)
                if name != "kscript-css":
                    with self.assertRaises(ValueError):
                        pr_host.stage(archive, dest, "packages")
                    self.assertFalse(dest.exists())
            with self.assertRaises(ValueError):
                pr_host.stage(archive, dest, "desktop")
            self.assertFalse(dest.exists())
            pr_host.stage(archive, dest, "cost")
            self.assertEqual({f.name for f in dest.iterdir()}, {"kscript", "kscript-fmt", "kscript-css"})
            self.assertEqual(pr_host.executables("packages", True),
                             {"kscript.exe", "kscript-fmt.exe", "kscript-css.exe"})

    def test_deployed_checks_need_the_full_release_build(self):
        source = PACKAGE
        full = (ROOT / ".github/workflows/libraries.yml").read_text().split("\n  cost:\n")[1].split("\n  versions:")[0]
        self.assertIn("SCURRY_HOST_PROFILE: cost", full)
        self.assertIn("matrix.profile == 'cost' && 'libraries-cost'", source)
        self.assertIn("shared-key: libraries-cost", full)
        self.assertIn("save-if: ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' }}", full)
        self.assertIn("if: steps.install.outputs.installed != 'true'", full)
        for step in ("KSCRIPT_FAST_TARGET: x86_64-unknown-linux-musl", "rustup target add x86_64-unknown-linux-musl",
                     "cargo build --locked --release --features host,mcp,fmt,lsp,debug,ide,fast-build --bins"):
            self.assertIn(step, source)
            self.assertIn(step, full)
        self.assertIn("python3 -B tools/deployed.py", full)

    def test_only_a_complete_executable_host_is_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "kscript"
            binary.write_bytes(b"fixture")
            binary.chmod(0o755)
            archive = root / "test-host.tar"
            dest = root / "target/release"
            bundle(archive, root)
            pr_host.stage(archive, dest, "desktop")
            self.assertEqual((dest / "kscript").read_bytes(), binary.read_bytes())
            self.assertEqual((dest / "kscript").stat().st_mode & 0o777, 0o755)

    def test_windows_bundles_contain_only_executables_for_the_target_platform(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "host.tar"
            for name in ["kscript", "kscript.exe", "kscript-helper.exe", "kscript.pdb", "kscript.dll"]:
                path = root / name
                path.write_bytes(b"fixture")
                path.chmod(0o755)
            bundle(archive, root, host="kscript.exe")
            install(archive, root / "installed", host="kscript.exe")
            self.assertEqual({f.name for f in (root / "installed").iterdir()}, {"kscript.exe", "kscript-helper.exe"})
            with self.assertRaises(ValueError):
                install(archive, root / "wrong", host="kscript")

    @unittest.skipIf(sys.platform == "win32", "POSIX shell stand-in")
    def test_desktop_prebuild_only_builds_the_locked_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            cargo = Path(tmp) / "cargo"
            cargo.write_text('#!/bin/sh\necho "$*"\n')
            cargo.chmod(0o755)
            env = dict(os.environ, RUNNER_OS="Linux", PATH=tmp + ":/usr/bin:/bin")
            output = subprocess.check_output(["bash", ROOT / "tools/test_windows.sh", "linux-arm64", "--build-only"],
                                             cwd=tmp, env=env, text=True)
            self.assertEqual(output.strip(), "build --locked --features host,fast-build,lsp --bin kscript "
                             "--manifest-path toolchain/Cargo.toml")

    def test_bad_final_entry_leaves_no_partial_host_for_cargo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "test-host.tar"
            dest = root / "target/release"
            for name, kind in [("../kscript", tarfile.REGTYPE), ("kscript", tarfile.REGTYPE),
                               ("kscript-link", tarfile.SYMTYPE), ("kscript-link", tarfile.LNKTYPE)]:
                with tarfile.open(archive, "w") as output:
                    for filename, entry_type in [("kscript", tarfile.REGTYPE), (name, kind)]:
                        entry = tarfile.TarInfo(filename)
                        entry.size = 1
                        entry.type = entry_type
                        output.addfile(entry, io.BytesIO(b"x"))
                with self.assertRaises((ValueError, FileExistsError)):
                    pr_host.stage(archive, dest, "desktop")
                self.assertEqual(list(dest.parent.iterdir()), [])

    def test_grouped_preflight_keeps_all_hosts_and_pr_guards(self):
        self.assertCountEqual([(group, runner, platform) for group, runner, platform, _, _ in groups()], [
            ("linux-x64", "ubuntu-24.04", "linux-x64"),
            ("linux-arm64", "ubuntu-24.04-arm", "linux-arm64"),
            ("macos-arm64", "macos-15", "macos-arm64"),
            ("intel", "macos-15-intel", "macos-x64"),
            ("windows-x64", "windows-2022", "windows-x64"),
            ("windows-arm64", "windows-11-arm", "windows-arm64")])
        self.assertCountEqual([(runner, profile) for _, runner, _, profiles, _ in groups() for profile in profiles],
                              [(runner, "desktop") for runner in ("ubuntu-24.04", "ubuntu-24.04-arm", "macos-15",
                                                                  "macos-15-intel", "windows-2022", "windows-11-arm")]
                              + [(runner, "packages") for runner in ("ubuntu-24.04", "macos-15", "windows-2022")]
                              + [("ubuntu-24.04", "cost")])
        self.assertEqual(CALLER.count("uses: ./.github/workflows/prebuild-package.yml"), 6)
        self.assertIn("if: &same-repo github.event.pull_request.head.repo.id == github.event.repository.id", CALLER)
        self.assertEqual(CALLER.count("if: *same-repo"), 5)
        self.assertIn("cancel-in-progress: true", CALLER)
        self.assertIn("github.event_name == 'pull_request' && github.event.pull_request.base.ref == 'main'", PACKAGE)
        self.assertIn("if: *eligible", PACKAGE)
        self.assertEqual(PACKAGE.count("ref: ${{ github.event.pull_request.head.sha }}"), 2)
        self.assertEqual(PACKAGE.count("fail-fast: false"), 2)
        self.assertIn("profile: ${{ fromJSON(inputs.hosts) }}", PACKAGE)
        self.assertIn("role: ${{ fromJSON(inputs.native) }}", PACKAGE)
        self.assertNotIn("needs:", CALLER + PACKAGE)
        self.assertNotIn(": write", CALLER + PACKAGE)

    def test_same_build_flags_and_no_privileged_consumer(self):
        source = PACKAGE
        full = (ROOT / ".github/workflows/libraries.yml").read_text()
        self.assertNotIn(": write", source)
        self.assertIn("github.event.pull_request.head.repo.id == github.event.repository.id", source)
        self.assertIn("ref: ${{ github.event.pull_request.head.sha }}", source)
        package = source.split("      - if: matrix.profile == 'packages'\n")[1].split("\n      - ", 1)[0]
        for step in ("CARGO_PROFILE_RELEASE_LTO:", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS:",
                     "run: cargo build --locked --release --features host,"):
            line, = [s.strip() for s in package.splitlines() if step in s]
            self.assertEqual(full.count(line), 1)
            self.assertEqual(matrix("libraries").count(line), 1)
        self.assertIn("run-name: Scurry PR ${{ github.event.pull_request.number }} at ${{ github.sha }}", CALLER)
        self.assertEqual(full.count("preflight-merged: true"), 1)
        self.assertIn("preflight-merged: true", full.split("      - &reuse-host")[1].split("      - &install-host")[0])
        self.assertNotIn("preflight-merged:", full.split("  host:\n")[0])
        self.assertIn("preflight: save", source)
        self.assertIn("preflight: restore", full)
        self.assertIn("github.ref != 'refs/heads/main' && inputs.compiler == '' && !inputs.stable_editor", full)
        self.assertNotIn("reuse-host", full.split("\n  tag:\n")[1])
        self.assertIn("steps.reuse.outputs.preflight-hit == 'true'", full)
        self.assertEqual(full.count("*reuse-host"), 3)
        for name in ("libraries", "desktop"):
            self.assertEqual(matrix(name).count("preflight-merged: true"), 1)
            self.assertIn("steps.reuse.outputs.preflight-hit == 'true'", matrix(name))
            self.assertIn("inputs.compiler == '' && !inputs.stable_editor && inputs.release_sha == ''", matrix(name))
        self.assertEqual(full.count("*package-build"), 1)
        self.assertEqual(full.count("SCURRY_HOST_PROFILE: desktop"), 1)
        self.assertIn("SCURRY_HOST_PROFILE: desktop", matrix("desktop"))
        self.assertIn("steps.install.outputs.installed == 'true' && '--prebuilt'", matrix("desktop"))
        self.assertIn("if: steps.install.outputs.installed != 'true'\n        run: bash tools/test_windows.sh macos-x64 --build-only", full)
        self.assertIn("*install-host\n      - *host-cache\n      - *package-build", full)


if __name__ == "__main__":
    unittest.main()
