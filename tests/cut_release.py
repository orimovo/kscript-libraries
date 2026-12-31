"""Test the release preview offline and how Cut release hands over to the publisher."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from cut_release import markdown, plan
from ci_groups import GROUPS, called, jobs as workflow_jobs, matrix


def service_build_action():
    """What the branch service tests build their programs with, or restore."""
    return (ROOT / ".github/actions/service-binaries/action.yml").read_text()


class Preview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        self.git("init")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid",
                        "-c", "tag.gpgSign=false", "-c", "commit.gpgSign=false",
                        *args], check=True, capture_output=True)

    def save(self, slug, version, **extra):
        package = self.root / f"libraries/kscript-{slug}"
        package.mkdir(parents=True, exist_ok=True)
        (package / "kscript.json").write_text(json.dumps(
            dict(name=f"kscript/{slug}", kind="library", version=version, **extra)))
        self.git("add", "-A")
        self.git("commit", "-m", f"{slug} {version}")

    def test_reports_changes_since_the_newest_catalogue(self):
        self.save("math", "1.0.0")
        self.git("tag", "math/v1.0.0")
        self.git("tag", "catalog/9.1")
        self.save("new", "1.0.0", kscript=">=9.0.0")
        self.git("tag", "catalog/10.1")
        self.save("math", "1.1.0")
        result = plan(self.root, "1.0.0")
        self.assertEqual(result["previous"], "catalog/10.1")
        self.assertEqual(len(result["commits"]), 1)
        self.assertEqual(result["tags"], ["math/v1.1.0", "new/v1.0.0"])
        self.assertEqual(result["excluded"], {"new": ">=9.0.0"})
        self.assertEqual((result["channel"], result["packages"]), ("stable", 1))
        self.assertIn(result["sha"], markdown(result))

    def test_commit_subjects_stay_in_their_block(self):
        self.save("math", "1.0.0")
        self.git("tag", "catalog/1.1")
        self.git("commit", "--allow-empty", "--cleanup=verbatim", "-m", "a\r```\r# forged")
        lines = markdown(plan(self.root, "1.0.0")).splitlines()
        self.assertEqual([line for line in lines if "forged" in line or "```" in line],
                         [line for line in lines if line.startswith("    ") and ("forged" in line or "```" in line)])

    def test_prerelease_and_first_catalogue(self):
        self.save("math", "1.0.0-rc.1")
        result = plan(self.root, "1.0.0")
        self.assertIsNone(result["previous"])
        self.assertEqual(result["channel"], "prerelease")

    def test_refuses_changed_published_version(self):
        self.save("math", "1.0.0")
        self.git("tag", "math/v1.0.0")
        (self.root / "libraries/kscript-math/helper.kscript").write_text("echo 1")
        self.save("math", "1.0.0")
        with self.assertRaises(ValueError):
            plan(self.root, "1.0.0")


class Workflow(unittest.TestCase):
    def test_hands_over_to_the_only_publisher(self):
        cut = (ROOT / ".github/workflows/cut-release.yml").read_text()
        preview, release = cut.split("\n  release:\n")
        self.assertIn("default: true", preview)
        self.assertNotIn(": write", preview)
        self.assertIn("!inputs.dry-run", release)
        self.assertIn('-f release_sha="$GITHUB_SHA"', release)
        self.assertNotIn("contents: write", release)
        self.assertNotIn("secrets.", cut)
        self.assertNotIn("environment:", cut)

    def test_publisher_checks_the_requested_commit(self):
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        self.assertIn('"$RELEASE_SHA" != "$GITHUB_SHA"', workflow)
        tag = workflow.split("\n  tag:\n")[1].split("\n  publish:\n")[0]
        self.assertIn("needs: [libraries, mac-packages, compiler-tests, linux-packages, services, cost, host, desktop, desktop-intel-window, desktop-intel-host, desktop-intel-tests, desktop-intel, programs, versions, companion-linux, typed-servers, companions, works-with, lists, signer-pin]", tag)
        self.assertIn("inputs.release_sha == github.sha", tag)
        self.assertIn("github.ref == 'refs/heads/main'", tag)

    def test_matrix_calls_keep_inputs_permissions_and_independent_failures(self):
        full = workflow_jobs((ROOT / ".github/workflows/libraries.yml").read_text())
        self.assertEqual({k for k, v in full.items() if "\n    uses: ./.github/workflows/" in "\n" + v}, set(GROUPS))
        sources = {"signed_source": "needs.discover.outputs.signed_source",
                   "host_sha": "needs.discover.outputs.compiler",
                   "packages": "needs.discover.outputs.packages", "compiler_pin": "needs.discover.outputs.compiler_pin",
                   "compiler_version": "needs.discover.outputs.version", "compiler": "inputs.compiler || ''",
                   "stable_editor": "inputs.stable_editor || false", "release_sha": "inputs.release_sha || ''"}
        for name in GROUPS:
            with self.subTest(name):
                caller, child, worker = full[name], called(name), matrix(name)
                expected = set(re.findall(r"inputs[.](\w+)", worker))
                definitions = child.split("\npermissions:")[0]
                self.assertEqual(set(re.findall(r"^      (\w+):$", definitions, re.M)), expected)
                self.assertEqual(dict(re.findall(r"^      (\w+): (.+)$", caller.split("    with:\n")[1], re.M)),
                                 {k: "${{ " + sources[k] + " }}" for k in expected})
                self.assertIn("fail-fast: false", worker)
                self.assertEqual(definitions.count("required: true"), len(expected - {"signed_source"}))
                if name in ("desktop", "companions"):
                    self.assertIn("signed_source", expected)
                    self.assertIn("signed_source:\n        type: string\n        required: false\n        default: '{}'", definitions)
                else:
                    self.assertNotIn("signed_source", expected)
                self.assertNotIn("persist-credentials: true", worker)
                self.assertEqual(worker.count("actions/checkout@"), worker.count("persist-credentials: false"))
                self.assertNotIn("compiler_sha", caller + child)
                if name not in ("build", "companions"):
                    self.assertEqual(worker.count("inputs.compiler_pin"), 1)
                    fetch, rest = worker.split("artifact-id: ${{ inputs.compiler_pin }}")
                    self.assertIn("- uses: ./.github/actions/compiler-pin", fetch)
                    verify, after = rest.split("tools/compilers.py checkout\n")
                    self.assertIn("GH_TOKEN: ${{ github.token }}", verify)
                    self.assertNotIn("inputs.", verify.replace("HOST_SHA: ${{ inputs.host_sha }}", ""))
                    self.assertNotIn("actions/checkout@", after)
                    self.assertNotIn("repository: orimovo/kscript-lang", worker)
                    if "host_sha" in expected:
                        self.assertIn("HOST_SHA: ${{ inputs.host_sha }}", verify)
                        self.assertEqual(worker.count("inputs.host_sha"), 3)
                        self.assertEqual(after.count("host-linux-x64-${{ inputs.host_sha }}"), 2)
                self.assertNotRegex(worker, r"(?m)^    if:")
                self.assertEqual(re.findall(r"(?m)^    needs: (.+)$", worker),
                                 ["windows-host"] if name == "libraries" else [])
                self.assertNotIn("secrets:", caller + child)
                for forbidden in (": write", "continue-on-error", "!cancelled()", "CARRY_ON", "environment:"):
                    self.assertNotIn(forbidden, caller + child)
                if name == "build":
                    self.assertIn("if: needs.discover.outputs.packages != '[]'", caller)
                    self.assertIn("library: ${{ fromJSON(inputs.packages) }}", worker)
                else:
                    self.assertNotIn("    if:", caller)
                self.assertEqual(re.findall(r"(?m)^    needs: (.+)$", caller), ["discover"])
        self.assertCountEqual(re.findall(r"os: ([^,]+), platform: ([^ ]+) }", matrix("desktop")), [
            ("ubuntu-24.04", "linux-x64"), ("ubuntu-24.04-arm", "linux-arm64"),
            ("macos-15", "macos-arm64"), ("windows-2022", "windows-x64"), ("windows-11-arm", "windows-arm64")])

    def test_windows_workers_share_one_checked_host_in_this_run(self):
        workflow = yaml.safe_load(called("libraries"))
        producer = workflow["jobs"]["windows-host"]
        worker = workflow["jobs"]["windows-packages"]
        self.assertEqual(producer["runs-on"], "windows-2022")
        self.assertNotIn("strategy", producer)
        self.assertEqual(worker["needs"], "windows-host")
        self.assertEqual(producer["steps"][:3], worker["steps"][:3])
        self.assertEqual(sum("cargo build --locked" in step.get("run", "") for step in producer["steps"]), 1)
        self.assertNotIn("cargo build", json.dumps(worker))
        self.assertIn("tools/pr_host.py bundle", producer["steps"][-2]["run"])
        upload = producer["steps"][-1]
        self.assertEqual(upload["with"]["path"], "test-host.tar")
        self.assertEqual(upload["with"]["if-no-files-found"], "error")
        self.assertEqual(producer["outputs"]["host_id"], "${{ steps.upload.outputs.artifact-id }}")
        download, = [step for step in worker["steps"] if "artifact-ids" in step.get("with", {})]
        self.assertEqual(download["with"]["artifact-ids"], "${{ needs.windows-host.outputs.host_id }}")
        self.assertEqual(download["with"]["digest-mismatch"], "error")
        install = worker["steps"][worker["steps"].index(download) + 1]
        self.assertIn("tools/pr_host.py install", install["run"])
        self.assertIn("tools/test_packages.sh", worker["steps"][-1]["run"])

    def test_compiler_pin_is_only_fetched_by_one_immutable_id_in_this_run(self):
        discover = workflow_jobs((ROOT / ".github/workflows/libraries.yml").read_text())["discover"]
        self.assertIn("compiler_pin: ${{ steps.pin.outputs.artifact-id }}", discover)
        self.assertIn("uses: ./.github/actions/share-compiler", discover)
        self.assertIn("sha: ${{ steps.compiler.outputs.sha }}", discover)
        share = (ROOT / ".github/actions/share-compiler/action.yml").read_text()
        self.assertIn("value: ${{ steps.upload.outputs.artifact-id }}", share)
        self.assertIn("PIN: ${{ inputs.sha }}", share)
        self.assertIn('printf \'%s\' "$PIN" > "$RUNNER_TEMP/compiler.sha"', share)
        self.assertIn("- id: upload\n      uses: actions/upload-artifact@", share)
        self.assertIn("git pack-objects --revs --stdout > ../compiler.pack", share)
        self.assertIn("path: |\n          ${{ runner.temp }}/compiler.sha\n          ${{ runner.temp }}/compiler.pack", share)
        self.assertIn("retention-days: 1", share)
        self.assertNotIn("overwrite:", share)
        action = (ROOT / ".github/actions/compiler-pin/action.yml").read_text()
        guard, download = action.split("    - uses: actions/download-artifact@")
        self.assertIn("PIN_ID: ${{ inputs.artifact-id }}", guard)
        script = textwrap.dedent(guard.split("      run: |\n")[1])
        with tempfile.TemporaryDirectory() as folder:
            for candidate in ("", "0", "-1", "123,456", "1\n2", "01", "9" * 16, "12345678900"):
                result = subprocess.run(["bash", "-e", "-c", script],
                                        env=dict(os.environ, PIN_ID=candidate, RUNNER_TEMP=folder))
                self.assertEqual(result.returncode == 0, candidate == "12345678900")
            self.assertTrue((Path(folder) / "compiler-pin").is_dir())
        self.assertIn("artifact-ids: ${{ inputs.artifact-id }}", download)
        self.assertIn("digest-mismatch: error", download)
        self.assertIn("path: ${{ runner.temp }}/compiler-pin", download)
        self.assertNotRegex(download, r"(?m)^ +(?:name|pattern|github-token|repository|run-id|if|continue-on-error):")

    def test_branch_calls_keep_the_compiler_and_failure_policy(self):
        branch = workflow_jobs((ROOT / ".github/workflows/branch.yml").read_text())
        for name in ("desktop", "services"):
            self.assertIn("needs: start", branch[name])
            self.assertIn("if: needs.start.outputs.run == 'true'", branch[name])
            self.assertIn("compiler: ${{ needs.start.outputs.compiler }}", branch[name])
            self.assertIn("carry_on: ${{ inputs.carry_on || false }}", branch[name])
            self.assertIn("ref: ${{ inputs.compiler }}", called(name, branch=True))

    def test_a_branch_run_tests_what_the_required_run_tests_on_linux(self):
        required, branch = ((ROOT / f".github/workflows/{name}.yml").read_text() for name in ("libraries", "branch"))
        jobs = {name: set(re.findall(r"(?m)^  ([\w-]+):$", text.split("\njobs:\n", 1)[1]))
                for name, text in (("required", required), ("branch", branch))}
        # The branch run builds the catalogue inside its libraries job. It leaves
        # out other systems, costs and the release itself. Add a new
        # job to branch.yml or, when it does not belong there, to this list.
        self.assertEqual(jobs["required"] - jobs["branch"], {
            "discover", "build", "catalog", "works-with", "lists", "programs", "versions", "companions", "cost",
            "mac-package-host", "mac-package-shards", "mac-packages",
            "service-shards", "service-relay", "relay-clock",
            # branch.yml runs these in the first part of its services job.
            "typed-servers",
            "desktop-intel", "desktop-intel-window", "desktop-intel-host", "desktop-intel-tests",
            "host", "ci-ok", "tag", "publish", "companion-linux-build", "compiler-tests", "linux-packages",
            # quick.yml runs signer-pin on each pull request.
            "signer-pin"})
        for job in ("libraries", "services", "desktop"):
            # The service tests run the host that `host` builds for them.
            names = [job] + {"services": ["host"], "libraries": ["compiler-tests", "linux-packages"]}.get(job, [])
            bodies = [matrix(name) if name in GROUPS else workflow_jobs(required)[name] for name in names]
            section = " - ".join(" ".join(re.sub(r"(?m)^ *#.*$", "", body).split()) for body in bodies)
            branch_checks = called(job, branch=True) if job in ("services", "desktop") else branch
            if job == "services":
                self.assertIn("uses: ./.github/actions/service-binaries", branch_checks)
                branch_checks += service_build_action()
            # Branch tests always build their own host before the same desktop suite.
            section = section.replace(" ${{ steps.install.outputs.installed == 'true' && '--prebuilt' || '' }}", "")
            # The split workers perform the same build and tests as the single
            # branch command, which invokes build_host without --prebuilt.
            if job == "desktop":
                command = 'bash tools/test_windows.sh "$PLATFORM"'
                for mode in ("--build-only", "--prepare", "--prebuilt --prepared"):
                    self.assertEqual(section.count(command + " " + mode), 1)
                    section = section.replace(command + " " + mode, command)
                # On Linux the worker runs both checks before waiting. Other
                # workers split Clippy from the tests around the same wait.
                command = 'bash tools/window_program.sh "$PLATFORM"'
                for mode in ("--check-only", "--lint-only", "--test-only) &", "--build-only"):
                    split = command + " " + mode
                    self.assertEqual(section.count(split), 1)
                    section = section.replace(split, command if mode == "--build-only" else "")
            commands = set(re.findall(r"(?:cargo (?:test|build|clippy)|bash tools/\w+\.sh) .*?(?= - | \(| \w+: | \|\| |$)", section))
            # The Windows shards run on no other system.
            commands = {c for c in commands if not c.startswith("bash tools/kscript_tool.sh windows_packages ")}
            if job == "services":
                from scurry_services import COMMAND
                commands.add(" ".join(COMMAND))
            self.assertGreaterEqual(len(commands), 2, job)
            for command in commands:
                command = command.replace("target/native/kscript-services-linux-x64", "target/native/release/kscript-services")
                if command.startswith("bash tools/browser_worker.sh run "):
                    # Branch tests exercise both runtimes in one process.
                    command = command.removesuffix(' --runtime "$RUNTIME"')
                self.assertTrue(command in " ".join(branch_checks.split()), f"{command}: not in branch.yml")
        self.assertIn("bash tools/companions.sh", branch)
        # Without the server the typed models are not run on MariaDB, and
        # nothing says so.
        self.assertIn("KSCRIPT_TEST_MYSQL: ${{ matrix.part <= 2 && 'mysql://", called("services", branch=True))

    def test_linux_companion_tests_gate_merge_and_release(self):
        source = (ROOT / ".github/workflows/libraries.yml").read_text()
        def job(name):
            return re.search(rf"(?ms)^  {name}:$(.*?)(?=^  [\w-]+:$|\Z)", source)[1]
        self.assertIn("bash tools/companions.sh build", job("companion-linux-build"))
        self.assertIn("bash tools/companions.sh test", job("companion-linux"))
        # Without the server the MySQL tests are passed over without a word.
        branch = (ROOT / ".github/workflows/branch.yml").read_text()
        for workflow in (job("companion-linux"), branch):
            self.assertIn("image: mariadb:11.8@sha256:", workflow)
            self.assertIn("KSCRIPT_TEST_MYSQL: mysql://", workflow)
        for gate in ("tag", "ci-ok"):
            required = re.search(r"needs: \[(.*?)\]", job(gate))[1].split(", ")
            self.assertIn("companion-linux", required)
            self.assertIn("services", required)
            self.assertIn("typed-servers", required)
        servers = job("typed-servers")
        self.assertIn("bash tools/test_servers.sh", servers)
        for wanted in ("image: mariadb:11.8@sha256:", "image: mysql:8.4@sha256:",
                       "KSCRIPT_TEST_MYSQL: mysql://", "KSCRIPT_TEST_MYSQL84: mysql://"):
            self.assertIn(wanted, servers)
        shards = matrix("service-shards")
        self.assertIn("needs: discover", job("service-shards"))
        for item in ("tools/compilers.py checkout", "name: native-linux-x64", "name: host-linux-x64-"):
            self.assertIn(item, shards)
        self.assertIn("name: native-linux-x64", job("service-relay"))
        self.assertIn("name: library-catalog", shards)
        self.assertIn("fail-fast: false", shards)
        for name, role in (("versions", "producer"), ("service-shards", "worker"), ("services", "verify")):
            body = shards if name == "service-shards" else job(name)
            self.assertIn("uses: orimovo/scurry@latest", body)
            self.assertIn(f"role: {role}", body)
            self.assertIn("config-file: .scurry/services.yml", body)
            self.assertNotIn("continue-on-error", body)

    def assert_scurry_latest(self, text, path):
        # Require plain references, including subactions and checkout refs.
        lines = text.splitlines() + [""]
        for number, line in enumerate(lines):
            if "orimovo/scurry" not in line.lower():
                continue
            if re.fullmatch(r"\s*repository: orimovo/scurry", line):
                self.assertRegex(lines[number + 1], r"^\s*ref: refs/tags/latest(?: #.*)?$", path)
            else:
                self.assertRegex(line, r"^\s*(?:- )?uses: orimovo/scurry(?:/[a-z-]+)*@latest(?: #.*)?$",
                                 f"{path}:{number + 1}")

    def test_scurry_uses_latest_everywhere(self):
        for path in (ROOT / ".github").rglob("*.y*ml"):
            self.assert_scurry_latest(path.read_text(encoding="utf-8"), path)

    def test_scurry_rejects_other_refs(self):
        checkout = "repository: orimovo/scurry\nref: "
        self.assert_scurry_latest(checkout + "refs/tags/latest", "fixture")
        for line in ("uses: orimovo/scurry@" + "a" * 40, "uses: orimovo/scurry/cleanup@main",
                     "- uses: orimovo/scurry/exchange@latest-old", "uses: orimovo/scurry/wait-artifacts@v1",
                     "uses: 'orimovo/scurry@main'", checkout + "main", checkout + "latest",
                     checkout + "refs/heads/latest"):
            with self.subTest(line=line), self.assertRaises(AssertionError):
                self.assert_scurry_latest(line, "fixture")

    def test_released_and_virtual_relay_are_required(self):
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        relay = workflow.split("\n  service-relay:\n")[1].split("\n  service-shards:\n")[0]
        self.assertNotIn("matrix:", relay)
        self.assertNotIn("KSCRIPT_CATALOG", relay)
        self.assertEqual(workflow.count("python3 -B examples/relay/check.py"), 2)
        clock = workflow.split("\n  relay-clock:\n")[1].split("\n  services:\n")[0]
        self.assertIn("ref: ${{ needs.discover.outputs.compiler }}", clock)
        self.assertIn("--cfg kscript_socket_test_clock", clock)
        self.assertIn("--virtual-time", clock)
        self.assertNotIn("upload-artifact", clock)
        self.assertNotIn("--real-time", relay)
        self.assertIn("needs: [versions, service-shards, service-relay, relay-clock]", workflow)
        script = textwrap.dedent(relay.split("      - run: |\n")[1])
        for code in (0, 5):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for name in ("target/native", "toolchain/target/release", "examples/relay"):
                    (root / name).mkdir(parents=True)
                (root / "target/native/kscript-services-linux-x64").touch()
                (root / "toolchain/target/release/kscript").touch()
                (root / "examples/relay/check.py").write_text(
                    f"import sys\nassert '--real-time' not in sys.argv\nraise SystemExit({code})")
                result = subprocess.run(["bash", "-e", "-c", script], cwd=root, timeout=5)
                self.assertEqual(result.returncode, code)

    def test_a_host_handed_on_is_of_the_compiler_under_test(self):
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        names = re.findall(r"(?m)^ +name: (host-.+)$", workflow)
        self.assertEqual(names, ["host-linux-x64-${{ needs.discover.outputs.compiler }}"] * 2)
        for name in ("service-shards", "linux-packages"):
            self.assertIn("name: host-linux-x64-${{ inputs.host_sha }}", matrix(name))

    def test_compiler_and_package_checks_cover_all_three_platforms(self):
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        def job(name):
            if name in GROUPS:
                return matrix(name)
            return re.search(rf"(?ms)^  {name}:$(.*?)(?=^  [\w-]+:$|\Z)", workflow)[1]
        self.assertIn("os: [ubuntu-24.04, macos-15, windows-2022]", job("compiler-tests"))
        self.assertIn("cargo test --locked", job("compiler-tests"))
        self.assertIn("os: [windows-2022]", job("libraries"))
        self.assertIn("*package-build", job("mac-package-host"))
        self.assertIn("artifact-id: ${{ needs.discover.outputs.compiler_pin }}", job("mac-package-host"))
        self.assertIn("HOST_SHA: ${{ needs.discover.outputs.compiler }}", job("mac-package-host"))
        self.assertIn("tools/compilers.py checkout", job("mac-package-host"))
        self.assertIn("tools/compilers.py checkout", job("mac-package-shards"))
        self.assertIn("name: library-catalog", job("mac-package-shards"))
        for name, role in (("mac-package-host", "producer"), ("mac-package-shards", "worker"),
                           ("mac-packages", "verify")):
            runner = "ubuntu-24.04" if role == "verify" else "macos-15"
            self.assertIn("runs-on: " + runner, job(name))
            self.assertIn("role: " + role, job(name))
            self.assertIn("config-file: .scurry/packages.yml", job(name))
        steps = yaml.safe_load(workflow)["jobs"]["mac-package-host"]["steps"]
        producer, worker = [s for s in steps if s.get("with", {}).get("group") == "mac-packages"]
        self.assertEqual(producer["with"]["role"], "producer")
        self.assertEqual(worker["with"], dict(producer["with"], role="worker", index="0", timeout="1200"))
        self.assertEqual(worker["uses"], producer["uses"])
        self.assertEqual(worker["env"]["RUSTUP_TOOLCHAIN"], "${{ steps.worker-rust.outputs.toolchain }}")
        self.assertEqual(worker["env"]["KSCRIPT_CATALOG"],
                         "${{ github.workspace }}/target/catalog/kscript-libraries-v1.json")
        between = steps[steps.index(producer) + 1:steps.index(worker)]
        self.assertIn("python3 -B tools/scurry_packages.py finish-producer", [s.get("run") for s in between])
        workers = json.loads(re.search(r"worker: (.*)", job("mac-package-shards"))[1])
        self.assertIn("index: ${{ matrix.worker }}", job("mac-package-shards"))
        config = yaml.safe_load((ROOT / ".scurry/packages.yml").read_text())
        self.assertEqual([int(worker["with"]["index"]), *workers], list(range(config["workers"])))
        self.assertIn("runs-on: ubuntu-24.04", job("linux-packages"))
        self.assertIn("needs: discover", workflow_jobs(workflow)["linux-packages"])
        self.assertIn("name: host-linux-x64-", job("linux-packages"))
        self.assertNotIn("cargo build", job("linux-packages"))
        linux = job("linux-packages")
        self.assertIn("fail-fast: false", linux)
        self.assertEqual(re.findall(r"suite: (\w+)", linux), ["packages", "browsers", "browsers"])
        self.assertCountEqual(re.findall(r"suite: browsers, runtime: (\w+)", linux), ["vm", "built"])
        self.assertIn('--browser-only --runtime "$RUNTIME"', linux)
        self.assertIn("RUNTIME: ${{ matrix.runtime }}", linux)
        windows = job("libraries")
        self.assertIn("'[0,1,2,3]' || '[-1]'", windows)
        worker_matrix = next(line for line in windows.splitlines() if "worker: " in line)
        self.assertIn("github.event_name == 'push' && (github.ref == 'refs/heads/main' ||", worker_matrix)
        self.assertIn("github.ref != 'refs/heads/main' && inputs.compiler == ''", worker_matrix)
        self.assertIn("!inputs.stable_editor && inputs.release_sha == ''", worker_matrix)
        self.assertIn("tools/kscript_tool.sh windows_packages verify", windows)
        self.assertIn("if: matrix.suite == 'packages'", linux)
        self.assertIn("if: matrix.suite == 'browsers'", linux)
        branch = (ROOT / ".github/workflows/branch.yml").read_text().split("\n  libraries:\n")[1].split("\n  services:\n")[0]
        for checks in (linux, branch):
            self.assertIn("bash tools/test_packages.sh toolchain/target/release/kscript", checks)
            self.assertIn("tests/live.py toolchain/target/release/kscript --browser-only", checks)
            self.assertIn("BROWSERS: chromium,firefox,webkit", checks)
        self.assertIn("linux-packages", job("ci-ok").split("needs:")[1].splitlines()[0])
        for name in ("compiler-tests", "libraries", "linux-packages"):
            self.assertIn("name: library-catalog", job(name))
            self.assertIn("inputs.compiler_pin", job(name))
        for name in ("libraries", "linux-packages"):
            self.assertIn("bash tools/test_packages.sh", job(name))

    def test_intel_target_identity_and_exact_restore(self):
        from unittest.mock import patch
        import intel_cache
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for args in (["init", "-q"], ["config", "user.name", "test"],
                         ["config", "user.email", "test@example.invalid"]):
                subprocess.run(["git", *args], cwd=root, check=True)
            for name in ("desktop", "registry", "services"):
                (root / name).mkdir()
                (root / name / "Cargo.lock").write_text("initial")
            def commit():
                subprocess.run(["git", "add", "."], cwd=root, check=True)
                subprocess.run(["git", "commit", "-qm", "fixture"], cwd=root, check=True)
            commit()
            self.addCleanup(os.chdir, Path.cwd())
            os.chdir(root)
            original = intel_cache.read
            def tools(*args):
                return original(*args) if args[0] == "git" else "fixture"
            with patch.object(intel_cache, "read", tools), patch.dict(os.environ, RUNNER_ARCH="X64"):
                key = intel_cache.identity("test")
                window = intel_cache.identity("window")
                self.assertNotEqual(key, window)
                build = intel_cache.identity("build")
                self.assertNotEqual(build, key)
                with patch.dict(os.environ, RUSTFLAGS="-C opt-level=2"):
                    self.assertNotEqual(build, intel_cache.identity("build"))
                (root / "tests").mkdir()
                (root / "tests/service_reads.rs").write_text("updated")
                commit()
                self.assertNotEqual(key, intel_cache.identity("test"))
                self.assertEqual(build, intel_cache.identity("build"))
                key = intel_cache.identity("test")
                source = root / "services/Cargo.lock"
                timestamp = source.stat().st_mtime
                with self.assertRaises(ValueError):
                    intel_cache.prepare("test", window)
                self.assertEqual(source.stat().st_mtime, timestamp)
                intel_cache.prepare("test", key)
                self.assertLess(source.stat().st_mtime, timestamp)
                source.write_text("changed")
                with self.assertRaises(subprocess.CalledProcessError):
                    intel_cache.identity("test")
                commit()
                self.assertNotEqual(key, intel_cache.identity("test"))
                self.assertEqual(window, intel_cache.identity("window"))
                before = intel_cache.identity("test")
                companion = root / ".github/workflows/ci-companions.yml"
                companion.parent.mkdir(parents=True)
                companion.write_text("changed")
                commit()
                self.assertNotEqual(before, intel_cache.identity("test"))
                with patch.dict(os.environ, RUNNER_OS="Windows", PLATFORM="windows-arm64"), \
                        patch("pr_native.key", return_value="sdk-v1") as sdk:
                    arm = intel_cache.identity("window")
                    sdk.assert_called_once_with("window", "windows-arm64")
                    # Older Windows Python rejects follow_symlinks=False.
                    real_utime = os.utime
                    def windows_utime(path, times):
                        real_utime(path, times)
                    with patch.object(os, "utime", windows_utime), patch.object(os, "supports_follow_symlinks", set()):
                        intel_cache.prepare("window", arm)
                    self.assertEqual((root / "desktop/Cargo.lock").stat().st_mtime, 946684800)
                    sdk.return_value = "sdk-v2"
                    self.assertNotEqual(arm, intel_cache.identity("window"))
                if os.name != "nt":
                    (root / "services/link").symlink_to(source)
                    commit()
                    with self.assertRaises(ValueError):
                        intel_cache.prepare("build", intel_cache.identity("build"))
                os.chdir(ROOT)

    def test_intel_hits_still_execute_tests_and_builds(self):
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        self.assertIn("if: steps.intel.outputs.cache-hit == 'true'", matrix("companions"))
        self.assertIn("matrix.platform == 'macos-x64' && matrix.task == 'test'", matrix("companions"))
        self.assertIn('      - name: Native companions\n        shell: bash', matrix("companions"))
        window = workflow_jobs(workflow)["desktop-intel-window"]
        self.assertLess(window.index("tools/intel_cache.py prepare"), window.index("tools/window_program.sh"))
        self.assertLess(window.index("tools/window_program.sh"), window.index("actions/cache/save@"))
        self.assertIn("github.event_name == 'workflow_dispatch' && github.ref != 'refs/heads/main'", matrix("companions"))

    def test_intel_companion_build_and_tests_both_gate_packaging(self):
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        jobs = matrix("companions")
        intel = [line.strip() for line in jobs.splitlines() if "platform: macos-x64" in line]
        self.assertEqual(intel, ["- { os: macos-15, platform: macos-x64, task: build }",
                                 "- { os: macos-15-intel, platform: macos-x64, task: test }"])
        self.assertIn("runs-on: ${{ matrix.os }}", jobs)
        self.assertIn("producers: companions (macos-15, macos-x64, build)", jobs)
        self.assertIn("name: native-macos-x64", jobs)
        self.assertIn("tools/check_intel.py start", jobs)
        self.assertIn("fail-fast: false", jobs)
        self.assertIn("TASK: ${{ matrix.task || 'all' }}", jobs)
        self.assertIn('run: bash tools/companions.sh "$TASK"', jobs)
        self.assertIn("if: matrix.task != 'test'\n        uses: actions/upload-artifact@", jobs)
        self.assertIn("companions", workflow_jobs(workflow)["tag"].split("needs:")[1].splitlines()[0])

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-in for native runners")
    def test_separate_intel_jobs_run_the_same_commands_and_stage_only_builds(self):
        def run(task, platform="macos-x64", count=1):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                cargo = root / "cargo"
                cargo.write_text("""#!/bin/sh
