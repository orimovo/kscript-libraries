"""Check local Preflight inputs, archive installation and the queue fallback."""
import hashlib
import io
import json
import os
import subprocess
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import pr_host
import package_rust
from ci_groups import jobs, matrix
from preflight_groups import CALLER, PACKAGE, groups
from scurry_packages import bundle, install


class Hosts(unittest.TestCase):
    def test_closed_queue_push_is_separate_from_branch_wide_pr_cleanup(self):
        workflow = (ROOT / ".github/workflows/cancel-closed.yml").read_text(encoding="utf-8")
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", workflow)
        self.assertIn("!startsWith(github.head_ref, 'mergify/merge-queue/')", workflow)
        self.assertNotIn("event=push", workflow)
        self.assertNotIn("actions/checkout", workflow)
        self.assertIn("pull-requests: read", workflow)
        queue = workflow.split("      - if: >-")[-1]
        for rule in ("github.event.pull_request.draft", "!github.event.pull_request.merged",
                     "github.event.pull_request.user.login == 'mergify[bot]'",
                     "startsWith(github.head_ref, 'mergify/merge-queue/')",
                     "uses: orimovo/scurry/cancel-queue@latest",
                     "workflow: libraries.yml", "dry-run: 'false'"):
            self.assertIn(rule, queue)

    def test_only_merged_preflight_consumers_enable_single_parent(self):
        consumers = 0
        for path in (ROOT / ".github").rglob("*.yml"):
            text = path.read_text(encoding="utf-8")
            for step in text.split("uses: orimovo/scurry@latest")[1:]:
                inputs = step.split("\n      - ")[0]
                self.assertEqual("preflight-single-parent: true" in inputs,
                                 "preflight-merged:" in inputs, path)
                consumers += "preflight-single-parent: true" in inputs
        self.assertGreater(consumers, 0)

    def test_mac_workers_share_only_the_pinned_tool_archive(self):
        workflow = (ROOT / ".github/workflows/ci-mac-package-shards.yml").read_text(encoding="utf-8")
        self.assertEqual(workflow.count("path: target/pinned-kscript/*.zip"), 2)
        self.assertIn("hashFiles('tools/kscript_tool.sh')", workflow)
        self.assertIn("github.event_name == 'push' && github.ref == 'refs/heads/main'", workflow)
        self.assertIn("steps.pinned-tool.outputs.cache-primary-key", workflow)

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

    def test_external_compiler_inputs_are_for_binaries_only(self):
        def key(*paths):
            listing = b"100644 blob aa\tsrc/main.rs\0" + b"".join(
                b"100644 blob bb\t" + path + b"\0" for path in paths)
            with patch.object(pr_host.subprocess, "check_output", return_value=listing):
                return pr_host.compiler_inputs()
        self.assertEqual(key(), key(b"tests/it.rs", b".github/workflows/ci.yml",
                                    b"tools/test.py", b"progress/day.md", b"site/index.html"))
        for path in (b"build.rs", b"src/lib.rs", b"Cargo.lock", b".cargo/config.toml",
                     b"docs/language.md", b"examples/main.kscript", b"tools.rs", b"new/file"):
            self.assertNotEqual(key(), key(path), path)
        for mode in (b"120000", b"160000"):
            with patch.object(pr_host.subprocess, "check_output",
                              side_effect=[mode + b" blob cc\tsrc/link\0", b"full-commit"]):
                self.assertEqual(pr_host.compiler_inputs(), b"full-commit")

    def test_catalogue_pin_only_reuses_a_reviewed_runtime_only_build(self):
        recipe = [b"100644 blob aa\tCargo.toml", b"100644 blob bb\tbuild.rs",
                  b"100644 blob cc\tsrc/docs.rs"]
        sources = b"HEAD:src/docs.rs\0"

        def key(pin, extra=(), scan=sources, mode=b"100644"):
            entry = mode + b" blob " + pin + b"\tcatalogue.json" if pin else b""
            listing = b"\0".join([*recipe, *extra, entry, b""])
            with patch.object(pr_host.subprocess, "check_output", side_effect=[listing, scan]):
                return pr_host.compiler_inputs()

        reviewed = hashlib.sha256(b"\0".join(recipe)).hexdigest()
        with patch.object(pr_host, "PIN_RECIPES", {"unrelated", reviewed}):
            self.assertEqual(key(b"01"), key(b"02"))
            self.assertNotEqual(key(b"01"), key(b""))
            self.assertNotEqual(key(b"01", mode=b"100755"), key(b"02", mode=b"100755"))
            for path in (b"nested/catalogue.json", b"catalogue.json.old", b"docs/guide.md",
                         b"src/other.rs", b"new/input"):
                self.assertNotEqual(key(b"01"), key(b"01", [b"100644 blob dd\t" + path]))
            for path in (b"Cargo.lock", b".cargo/config.toml", b"image/Cargo.toml",
                         b"meter/build.rs", b"src/template_delta.rs", b"src/standalone.in"):
                changed = [b"100644 blob dd\t" + path]
                self.assertNotEqual(key(b"01", changed), key(b"02", changed))
            for scan in (sources + b"HEAD:src/other.rs\0", OSError(), subprocess.CalledProcessError(2, "git")):
                changed = [b"100644 blob dd\tsrc/other.rs"]
                self.assertNotEqual(key(b"01", changed, scan), key(b"02", changed, scan))

    def test_only_plain_root_planning_notes_can_change_under_a_reviewed_build(self):
        recipe = [b"100644 blob aa\tCargo.toml", b"100644 blob bb\tbuild.rs", b"100644 blob cc\tsrc/docs.rs"]
        reviewed = hashlib.sha256(b"\0".join(recipe)).hexdigest()
        sources = b"HEAD:src/docs.rs\0"

        def key(path, blob=b"01", mode=b"100644", scan=sources):
            extra = [b"100644 blob 00\tcatalogue.json", b"100644 blob ff\tsrc/extra.rs"]
            if blob:
                extra.append(mode + b" blob " + blob + b"\t" + path)
            listing = b"\0".join([*recipe, *extra, b""])
            with patch.object(pr_host.subprocess, "check_output", side_effect=[listing, scan]):
                return pr_host.compiler_inputs()

        notes = (b"PROGRESS.md", b"SCRATCHPAD.md", b"SUGGESTIONS.md")
        for path in notes:
            self.assertNotEqual(key(path), key(path, b"02"), path)
        with patch.object(pr_host, "PIN_RECIPES", {reviewed}):
            for path in notes:
                self.assertEqual(key(path), key(path, b"02"), path)
                self.assertNotEqual(key(path), key(path, b""), path)
                self.assertNotEqual(key(path), key(path, mode=b"100755"), path)
                self.assertNotEqual(key(path, mode=b"100755"), key(path, b"02", mode=b"100755"))
                for scan in (sources + b"HEAD:src/extra.rs\0", OSError(), subprocess.TimeoutExpired("git", 10)):
                    self.assertNotEqual(key(path, scan=scan), key(path, b"02", scan=scan))
            for path in (b"docs/PROGRESS.md", b"README.md", b"progress.md", b"SCRATCHPAD.md.old", b"AGENTS.md"):
                self.assertNotEqual(key(path), key(path, b"02"), path)

    def test_compiler_and_toolchain_changes_always_miss(self):
        def key(compiler=b"sha", rust=b"rustc", cargo=b"cargo", profile="packages"):
            with patch.object(pr_host.subprocess, "check_output", side_effect=[compiler, rust, cargo]) as run:
                result = pr_host.compiler_key(profile)
                self.assertTrue(all(call.kwargs["cwd"] == "toolchain" for call in run.call_args_list))
                return result
        with patch.dict(os.environ, clear=True):
            before = key()
            os.environ["KSCRIPT_CATALOGUE_PUBLIC_KEY"] = "fixture"
            self.assertNotEqual(before, key())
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

    def test_cost_cache_distinguishes_compiler_and_runner_image(self):
        with patch.dict(os.environ, ImageVersion="v1", RUNNER_OS="Linux", RUNNER_ARCH="X64"), \
                patch.object(pr_host, "compiler_key", return_value="cost-inputs") as key:
            first = pr_host.host_name("cost", ROOT)
            key.assert_called_once_with("cost")
            key.return_value = "different-compiler"
            self.assertNotEqual(first, pr_host.host_name("cost", ROOT))
            key.return_value = "cost-inputs"
            os.environ["ImageVersion"] = "v2"
            self.assertNotEqual(first, pr_host.host_name("cost", ROOT))

    def test_main_test_hosts_bind_profile_platform_sdk_and_recipe(self):
        with patch.dict(os.environ, ImageVersion="v1", RUNNER_OS="Linux", RUNNER_ARCH="X64", clear=True), \
                patch.object(pr_host, "compiler_key", return_value="same-compiler"):
            package = pr_host.host_name("packages", ROOT)
            desktop = pr_host.host_name("desktop", ROOT)
            self.assertNotEqual(package, desktop)
            with patch.object(pr_host.subprocess, "check_output", return_value=b".cargo/config.toml changed"):
                self.assertNotEqual(desktop, pr_host.host_name("desktop", ROOT))
            os.environ["RUNNER_ARCH"] = "ARM64"
            self.assertNotEqual(desktop, pr_host.host_name("desktop", ROOT))
            with self.assertRaises(KeyError):
                pr_host.host_name("packages", ROOT)
            os.environ["RUNNER_OS"] = "macOS"
            with patch.object(pr_host.subprocess, "check_output", side_effect=["Xcode", "1", b"", "Xcode", "2", b""]):
                self.assertNotEqual(pr_host.host_name("desktop", ROOT), pr_host.host_name("desktop", ROOT))
            self.assertEqual(pr_host.producer("desktop"), "desktop / applications (macos-15, macos-arm64)")
            os.environ["CARGO_BUILD_TARGET"] = "x86_64-apple-darwin"
            self.assertEqual(pr_host.producer("desktop"), "desktop-intel-host")

    def test_main_test_hosts_are_local_and_precede_consumer_tests(self):
        full = (ROOT / ".github/workflows/libraries.yml").read_text()
        desktop = matrix("desktop").split("      - id: compiler-key")[1]
        for block in (full.split("  host:\n")[1].split("  desktop:\n")[0], desktop):
            self.assertIn("github.event_name == 'push' && github.ref == 'refs/heads/main' && "
                          "steps.local-host.outcome == 'success'", " ".join(block.split()))
            self.assertIn("name: Build the host", block)
            self.assertIn("name: Save locally compiled test host", block)
            self.assertLess(block.index("pr_host.py restore-host"), block.index("name: Build the host"))
        self.assertLess(desktop.index("save-test-host"), desktop.index("wait-artifacts"))
        self.assertNotIn("save-test-host", full.split("\n  tag:\n")[1])
        self.assertEqual(CALLER.count("permissions: *host-permissions"), 5)
        self.assertIn("permissions: &host-permissions\n      contents: read\n      actions: read", CALLER)
        self.assertNotIn("actions: read", PACKAGE.split("\n  native:\n")[1])
        for profile in ("desktop", "packages", "cost"):
            self.assertIn(f"matrix.profile == '{profile}' && steps.saved-host.outputs.installed != 'true'", PACKAGE)

    def test_cost_cache_requires_a_successful_hosted_main_push_and_upload_receipt(self):
        origin = dict(head_branch="main", id=12, repository_id=1, head_repository_id=1, head_sha="commit")
        artifact = dict(name="bundle", expired=False, id=40, workflow_run=origin, size_in_bytes=500)
        run = dict(head_sha="commit", id=12, event="push", head_branch="main", status="completed",
                   conclusion="success", path=".github/workflows/libraries.yml", run_attempt=1,
                   repository={"id": 1}, head_repository={"id": 1})
        job = dict(id=90, name="cost", run_id=12, run_attempt=1, head_sha="commit", conclusion="success",
                   runner_group_id=0, runner_group_name="GitHub Actions")
        job["steps"] = [dict(name=name, conclusion="success") for name in
                        ("Build kscript as it is released", "Upload locally compiled cost host",
                         "Record cost host receipt")]
        pages = {"artifacts?name=bundle&per_page=10": {"artifacts": [artifact]}, "runs/12": run,
                 "runs/12/attempts/1/jobs?per_page=100": {"jobs": [job], "total_count": 1}}
        def get(endpoint):
            if endpoint == "jobs/90/logs":
                return b"2026-12-28T12:00:00.000Z Stored bundle artifact 40\n"
            return json.dumps(pages[endpoint])
        self.assertEqual(pr_host.host_artifact("bundle", 1, "cost", get), artifact)
        # Publication may fail after an otherwise valid upload. That newer
        # artifact must neither be consumed nor hide an older green main build.
        newer = dict(artifact, id=50, workflow_run=dict(origin, id=14))
        pages["runs/14"] = dict(run, id=14, conclusion="failure")
        items = pages["artifacts?name=bundle&per_page=10"]["artifacts"]
        items.insert(0, newer)
        self.assertEqual(pr_host.host_artifact("bundle", 1, "cost", get), artifact)
        items.pop(0)
        for target, field, invalid in [
                (origin, "head_repository_id", 2), (run, "event", "pull_request"),
                (run, "head_branch", "feature"), (run, "head_sha", "other"),
                (run, "conclusion", "failure"), (run, "path", ".github/workflows/other.yml"),
                (job["steps"][1], "conclusion", "skipped"), (job, "runner_group_id", 1), (job, "run_attempt", 2), (job, "conclusion", "failure"),
                (artifact, "id", 4), (artifact, "size_in_bytes", pr_host.MAX_SIZE + 1)]:
            with self.subTest(field=field), patch.dict(target, {field: invalid}), self.assertRaises(ValueError):
                pr_host.host_artifact("bundle", 1, "cost", get)

        steps = [dict(name=name, conclusion="success")
                 for name in ("Build the host", "Save locally compiled test host")]
        with patch.dict(os.environ, RUNNER_OS="Linux", RUNNER_ARCH="X64"), patch.dict(job, name="host", steps=steps):
            self.assertEqual(pr_host.host_artifact("bundle", 1, "packages", get), artifact)
            with self.assertRaises(ValueError):
                pr_host.host_artifact("bundle", 1, "desktop", get)
            with patch.dict(steps[0], conclusion="skipped"), self.assertRaises(ValueError):
                pr_host.host_artifact("bundle", 1, "packages", get)

    def test_cost_archive_rejects_wrong_digest_or_unexpected_member_before_install(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in pr_host.executables("cost"):
                executable = root / name
                executable.write_bytes(b"fixture")
                executable.chmod(0o755)
            bundle(root / "host.tar", root)
            path, dest = root / "cost.zip", root / "dest"
            for member in ("../cost-host.tar", "cost-host.tar"):
                with zipfile.ZipFile(path, "w") as output:
                    output.write(root / "host.tar", member)
                item = dict(size_in_bytes=path.stat().st_size, digest="wrong")
                with self.assertRaises(ValueError):
                    pr_host.unpack_host(path, item, dest, "cost")
                item["digest"] = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
                if member.startswith(".."):
                    with self.assertRaises(ValueError):
                        pr_host.unpack_host(path, item, dest, "cost")
                    self.assertFalse(dest.exists())
            pr_host.unpack_host(path, item, dest, "cost")
            self.assertEqual({f.name for f in dest.iterdir()}, pr_host.executables("cost"))

    def test_desktop_bundle_cannot_replace_a_package_host(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            exe = root / "kscript"
            exe.write_bytes(b"test desktop CLI")
            exe.chmod(0o755)
            bundle(root / "desktop-host.tar", root)
            path = root / "host.zip"
            with zipfile.ZipFile(path, "w") as output:
                output.write(root / "desktop-host.tar", "desktop-host.tar")
            item = dict(size_in_bytes=path.stat().st_size, digest="sha256:" + hashlib.sha256(path.read_bytes()).hexdigest())
            destination = root / "installed"
            with self.assertRaises(ValueError):
                pr_host.unpack_host(path, item, destination, "packages")
            self.assertFalse(destination.exists())
            pr_host.unpack_host(path, item, destination, "desktop")
            self.assertEqual((destination / "kscript").read_bytes(), exe.read_bytes())

    def test_malformed_cost_download_falls_back_without_partial_install(self):
        data = b"not a zip file"
        item = dict(id=42, size_in_bytes=len(data), digest="sha256:" + hashlib.sha256(data).hexdigest())
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, GITHUB_REPOSITORY_ID="1"), \
                patch.object(pr_host, "host_name", return_value="key"), \
                patch.object(pr_host, "host_artifact", return_value=item), \
                patch.object(pr_host, "request", side_effect=lambda url, stream: stream.write(data)), \
                patch("sys.stdout", new_callable=io.StringIO) as output, \
                patch("sys.stderr", new_callable=io.StringIO) as error:
            destination = Path(folder, "release")
            pr_host.restore_host(destination, "cost")
            self.assertFalse(destination.exists())
            self.assertEqual(output.getvalue(), "")
            self.assertIn("Building locally", error.getvalue())

    def test_only_local_main_release_builds_seed_cost_cache(self):
        cost = (ROOT / ".github/workflows/libraries.yml").read_text().split("\n  cost:\n")[1].split("\n  ci-ok:")[0]
        self.assertIn("COST_CACHE_MAIN: ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' }}", cost)
        self.assertIn("if: env.COST_CACHE_MAIN == 'true' && steps.local-cost.outcome == 'success'", cost)
        self.assertIn("steps.install.outputs.installed != 'true' && steps.saved-cost.outputs.installed != 'true'", cost)
        self.assertLess(cost.index("cost-export"), cost.index("tools/deployed.py"))
        self.assertEqual(CALLER.count("actions: read"), 1)
        self.assertLess(PACKAGE.index("restore-host"), PACKAGE.index("Swatinem/rust-cache"))
        self.assertIn("matrix.profile == 'cost' && steps.saved-host.outputs.installed != 'true'", PACKAGE)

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

    def test_exchange_is_a_read_only_cost_fallback(self):
        action = (ROOT / ".github/actions/language-cost/action.yml").read_text()
        self.assertIn("source: orimovo/kscript-lang/.github/workflows/competition.yml@", action)
        self.assertIn("source-job: growth", action)
        self.assertIn("steps.exchange.outputs.hit == 'true'", action)
        self.assertNotIn("secrets.", action)
        cost = (ROOT / ".github/workflows/libraries.yml").read_text().split("\n  cost:\n")[1].split("\n  ci-ok:")[0]
        for job in (PACKAGE, cost):
            self.assertLess(job.index("tools/pr_host.py restore-"), job.index("uses: ./.github/actions/language-cost"))
            self.assertLess(job.index("uses: ./.github/actions/language-cost"), job.index("rustup target add x86_64-unknown-linux-musl"))
            self.assertIn("steps.language-cost.outputs.installed != 'true'", job)
            self.assertIn("cargo build --locked --release --features host,mcp,fmt,lsp,debug,ide,fast-build --bins", job)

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
        self.assertEqual(CALLER.count("if: *same-repo"), 6)
        self.assertIn("cancel-in-progress: true", CALLER)
        self.assertIn("github.event_name == 'pull_request' && github.event.pull_request.base.ref == 'main'", PACKAGE)
        self.assertIn("if: *eligible", PACKAGE)
        self.assertEqual(PACKAGE.count("ref: ${{ github.event.pull_request.head.sha }}"), 2)
        self.assertEqual(PACKAGE.count("fail-fast: false"), 2)
        self.assertIn("profile: ${{ fromJSON(inputs.hosts) }}", PACKAGE)
        self.assertIn("role: ${{ fromJSON(inputs.native) }}", PACKAGE)
        self.assertNotIn("needs:", PACKAGE)
        self.assertNotIn(": write", CALLER + PACKAGE)

    def test_one_verified_compiler_per_preflight_even_when_main_moves(self):
        discover, *groups = CALLER.split("\n  package-")
        self.assertIn("if: &same-repo", discover)
        self.assertIn("ref: ${{ github.event.pull_request.head.sha }}", discover)
        self.assertIn("fetch-depth: 0", discover)
        self.assertIn("persist-credentials: false", discover)
        self.assertEqual(CALLER.count("tools/compilers.py gate"), 1)
        self.assertIn("compiler_pin: ${{ steps.pin.outputs.artifact-id }}", discover)
        self.assertIn("uses: ./.github/actions/share-compiler", discover)
        self.assertIn("sha: ${{ steps.compiler.outputs.sha }}", discover)
        for group in groups:
            self.assertEqual(group.count("needs:"), 1)
            self.assertIn("needs: discover", group)
            self.assertIn("compiler_pin: ${{ needs.discover.outputs.compiler_pin }}", group)
        host, native = PACKAGE.split("\n  native:\n")
        self.assertNotIn("tools/compilers.py gate", PACKAGE)
        self.assertNotIn("compiler_pin", native)
        self.assertNotIn("repository: orimovo/kscript-lang", PACKAGE)
        self.assertIn("uses: ./.github/actions/compiler-pin", host)
        self.assertIn("artifact-id: ${{ inputs.compiler_pin }}", host)
        check = host.index("tools/compilers.py checkout")
        self.assertLess(host.index("artifact-id:"), check)
        self.assertLess(check, host.index("tools/pr_host.py restore-host"))
        self.assertLess(check, host.index("cargo build --locked"))

    def test_same_build_flags_and_no_privileged_consumer(self):
        source = PACKAGE
        full = (ROOT / ".github/workflows/libraries.yml").read_text()
        self.assertNotIn(": write", source)
        self.assertIn("github.event.pull_request.head.repo.id == github.event.repository.id", source)
        self.assertIn("ref: ${{ github.event.pull_request.head.sha }}", source)
        package = source.split("      - if: matrix.profile == 'packages' && steps.saved-host.outputs.installed != 'true'\n")[1].split("\n      - ", 1)[0]
        for step in ("CARGO_PROFILE_RELEASE_LTO:", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS:",
                     "run: cargo build --locked --release --features host,"):
            line, = [s.strip() for s in package.splitlines() if step in s]
            self.assertEqual(full.count(line), 1)
            self.assertEqual(matrix("libraries").count(line), 1)
        self.assertIn("run-name: Scurry PR ${{ github.event.pull_request.number }} at ${{ github.sha }}", CALLER)
        # Only the test host and the two isolated harness lookups may
        # consume a merged PR. Aliases are checked in test_pr_native.py.
        self.assertEqual({name for name, job in jobs(full).items() if "preflight-merged:" in job},
                         {"host", "companion-linux", "desktop-intel-host"})
        self.assertEqual(full.count("preflight-merged:"), 3)
        self.assertIn("preflight-merged: true", full.split("      - &reuse-host")[1].split("      - &install-host")[0])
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
        build = "if: steps.install.outputs.installed != 'true' && steps.saved-host.outputs.installed != 'true'\n        run: bash tools/test_windows.sh"
        self.assertIn(build, matrix("desktop"))
        self.assertIn('bash tools/test_windows.sh "$PLATFORM" --prebuilt', matrix("desktop"))
        self.assertIn(build + " macos-x64 --build-only", full)
        self.assertIn("*install-host\n      - *saved-host\n      - *host-cache\n      - *package-build\n      - *save-test-host", full)


if __name__ == "__main__":
    unittest.main()