echo "$*" >> commands
if [ "$1" = build ]; then
    mkdir -p "$7/release"
    touch "$7/release/kscript-${7#target/}$EXT"
else
    echo "test result: ok. $COUNT passed;"
fi
""")
                cargo.chmod(0o755)
                windows = platform.startswith("windows")
                env = dict(os.environ, PLATFORM=platform, RUNNER_OS="Windows" if windows else "macOS",
                           EXT=".exe" if windows else "", COUNT=str(count), PATH=f"{root}:/usr/bin:/bin")
                subprocess.run(["bash", ROOT / "tools/companions.sh", task], cwd=root, env=env,
                               check=True, capture_output=True, timeout=10)
                return (root / "commands").read_text().splitlines(), sorted(p.name for p in root.glob("target-artifacts/*"))

        build, binaries = run("build")
        tests, empty = run("test")
        self.assertEqual(run("all"), (build + tests, binaries))
        self.assertEqual(binaries, ["kscript-registry-macos-x64", "kscript-services-macos-x64"])
        self.assertEqual(empty, [])
        self.assertEqual(len(build), 2)
        self.assertEqual(len(tests), 3)
        self.assertIn("--exact identity::accounts_tests::", tests[0])
        self.assertIn("--exact --skip identity::accounts_tests::", tests[1])
        self.assertIn("registry/Cargo.toml", tests[2])

        key = "jobs::tests::a_key_stands_for_one_outstanding_job"
        arm, _ = run("all", "windows-arm64")
        self.assertEqual(arm, build + [tests[0].split(" -- ")[0] + " -- --exact " + key,
                                       tests[1].split(" -- ")[0] + " -- --exact --skip " + key, tests[2]])
        for count in (0, 2):
            with self.assertRaises(subprocess.CalledProcessError):
                run("all", "windows-arm64", count)
        x64, _ = run("all", "windows-x64")
        self.assertEqual(x64, build + [tests[0].split(" -- ")[0], tests[2]])

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-ins for Linux servers")
    def test_both_server_partitions_cover_the_unfiltered_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, body in (("mysql", 'echo reset >> "$4"'),
                               ("python3", 'port=${KSCRIPT_TEST_MYSQL##*:}\necho "$*" >> "${port%/app}"')):
                path = root / name
                path.write_text("#!/bin/bash\n" + body + "\n")
                path.chmod(0o755)
            env = dict(os.environ, KSCRIPT_TEST_MYSQL="mysql://app@127.0.0.1:3306/app",
                       KSCRIPT_TEST_MYSQL84="mysql://app@127.0.0.1:3307/app", PATH=f"{root}:/usr/bin:/bin")
            command = ["bash", ROOT / "tools/test_servers.sh", "cli", "service"]

            def inventory(*part):
                subprocess.run(command + list(part), env=env, cwd=root, capture_output=True, check=True, timeout=10)
                calls = []
                for port in ("3306", "3307"):
                    path = root / port
                    rows = path.read_text().splitlines()
                    path.unlink()
                    self.assertEqual(rows[::2], ["reset"] * len(rows[1::2]))
                    calls.append(rows[1::2])
                self.assertEqual(calls[0], calls[1])
                return calls[0]

            all_cases, first, second = inventory(), inventory("first"), inventory("second")
            self.assertEqual(len(all_cases), 29)
            self.assertTrue(first and second)
            self.assertEqual(first + second, all_cases)
            self.assertIn("-B tests/storage.py cli service --entry storage-queries.test.kscript", second)
            bad = subprocess.run(command + ["unknown"], env=env, cwd=root, capture_output=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse((root / "3306").exists() or (root / "3307").exists())
        servers = workflow_jobs((ROOT / ".github/workflows/libraries.yml").read_text())["typed-servers"]
        self.assertIn("part: [first, second]", servers)
        self.assertIn("fail-fast: false", servers)
        self.assertIn('kscript-services-linux-x64 "${{ matrix.part }}"', servers)

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-ins for Linux servers")
    def test_server_resets_and_tests_stay_ordered_per_port(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mysql = root / "mysql"
            mysql.write_text('#!/bin/bash\necho reset >> "$4"\n')
            mysql.chmod(0o755)
            python = root / "python3"
            python.write_text("""#!/bin/bash
port=${KSCRIPT_TEST_MYSQL##*:}
port=${port%/app}
echo "$*" >> "$port"
if [[ "$2" == tests/claim_race.py ]]; then
  touch "started-$port"
  for n in {1..100}; do
    [[ -f started-3306 && -f started-3307 ]] && break
    sleep 0.02
  done
  [[ -f started-3306 && -f started-3307 ]] || exit 8
  if [[ $port == "$FAIL" ]]; then exit 7; fi
fi
""")
            python.chmod(0o755)
            for fail in ("", "3306", "3307"):
                env = dict(os.environ, KSCRIPT_TEST_MYSQL="mysql://app@127.0.0.1:3306/app",
                           KSCRIPT_TEST_MYSQL84="mysql://app@127.0.0.1:3307/app", FAIL=fail,
                           PATH=f"{root}:/usr/bin:/bin")
                result = subprocess.run(["bash", ROOT / "tools/test_servers.sh", "cli", "service"], cwd=root,
                                        env=env, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 7 if fail else 0, result.stderr)
                for port in ("3306", "3307"):
                    log = root / port
                    calls = log.read_text().splitlines()
                    expected = 1 if fail == port else 29
                    self.assertEqual(calls[::2], ["reset"] * expected)
                    self.assertEqual(len(set(calls[1::2])), expected)
                    self.assertEqual(calls[1], "-B tests/claim_race.py cli service")
                    log.unlink()
                    (root / f"started-{port}").unlink()

    @unittest.skipIf(sys.platform == "win32", "POSIX Linux store scheduling")
    def test_every_store_is_joined_even_on_failure(self):
        script = (ROOT / "tools/companions.sh").read_text()
        schedule = script[script.index("  postgres_checks &"):].rsplit("\nfi", 1)[0]
        # Before any group starts, so that they do not overload the runner.
        self.assertIn("  export RUST_TEST_THREADS=2\n", script[:script.index("  postgres_checks &")])
        stub = """set -euo pipefail
worker() {
    touch "$1"
    for n in {1..100}; do
        [[ -f pg && -f jobs && -f oidc && -f redis && -f mysql ]] && break
        sleep 0.02
    done
    [[ -f pg && -f jobs && -f oidc && -f redis && -f mysql ]] || exit 8
    if [[ "$1" == "$FAIL" ]]; then exit 9; fi
    sleep 0.05
    touch "$1-done"
}
postgres_checks() { worker pg; }
postgres_jobs() { worker jobs; }
oidc_checks() { worker oidc; }
redis_checks() { worker redis; }
mysql_checks() { worker mysql; }
trap 'ls *-done > joined' EXIT
"""
        stores = ("pg", "jobs", "oidc", "redis", "mysql")
        for fail in ("", *stores):
            with tempfile.TemporaryDirectory() as folder:
                result = subprocess.run(["bash", "-c", stub + schedule], cwd=folder,
                                        env=dict(os.environ, FAIL=fail), timeout=10)
                self.assertEqual(result.returncode, 9 if fail else 0)
                self.assertCountEqual(Path(folder, "joined").read_text().splitlines(),
                                      [f"{store}-done" for store in stores if store != fail])

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-in for the Linux runner")
    def test_postgres_oidc_has_a_private_database_and_keeps_every_filter(self):
        script = (ROOT / "tools/companions.sh").read_text()
        live = script[script.index("  postgres_checks()"):script.index("  mysql_checks()")]
        stub = """set -euo pipefail
mkdir target
pgbin=$PWD
pg=socket
stores=(harness)
harness() {
    echo "${KSCRIPT_TEST_IDENTITY:-${KSCRIPT_TEST_POSTGRES:-}} $*" >> calls
    if [[ "$1" == "$FAIL" ]]; then return 7; fi
    local count=1
    if [[ "$1" == "$EMPTY" ]]; then count=0; fi
    echo "test result: ok. $count passed;"
}
"""
        url = "postgresql://kscript:disposable@"
        for fail, empty, code in (("", "", 0), ("identity::", "", 7), ("oidc::", "", 7),
                                  ("jobs::", "", 7), ("", "identity::", 1), ("", "oidc::", 1)):
            with tempfile.TemporaryDirectory() as folder:
                createdb = Path(folder, "createdb")
                createdb.write_text('#!/bin/sh\necho "$7" >> databases\n')
                createdb.chmod(0o755)
                result = subprocess.run(["bash", "-c", stub + live + "postgres_checks\npostgres_jobs\noidc_checks\n"],
                                        cwd=folder, env=dict(PATH=os.environ["PATH"], FAIL=fail, EMPTY=empty),
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, code, result.stderr)
                if code == 0:
                    self.assertEqual(Path(folder, "databases").read_text().splitlines(), ["identity", "jobs", "oidc"])
                    self.assertEqual(Path(folder, "calls").read_text().splitlines(), [
                        url + "127.0.0.1:54329/identity identity::",
                        url + "127.0.0.1:54329/jobs jobs:: shared::",
                        url + "localhost:54329/jobs?sslmode=require jobs:: shared::",
                        url + "127.0.0.1:54329/oidc oidc:: --skip identity:: --test-threads 1",
                    ])

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-in for the Linux runner")
    def test_redis_lock_runs_alone_in_both_modes_and_all_failures_count(self):
        script = (ROOT / "tools/companions.sh").read_text()
        # The same service harness now also runs every PostgreSQL and TLS case.
        setup = script[script.index("  stores=(cargo"):script.index('  "${stores[@]}" --ignored')]
        live = setup + script[script.index("  redis=(python3"):script.index("  postgres_checks()")] + "redis_checks\n"
        stub = """set -euo pipefail
mkdir target
cargo() { echo 'test result: ok. 1 passed;'; }
python3() {
    echo "$*" >> calls
    if [[ $(wc -l < calls) -eq $FAIL ]]; then return 7; fi
    echo "test result: ok. $COUNT passed;"
}
"""
        def run(mode, fail=0, count=1):
            with tempfile.TemporaryDirectory() as folder:
                if mode == "restored":
                    Path(folder, "services").mkdir()
                    Path(folder, "prebuilt-native").mkdir()
                    service = Path(folder, "prebuilt-native/test-services")
                    service.write_text("#!/bin/sh\necho 'test result: ok. 1 passed;'\n")
                    service.chmod(0o755)
                env = dict(os.environ, FAIL=str(fail), COUNT=str(count), NATIVE_MODE=mode)
                result = subprocess.run(["bash", "-c", stub + live], cwd=folder, env=env,
                                        timeout=10, capture_output=True, text=True)
                return result.returncode, (Path(folder) / "calls").read_text().splitlines()

        lock = "redis::tests::values_counters_and_lists_keep_what_they_are_given"
        for mode, command in (("", "cargo test --locked --release --manifest-path services/Cargo.toml --"),
                              ("restored", 'bash -c cd services && exec ../prebuilt-native/test-services "$@" test-services')):
            expected = []
            for flags in ("", "--tls "):
                prefix = f"-B tests/redis_server.py {flags}{command} "
                expected.append(prefix + "--exact " + lock)
            for flags in ("", "--tls "):
                prefix = f"-B tests/redis_server.py {flags}{command} "
                expected.append(prefix + "redis:: jobs:: shared:: --skip " + lock)
            # The identity tests again, with their sessions in Redis.
            expected.append(f"-B tests/redis_server.py {command} identity::")
            self.assertEqual(run(mode), (0, expected))
            for fail in range(1, 6):
                self.assertEqual(run(mode, fail), (7, expected[:fail]))
            for count in (0, 2):
                self.assertNotEqual(run(mode, count=count)[0], 0)

    def test_companions_cache_each_cargo_target_separately(self):
        # rust-cache prunes a target to the dependencies of one workspace at a time.
        for workflow, expected in (("branch", 1), ("libraries", 1), ("ci-companions", 1)):
            source = (ROOT / f".github/workflows/{workflow}.yml").read_text()
            pairs = re.findall(r"(?m)^ +services -> (\S+)\n +registry -> (\S+)$", source)
            self.assertEqual(pairs, [("../target/services", "../target/registry")] * expected, workflow)

    def test_branch_service_jobs_share_one_build(self):
        workflow = called("services", branch=True)
        jobs = workflow_jobs(workflow)
        self.assertEqual(set(jobs), {"service-build", "services"})
        build, services = jobs["service-build"], jobs["services"]
        self.assertNotIn("matrix:", build)
        self.assertIn("uses: ./.github/actions/service-binaries", build)
        self.assertIn("cargo build", service_build_action())
        self.assertIn("cargo +1.91.1 build", service_build_action())
        self.assertNotIn("cargo ", services)
        self.assertNotIn("actions/service-binaries", services)
        self.assertIn("needs: service-build", services)
        self.assertIn("ref: ${{ needs.service-build.outputs.compiler }}", services)
        # A retry of a failed shard can be on a later attempt than its build.
        self.assertIn("name: service-tests-${{ github.run_attempt }}", build)
        self.assertIn("name: service-tests-${{ needs.service-build.outputs.attempt }}", services)

    def test_each_part_of_the_service_tests_has_a_job(self):
        planner = (ROOT / "tools/service_parts.kscript").read_text()
        workers = int(re.search(r"let workers = (\d+)", planner)[1])
        parts = [str(i) for i in range(1, workers + 1)]
        branch = called("services", branch=True)
        workers_in_branch = re.search(r"(?m)^        part: \[(.*)\]$", branch)[1]
        self.assertCountEqual(workers_in_branch.split(", "), parts)
        full = matrix("service-shards")
        config = (ROOT / ".scurry/services.yml").read_text()
        indices = re.search(r"(?m)^        index: \[(.*)\]$", full)[1]
        count = int(re.search(r"(?m)^workers: (\d+)$", config)[1])
        self.assertEqual(list(map(int, indices.split(", "))), list(range(count)))

    def test_only_the_required_run_reports_the_required_check(self):
        # The queue and GitHub find a check by its name, so a smaller run with a
        # job of that name could let a hardly tested commit through.
        # GitHub also runs .yaml files, which this test would not read.
        self.assertEqual(list((ROOT / ".github/workflows").glob("*.yaml")), [])
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            text = path.read_text()
            names = re.findall(r"(?m)^  ['\"]?([\w-]+)['\"]? *:", text) + re.findall(r"(?m)^    name: *(.*?) *$", text)
            # A name that is computed, or written on the lines below it, cannot be read here.
            hidden = lambda name: path.name != "libraries.yml" and ("${{" in name or name[:1] in (">", "|", ""))
            gates = [name for name in names if "ci-ok" in name or hidden(name)]
            self.assertEqual(gates, ["ci-ok"] if path.name == "libraries.yml" else [], path.name)


def conjuncts(condition):
    """The parts of a condition that must all hold. None when `||` can get past them."""
    parts, depth, start, text = [], 0, 0, " ".join(condition.split())
    for index, letter in enumerate(text):
        depth += {"(": 1, ")": -1}.get(letter, 0)
        if depth == 0 and text.startswith("||", index):
            return None
        if depth == 0 and text.startswith("&&", index):
            parts.append(text[start:index].strip())
            start = index + 2
    return parts + [text[start:].strip()]


class CleanReleaseBuilds(unittest.TestCase):
    def test_a_build_of_what_is_signed_restores_no_cache_on_main(self):
        def spec(name):
            return yaml.safe_load((ROOT / f".github/workflows/{name}").read_text(encoding="utf-8"))

        # The publisher, and every workflow that it calls.
        files = ["libraries.yml"]
        for file in files:
            for body in spec(file)["jobs"].values():
                called_file = body.get("uses", "").removeprefix("./.github/workflows/")
                if called_file and called_file not in files:
                    files.append(called_file)
        makers, guarded = set(), []
        for file in files:
            for name, body in spec(file)["jobs"].items():
                steps = body.get("steps", [])
                uploads = [index for index, step in enumerate(steps)
                           if "actions/upload-artifact@" in step.get("uses", "")
                           and step["with"]["name"].startswith(("native-", "library-", "release-catalog"))]
                if not uploads and name != "publish":
                    continue
                makers.add(name)
                # Where one job both ships and tests, only its test task may restore.
                tested_apart = all(steps[index].get("if") == "matrix.task != 'test'" for index in uploads)
                allowed = {"github.ref != 'refs/heads/main'"}
                if uploads and tested_apart:
                    allowed.add("(matrix.task == 'test' || github.ref != 'refs/heads/main')")
                # What comes after the upload can no longer change what was shipped.
                for step in steps[:uploads[-1] if uploads else len(steps)]:
                    uses = step.get("uses", "")
                    restores = "cache" in uses and "actions/cache/save@" not in uses
                    if not restores and "cache" not in step.get("with", {}):
                        continue
                    with self.subTest(workflow=file, job=name, step=uses):
                        self.assertTrue(allowed & set(conjuncts(step.get("if", "")) or []), step.get("if"))
                        guarded.append(name)
        self.assertLessEqual({"companion-linux-build", "companions", "desktop", "desktop-intel-window",
                              "catalog", "programs", "publish"}, makers)
        # The desktop producer has no cache, even outside main.
        self.assertCountEqual(guarded, ["companions", "companions", "desktop-intel-window"])

    def test_a_guard_that_can_be_passed_by_is_none(self):
        self.assertIn("a", conjuncts("a && (b || c)"))
        for passed in ("a && b || c", "a || b"):
            self.assertIsNone(conjuncts(passed))


class QueueTests(unittest.TestCase):
    def test_preflight_builds_source_prs_including_drafts_but_not_queue_candidates(self):
        policy = yaml.safe_load((ROOT / ".mergify.yml").read_text())
        prefix = policy["queue_rules"][0]["queue_branch_prefix"]
        path = ROOT / ".github/workflows/prebuild.yml"
        preflight = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(preflight["on"], {"pull_request": {"branches": ["main"]}})
        expected = ("github.event.pull_request.head.repo.id == github.event.repository.id && "
                    f"!startsWith(github.head_ref, '{prefix}')")
        for name, job in preflight["jobs"].items():
            self.assertEqual(job["if"], expected, name)

    def test_entry_and_merge_are_separate(self):
        policy = (ROOT / ".mergify.yml").read_text()
        queue, merge = policy.split("    merge_conditions:\n")
        self.assertIn("branch_protection_injection_mode: merge", queue)
        self.assertIn("check-success=@github-actions/ci-quick", queue)
        self.assertIn("check-success=@github-actions/ci-ok", merge)
        self.assertIn("max_parallel_checks: 2", merge)
        # Each pull request's own check must pass, also with a later one beside it.
        self.assertIn("skip_intermediate_results: false", merge)
        self.assertIn("batch_size: 1\n", merge)
        self.assertIn("max_checks_retries: 0\n", merge)
        self.assertIn("label=ready-to-land", merge)
        self.assertIn("queue_branch_prefix: mergify/merge-queue/", merge)
        workflows = ROOT / ".github/workflows"
        fast = (workflows / "quick.yml").read_text()
        self.assertIn("  ci-quick:\n    if: always()\n    needs: [checks, tests, signer-pin]", fast)
        self.assertIn('all(.[]; .result == "success")', fast)
        self.assertNotIn("continue-on-error", fast)
        self.assertNotIn(": write", fast)
        self.assertIn("CI: quick.yml", (workflows / "branch.yml").read_text())
        full = (workflows / "libraries.yml").read_text()
        self.assertIn("branches: [main, 'mergify/merge-queue/**']", full)
        self.assertIn("pull_request:\n    paths: ['.mergify.yml']", full)
        self.assertIn("  ci-ok:\n    if: always()", full)
        self.assertIn('all(.[]; .value.result == "success"', full)
        other = (workflows / "other-kscript.yml").read_text()
        self.assertIn("  push:\n    branches: ['mergify/merge-queue/**']\n", other)


class Released(unittest.TestCase):
    """No version tag and no catalogue unless every test passed on that commit."""

    def setUp(self):
        self.workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        parts = re.split(r"(?m)^  ([\w-]+):\n", self.workflow.split("\njobs:\n", 1)[1])
        self.jobs = dict(zip(parts[1::2], parts[2::2]))
        self.publishers = ("tag", "publish")
        # Every other job is a test, or makes what one tests. A new one is one too.
        self.tests = set(self.jobs) - {"ci-ok", *self.publishers}

    def needs(self, name):
        found = re.search(r"(?m)^    needs: (.+)$", self.jobs[name])
        return set(re.findall(r"[\w-]+", found[1])) if found else set()

    def before(self, name):
        """The jobs that must have passed before this one starts."""
        found, waiting = set(), [name]
        while waiting:
            for job in self.needs(waiting.pop()) - found:
                found.add(job)
                waiting.append(job)
        return found

    def test_only_the_publishers_can_write(self):
        self.assertEqual({name for name, body in self.jobs.items() if "contents: write" in body}, set(self.publishers))

    def test_debian_build_waits_only_for_discovery_and_tests_still_wait_for_it(self):
        self.assertEqual(self.needs("companion-linux-build"), {"discover"})
        for consumer in ("service-shards", "service-relay", "relay-clock"):
            self.assertIn("companion-linux-build", matrix(consumer) if consumer in GROUPS else self.jobs[consumer])
            self.assertIn("discover", self.needs(consumer))
            self.assertIn(consumer, self.needs("services"))
        self.assertIn("companion-linux-build", self.needs("programs"))

    def test_browser_workers_keep_the_same_three_engines_and_only_fallback_at_setup(self):
        script = (ROOT / "tools/browser_worker.sh").read_text()
        setup, run = script.split("  run)")
        self.assertIn("install --with-deps chromium firefox webkit", setup)
        self.assertIn("timeout 90 docker pull", setup)
        self.assertIn('--network "${network:-none}" --cap-drop ALL', setup)
        self.assertIn("docker network create --driver bridge", setup)
        self.assertIn("enable_icc=false", setup)
        self.assertIn("navigator.onLine", setup)
        self.assertIn("private_network", run)
        self.assertIn("docker network rm", setup)
        self.assertIn("$PWD:/work:ro", setup)
        self.assertNotIn("install", run)
        self.assertNotIn("||", run)
        version = re.search(r"playwright@([0-9.]+)", setup)[1]
        self.assertRegex(setup, rf"playwright:v{re.escape(version)}-noble@sha256:[0-9a-f]{{64}}")
        for workflow in ("ci-linux-packages", "branch"):
            code = (ROOT / f".github/workflows/{workflow}.yml").read_text()
            self.assertIn("bash tools/browser_worker.sh prepare", code)
            self.assertIn("bash tools/browser_worker.sh run tests/live.py", code)
            if workflow == "branch":
                self.assertIn("steps.browsers.outcome == 'success'", code)
                self.assertRegex(code, r"tests/live.py toolchain/target/release/kscript --browser-only\n")

    def test_preemptive_workers_prepare_before_exact_artifact_handoff(self):
        sha = "${{ needs.discover.outputs.compiler }}"
        host = ("host-linux-x64-" + sha, "host")
        native = ("native-linux-x64", "companion-linux-build")
        catalog = ("library-catalog", "catalog")
        jobs = {
            "desktop-intel": ("*desktop-source", [("desktop-host-macos-x64-" + sha, "desktop-intel-host"),
                                                 ("native-desktop-macos-x64", "desktop-intel-window")]),
            "service-relay": ("repository: orimovo/kscript-lang", [native, host]),
            "service-shards": ("package: redis-server", [native, host, catalog]),
            "linux-packages": ("bash tools/browser_worker.sh prepare", [catalog, host]),
            "compiler-tests": ("shared-key: compiler-tests", [catalog]),
            "mac-package-host": ("tools/scurry_packages.py finish-producer", [catalog]),
            "mac-package-shards": ("tools/compilers.py checkout",
                                   [catalog, ("scurry-mac-packages-${{ github.run_attempt }}", "mac-package-host")]),
            "libraries": ("name: Build the host", [catalog]),
            "cost": ("Build kscript as it is released", [catalog]),
        }
        for job, (prepare, transfers) in jobs.items():
            with self.subTest(job):
                code = matrix(job) if job in GROUPS else self.jobs[job]
                if job in GROUPS:
                    transfers = [(n.replace(sha, "${{ inputs.host_sha }}"), p) for n, p in transfers]
                self.assertEqual(self.needs(job), {"discover"})
                setup, waiting = code.split("uses: orimovo/scurry/wait-artifacts@", 1)
                self.assertIn(prepare, setup)
                self.assertNotIn("download-artifact", setup)
                block, consume = waiting.split("\n      - ", 1)
                self.assertIn("timeout: 1200", block)
                names, producers = block.split("names: |")[1].split("producers: |")
                self.assertEqual([line.strip() for line in names.strip().splitlines()], [n for n, _ in transfers])
                self.assertEqual(producers.split(), [p for _, p in transfers])
                for name, producer in transfers:
                    if producer == "mac-package-host":
                        # The worker action downloads its own attempt-specific bundle.
                        self.assertIn("role: worker", consume)
                        self.assertIn("group: mac-packages", consume)
                    else:
                        self.assertIn("name: " + name, consume)
                    self.assertIn(producer, self.before("tag"))
                    self.assertIn(producer, self.needs("ci-ok"))
        self.assertFalse(self.needs("versions"))
        self.assertIn("tools/compilers.py gate", self.jobs["discover"])
        for script in ("tests/api_check", "tools/api_check", "tests/builds", "tests/catalog",
                       "tests/programs", "tests/compiler_range", "tests/orm_sql", "tests/compilers"):
            self.assertIn("python3 -B " + script + ".py", self.jobs["versions"])

    def test_only_the_package_test_hosts_override_release_link_settings(self):
        self.assertEqual({name for name, body in self.jobs.items() if "CARGO_PROFILE_RELEASE_LTO" in body},
                         {"host"})
        self.assertNotIn("CARGO_PROFILE_RELEASE_", self.workflow.split("jobs:\n", 1)[0])
        self.assertEqual({name for name, body in self.jobs.items() if "*package-build" in body},
                         {"mac-package-host"})
        self.assertEqual({name for name in GROUPS if "CARGO_PROFILE_RELEASE_LTO" in matrix(name)}, {"libraries"})
        self.assertIn("CARGO_PROFILE_RELEASE_LTO: 'off'", matrix("libraries"))
        self.assertIn("CARGO_PROFILE_RELEASE_CODEGEN_UNITS: '16'", matrix("libraries"))
        step = self.jobs["host"].split("&package-build", 1)[1].split("\n      - ", 1)[0]
        self.assertIn("CARGO_PROFILE_RELEASE_LTO: 'off'", step)
        self.assertIn("CARGO_PROFILE_RELEASE_CODEGEN_UNITS: '16'", step)

    def test_a_tag_and_a_catalogue_wait_for_every_test(self):
        for name in self.publishers:
            with self.subTest(name):
                self.assertEqual(self.tests - self.before(name), set())

    def test_intel_windows_run_with_both_native_builds_before_packaging(self):
        self.assertEqual(self.needs("desktop-intel"), {"discover"})
        self.assertLessEqual({"desktop-intel", "desktop-intel-tests", "desktop-intel-host"}, self.needs("tag"))
        self.assertFalse(self.needs("desktop-intel-tests"))
        self.assertIn("pr_native.py check-desktop", self.jobs["desktop-intel-tests"])
        self.assertEqual(self.needs("desktop-intel-window"), {"discover"})
        self.assertEqual(self.needs("desktop-intel-host"), {"discover"})
        self.assertIn("desktop-intel-window", self.needs("programs"))
        for name in ("desktop-intel", "desktop-intel-tests"):
            self.assertIn("runs-on: macos-15-intel", self.jobs[name])
        self.assertIn("runs-on: macos-15\n", self.jobs["desktop-intel-host"])
        for name in ("desktop-intel-window", "desktop-intel-host"):
            self.assertRegex(self.jobs[name], r"[&*]cross-intel")
            self.assertIn("PLATFORM: macos-x64", self.jobs[name])
        self.assertIn("runs-on: macos-15\n", self.jobs["desktop-intel-window"])
        self.assertIn("target/window/x86_64-apple-darwin/release", self.jobs["desktop-intel-window"])
        for body, role in ((self.jobs["desktop-intel-window"], "window"), (matrix("companions"), "companions")):
            self.assertLess(body.index("tools/intel_target.sh"), body.index("tools/check_intel.py " + role))
            self.assertLess(body.index("tools/check_intel.py " + role), body.index("- id: digests"))
        self.assertNotIn("Swatinem/rust-cache@", self.jobs["desktop-intel-window"])
        self.assertIn("Swatinem/rust-cache@", self.jobs["desktop-intel-tests"])
        self.assertIn("workspaces: desktop", self.jobs["desktop-intel-tests"])
        self.assertIn("bash tools/window_program.sh", self.jobs["desktop-intel-window"])
        self.assertIn("name: native-desktop-${{ env.PLATFORM }}", self.jobs["desktop-intel-window"])
        for name in ("desktop-intel-host", "desktop-intel"):
            self.assertRegex(self.jobs[name], r"[&*]desktop-source")
            self.assertIn("name: desktop-host-macos-x64-${{ needs.discover.outputs.compiler }}", self.jobs[name])
        self.assertIn("name: native-desktop-macos-x64", self.jobs["desktop-intel"])
        self.assertIn("bash tools/test_windows.sh macos-x64 --prebuilt", self.jobs["desktop-intel"])

    def test_the_required_check_waits_for_the_same_tests(self):
        self.assertEqual(self.needs("ci-ok"), self.tests)
        self.assertLessEqual({"service-relay", "relay-clock"}, self.before("tag"))
        self.assertNotIn("--real-time", self.workflow)
        nightly = (ROOT / ".github/workflows/relay-nightly.yml").read_text()
        for expected in ("schedule:", "cron:", "workflow_dispatch:", "contents: read",
                         "tools/compilers.py gate", "tools/compilers.py checkout", "tools/companions.sh build",
                         "examples/relay/check.py", "kscript-services-linux-x64 --real-time"):
            self.assertIn(expected, nightly)
        self.assertNotIn(": write", nightly)
        self.assertNotIn("kscript_socket_test_clock", nightly)
        self.assertNotIn("continue-on-error", nightly)

    def test_a_download_right_after_a_wait_is_tried_twice(self):
        # GitHub can list an artifact a moment before the download service has it.
        action = (ROOT / ".github/actions/download-artifact/action.yml").read_text()
        first, again = action.split("    - if: steps.first.outcome == 'failure'\n      shell: bash\n")
        self.assertIn("continue-on-error: true", first)
        self.assertIn("digest-mismatch:\n    description: As for actions/download-artifact. A wrong digest stays an error\n    default: error", first)
        self.assertIn("run: sleep 10", again)
        self.assertEqual(action.count("uses: actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333"), 2)
        # Both ask for the same, written out twice: an action takes no anchor.
        blocks = re.findall(r"(?m)^      with:\n((?:        .*\n)+)", action)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0], blocks[1])
        for path in (ROOT / ".github/actions").rglob("action.y*ml"):
            self.assertNotRegex(path.read_text(), r"(?m)(?:^ *(?:- )?|: )[&*][A-Za-z0-9_-]+ *$", str(path))
        # The second failure is the job's.
        self.assertEqual(action.count("continue-on-error"), 1)
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            for job in re.split(r"(?m)^  (?=[a-z0-9-]+:\n)", path.read_text()):
                if "scurry/wait-artifacts@" in job:
                    waiting = job.split("scurry/wait-artifacts@", 1)[1]
                    self.assertNotIn("uses: actions/download-artifact@", waiting, path.name)
        # Publishing waits for its jobs, not for a list, and is left as it was.
        self.assertNotIn("./.github/actions/download-artifact", self.jobs["publish"])

    def test_catalogue_waits_for_all_builds_without_serializing_on_tests(self):
        self.assertEqual(self.needs("programs"), {"catalog", "companion-linux-build", "desktop-intel-window"})
        self.assertLessEqual({"programs", "companions", "desktop"}, self.needs("tag"))
        job = self.jobs["programs"]
        self.assertLess(job.index("wait-artifacts@"), job.index("actions/download-artifact"))
        for name in ("companions", "desktop"):
            rows = re.findall(r"os: ([^,]+), platform: ([^, ]+)(?:, task: build)? }", matrix(name))
            self.assertEqual(len(rows), 5)
            for os_name, platform in rows:
                suffix = ", build" if name == "companions" else ""
                prefix = "native-" if name == "companions" else "native-desktop-"
                self.assertIn("            " + prefix + platform + "\n", job)
                self.assertIn(f"            {name} ({os_name}, {platform}{suffix})\n", job)

    def test_a_failed_test_cannot_be_passed_over(self):
        self.assertNotIn("continue-on-error", self.workflow)
        for name in self.tests | set(self.publishers):
            with self.subTest(name):
                self.assertNotRegex(self.jobs[name], r"(?:always|cancelled|failure)\(\)")
                if name in GROUPS:
                    self.assertNotRegex(matrix(name), r"(?:always|cancelled|failure)\(\)")

    def test_no_test_is_left_out_of_the_run_that_publishes(self):
        # Only looking up previously signed inputs is event-specific.
        # Match those guards exactly and reject any other event-gated step.
        for name in self.tests:
            with self.subTest(name):
                body = self.jobs[name] + (matrix(name) if name in GROUPS else "")
                guard = "        if: github.event_name == 'push' && github.ref == 'refs/heads/main'"
                if name == "discover":
                    self.assertIn("      - id: signed\n" + guard + "\n        env:", body)
                    self.assertIn('run: python3 -I tools/signed_source.py >> "$GITHUB_OUTPUT"', body)
                    self.assertNotIn("secrets.", body)
                    body = body.replace(guard + "\n", "", 1)
                elif name in {"desktop", "companions", "companion-linux-build", "desktop-intel-window"}:
                    if name == "companions":
                        guard += " && matrix.task == 'build'"
                    block = "      - id: signed-native\n" + guard + "\n        uses: ./.github/actions/signed-native\n"
                    self.assertEqual(body.count(block), 1)
                    self.assertIn("steps.signed-native.outputs.mode || steps.native-install.outputs.mode", body)
                    self.assertLess(body.index(block), body.index("tools/signed_native.py record"))
                    self.assertLess(body.index("tools/signed_native.py record"), body.index("- id: digests"))
                    body = body.replace(block, "")
                self.assertNotRegex(body, r"(?m)^ *(?:- )?if:.*event_name")

    def test_the_publishers_take_the_commit_that_was_tested(self):
        for name in self.publishers:
            with self.subTest(name):
                self.assertNotRegex(self.jobs[name], r"(?m)^ *ref:")


if __name__ == "__main__":
    unittest.main()
