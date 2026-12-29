"""The KScript that decides a catalogue and the one that is only reported on. Offline: no GitHub."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import compilers

SHA = {"tags/v0.17.0": "1" * 40, "heads/main": "2" * 40, "tags/v0.18.0": "3" * 40}


class Choice(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "libraries").mkdir()
        self.releases = ["v0.9.0", "v0.17.0", "v0.16.0"]

    def test_github_compare_uses_utf8_even_on_windows(self):
        # GitHub includes commit messages and patch text in its JSON response.
        raw = '{"message":"⚠️"}'.encode("utf-8")

        def output(command, **kwargs):
            return raw.decode(kwargs.get("encoding", "cp1252"))

        with patch.object(subprocess, "check_output", side_effect=output):
            self.assertEqual(json.loads(compilers.gh("api", "compare"))["message"], "⚠️")

    def ask(self, *args):
        if args[:1] == ("api",) and "/compare/" in args[1]:
            # No commit that a test invents is on main.
            return json.dumps({"status": "diverged"})
        if args[:2] == ("release", "list"):
            self.assertIn("--exclude-drafts", args)
            return "\n".join(self.releases)
        return SHA[args[1].partition("/commits/")[2]]

    def resolve(self, side, asked="", tags=()):
        return compilers.resolve(side, asked, self.root, list(tags), self.ask)

    def package(self, slug, **extra):
        folder = self.root / f"libraries/kscript-{slug}"
        folder.mkdir()
        (folder / "kscript.json").write_text(json.dumps(
            dict(name=f"kscript/{slug}", kind="library", version="1.0.0", **extra)))

    def test_main_decides_and_the_newest_release_is_reported(self):
        self.assertEqual(self.resolve("gate"), dict(sha="2" * 40, version="0.17.0", ref="heads/main"))
        self.assertEqual(self.resolve("other"), dict(sha="1" * 40, version="0.17.0", ref="tags/v0.17.0"))

    def test_newest_is_by_version_and_only_a_plain_version_is_a_release(self):
        self.assertEqual(compilers.newest(["v0.9.0", "v0.10.0", "v0.11.0-rc.1", "catalog/99.1"]), "0.10.0")

    def test_no_release_is_an_error_on_both_sides(self):
        self.releases = []
        for side in ("gate", "other"):
            with self.assertRaises(ValueError):
                self.resolve(side)

    def test_an_answer_that_is_no_commit_is_refused(self):
        with self.assertRaises(ValueError):
            compilers.resolve("gate", "", self.root, [], lambda *args: "v1.0.0")

    def test_a_marker_left_in_a_tree_changes_nothing(self):
        for text in ("0.17.0 orm needs the new date type", "soon why", ""):
            (self.root / "needs-newer-kscript.txt").write_text(text)
            with self.subTest(text):
                self.assertEqual(self.resolve("gate")["ref"], "heads/main")
                self.assertEqual(self.resolve("other")["ref"], "tags/v0.17.0")

    def test_the_next_release_moves_the_report_and_not_the_deciding_commit(self):
        self.releases.append("v0.18.0")
        self.assertEqual(self.resolve("gate"), dict(sha="2" * 40, version="0.18.0", ref="heads/main"))
        self.assertEqual(self.resolve("other"), dict(sha="3" * 40, version="0.18.0", ref="tags/v0.18.0"))

    def test_an_unreachable_main_is_refused_and_never_replaced_by_the_release(self):
        def unreachable(*args):
            if args[0] == "api" and args[1].endswith("/commits/heads/main"):
                raise subprocess.CalledProcessError(1, "gh")
            return self.ask(*args)

        with self.assertRaises(subprocess.CalledProcessError):
            compilers.resolve("gate", "", self.root, [], unreachable)
        # A worker does not take the release's commit instead.
        with self.assertRaises(subprocess.CalledProcessError):
            compilers.verify_pin(SHA["tags/v0.17.0"], "refs/heads/main", "push", {}, self.root, unreachable)

    def test_a_branch_asked_for_replaces_the_commit_that_is_tested(self):
        SHA["feat/x"] = "4" * 40
        self.addCleanup(SHA.pop, "feat/x")
        self.assertEqual(self.resolve("gate", "feat/x")["sha"], "4" * 40)

    def verify(self, pin, inputs=None, ref="refs/heads/main", compare={"status": "diverged"}):
        def ask(*args):
            if args[:1] == ("api",) and "/compare/" in args[1]:
                self.assertEqual(args[1], f"repos/orimovo/kscript-lang/compare/{pin}...{SHA['heads/main']}?per_page=1")
                return json.dumps(compare)
            return self.ask(*args)

        payload = {"inputs": inputs, "repository": {"default_branch": "production"}}
        return compilers.verify_pin(pin, ref, "push" if inputs is None else "workflow_dispatch",
                                    payload, self.root, ask)

    def test_discovery_artifact_must_contain_one_exact_pin(self):
        folder = self.root / "compiler-pin"
        folder.mkdir()
        pin = folder / "compiler.sha"
        with self.assertRaises(ValueError):
            compilers.read_pin(self.root)
        for data in (b"x" * 39, b"1" * 40 + b"\n", b"\xff" * 40):
            pin.write_bytes(data)
            with self.assertRaises(ValueError):
                compilers.read_pin(self.root)
        pin.write_bytes(b"2" * 40)
        self.assertEqual(self.verify(compilers.read_pin(self.root)), "2" * 40)
        (folder / "extra").touch()
        with self.assertRaises(ValueError):
            compilers.read_pin(self.root)

    def checkout(self, sha="2" * 40, host_sha=None):
        folder = self.root / "compiler-pin"
        folder.mkdir(exist_ok=True)
        (folder / "compiler.sha").write_text(sha)
        compilers.checkout(self.root, self.root, "refs/heads/main", "push", {}, self.ask, host_sha=host_sha)

    def test_checkout_is_anonymous_shallow_and_detached_at_the_verified_commit(self):
        sha = SHA["heads/main"]
        with patch.dict(os.environ, {"GH_TOKEN": "fixture", "GIT_CONFIG_COUNT": "1", "GIT_DIR": "elsewhere"}), \
                patch("compilers.subprocess.check_output", side_effect=["", "", sha, "", sha]) as git:
            self.checkout(host_sha=sha)
        commands = []
        for call in git.call_args_list:
            command, = call.args
            self.assertEqual(command[0], "git")
            self.assertEqual(call.kwargs["cwd"], self.root / "toolchain")
            self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
            env = call.kwargs["env"]
            self.assertFalse({"GH_TOKEN", "GIT_CONFIG_COUNT", "GIT_DIR"} & env.keys())
            self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
            self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
            self.assertIn(f"core.hooksPath={Path(env['HOME']) / 'no-hooks'}", command)
            self.assertIn("credential.helper=", command)
            self.assertIn("http.followRedirects=false", command)
            args = command[1:]
            while args[0] == "-c":
                args = args[2:]
            commands.append(args)
        self.assertEqual(commands, [
            ["init", "--quiet", "--template="],
            ["fetch", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules",
             "https://github.com/orimovo/kscript-lang.git", sha],
            ["rev-parse", "--verify", "FETCH_HEAD^{commit}"],
            ["checkout", "--quiet", "--detach", "--no-recurse-submodules", sha, "--"],
            ["rev-parse", "--verify", "HEAD"],
        ])

    def compiler_objects(self):
        """Make the same shallow object pack as discovery, without the network."""
        upstream = self.root / "upstream"
        upstream.mkdir()

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=upstream).decode().strip()

        git("init", "--quiet", "--template=")
        for text in ("parent", "child"):
            (upstream / "source").write_bytes(text.encode())
            git("add", "source")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", text)
        sha = git("rev-parse", "HEAD")
        objects = self.root / "objects"
        git("init", "--quiet", "--bare", "--template=", str(objects))
        git("-C", str(objects), "fetch", "-q", "--depth=1", "--no-tags", "--no-recurse-submodules",
            upstream.as_uri(), sha)
        folder = self.root / "compiler-pin"
        folder.mkdir()
        pack = folder / "compiler.pack"
        pack.write_bytes(subprocess.check_output(["git", "pack-objects", "--revs", "--stdout"],
                                                 cwd=objects, input=(sha + "\n").encode()))
        return sha

    def test_shared_pack_checks_out_the_detached_shallow_commit_offline(self):
        sha = self.compiler_objects()
        with patch.dict(SHA, {"heads/main": sha}):
            self.checkout(sha, host_sha=sha)
        target = self.root / "toolchain"
        self.assertEqual((target / "source").read_bytes(), b"child")
        self.assertEqual((target / ".git" / "HEAD").read_text().strip(), sha)
        self.assertEqual((target / ".git" / "shallow").read_text().strip(), sha)
        self.assertFalse((target / ".git" / "FETCH_HEAD").exists())

    def test_preflight_keeps_the_shared_pack_when_main_advances(self):
        pin = self.compiler_objects()
        (self.root / "compiler-pin/compiler.sha").write_bytes(pin.encode("ascii"))

        def ask(*args):
            if args[:1] == ("api",) and "/compare/" in args[1]:
                self.assertEqual(args[1], f"repos/orimovo/kscript-lang/compare/{pin}...{SHA['heads/main']}?per_page=1")
                return json.dumps(dict(status="ahead", base_commit={"sha": pin}, merge_base_commit={"sha": pin}))
            return self.ask(*args)

        for runner in ("linux", "windows"):
            worker = self.root / runner
            worker.mkdir()
            (worker / "libraries").mkdir()
            revision = pin if runner == "linux" else "3" * 40
            with patch.dict(SHA, {"heads/main": revision}):
                compilers.checkout(worker, self.root, "refs/pull/1/merge", "pull_request", {}, ask)
            self.assertEqual((worker / "toolchain/.git/HEAD").read_text().strip(), pin)

    def test_wrong_pack_does_not_replace_the_verified_revision(self):
        self.compiler_objects()
        with self.assertRaises(subprocess.CalledProcessError):
            self.checkout()
        self.assertFalse((self.root / "toolchain" / "source").exists())

    def test_pack_cannot_be_a_link(self):
        folder = self.root / "compiler-pin"
        folder.mkdir()
        (folder / "compiler.pack").symlink_to(self.root / "missing")
        with self.assertRaisesRegex(ValueError, "Invalid compiler discovery artifact"):
            self.checkout()

    def test_host_artifact_must_match_the_verified_revision_before_checkout(self):
        for host in ("", "main", "1" * 40):
            with self.subTest(host=host), patch("compilers.subprocess.check_output") as git:
                with self.assertRaisesRegex(ValueError, "Host artifact"):
                    self.checkout(host_sha=host)
                git.assert_not_called()

    def test_checkout_refuses_untrusted_commit_or_existing_target_before_git(self):
        with patch("compilers.subprocess.check_output") as git:
            with self.assertRaises(ValueError):
                self.checkout("4" * 40)
            target = self.root / "toolchain"
            target.mkdir()
            with self.assertRaises(FileExistsError):
                self.checkout()
            git.assert_not_called()

    def test_checkout_refuses_dangling_toolchain_link(self):
        (self.root / "toolchain").symlink_to(self.root / "absent", target_is_directory=True)
        with patch("compilers.subprocess.check_output") as git, self.assertRaises(FileExistsError):
            self.checkout()
        git.assert_not_called()

    def test_mismatched_fetch_stops_before_checkout(self):
        with patch("compilers.subprocess.check_output", side_effect=["", "", "5" * 40]) as git:
            with self.assertRaisesRegex(ValueError, "Fetched"):
                self.checkout()
        self.assertEqual(git.call_count, 3)

    def test_mismatched_checkout_fails(self):
        with patch("compilers.subprocess.check_output", side_effect=["", "", "2" * 40, "", "5" * 40]):
            with self.assertRaisesRegex(ValueError, "Checked out"):
                self.checkout()

    def test_push_ignores_override_fields_even_on_a_branch(self):
        for ref in ("refs/heads/main", "refs/heads/test"):
            with self.assertRaises(ValueError):
                compilers.verify_pin("6" * 40, ref, "push", {"inputs": {"compiler": "test"}}, self.root, self.ask)

    def test_worker_refuses_what_main_does_not_hold(self):
        for pin in ("main", "a" * 39, "b" * 40 + "\n", "A" * 40, SHA["tags/v0.18.0"]):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                self.verify(pin)

    def test_worker_accepts_main_or_a_proven_ancestor_without_advancing(self):
        self.assertEqual(self.verify("2" * 40), "2" * 40)
        pin = "4" * 40
        proof = dict(status="ahead", base_commit={"sha": pin}, merge_base_commit={"sha": pin})
        self.assertEqual(self.verify(pin, compare=proof), pin)
        for change in (dict(status="diverged"), dict(status="behind"), dict(base_commit={"sha": "5" * 40}),
                       dict(merge_base_commit={"sha": "5" * 40})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.verify(pin, compare={**proof, **change})

    def test_worker_only_permits_overrides_on_a_nonpublishing_manual_branch(self):
        SHA["test"] = "6" * 40
        self.addCleanup(SHA.pop, "test")
        request = dict(compiler="test", stable_editor="false", release_sha="")
        branch = "refs/heads/test"
        pin = "6" * 40
        self.assertEqual(self.verify(pin, request, branch), pin)
        with self.assertRaises(ValueError):
            self.verify("7" * 40, request, branch)
        for invalid in ("test\nsha=other", "test\rsealed", "../test", "test\t"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.verify(pin, dict(request, compiler=invalid), branch)
            with self.assertRaises(ValueError):
                self.resolve("gate", invalid)
        for ref in ("refs/heads/main", "refs/heads/production", "refs/tags/test"):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                self.verify(pin, request, ref)
        for inputs in (None, {}, dict(request, stable_editor="true"), dict(request, release_sha=pin)):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                self.verify(pin, inputs, branch)
        with self.assertRaises(ValueError):
            self.verify("test", request, branch)

    def test_a_published_library_never_drops_out_by_its_range(self):
        self.package("orm", kscript=">=0.18.0")
        with self.assertRaises(ValueError):
            self.resolve("gate", tags=["orm/v0.9.0", "catalog/1.1"])
        # One that no release of the libraries held yet may wait.
        self.resolve("gate", tags=["orm-extra/v0.9.0"])
        self.resolve("other", tags=["orm/v0.9.0"])


def job(workflow, name):
    text = (ROOT / f".github/workflows/{workflow}.yml").read_text()
    return re.search(rf"(?ms)^  {name}:$(.*?)(?=^  [\w-]+:$|\Z)", text)[1]


class Workflows(unittest.TestCase):
    def test_the_resource_scan_overlaps_the_rest_and_both_results_count(self):
        step = yaml.safe_load((ROOT / ".github/workflows/ci-compiler-tests.yml").read_text())["jobs"]["test"]["steps"][-1]
        original = "cargo test --locked --features host,mcp,lsp,debug --test it --"
        filters = ["debug::", "mcp::", "lsp::", "process::", "connect::", "io::"]
        self.assertEqual(step["working-directory"], "toolchain")
        self.assertIn("../tools/compiler_tests.py " + original + " " + " ".join(filters), step["run"])
        # Use a stand-in harness to require overlap and separate the two streams.
        harness = """
from pathlib import Path
import sys, time
filters = sys.argv[2:]
needle = "mcp::server::every_listed_resource_can_be_read"
if filters == [needle]:
    name, other = "scan", "rest"
else:
    assert filters == "debug:: mcp:: lsp:: process:: connect:: io:: --skip".split() + [needle], filters
    name, other = "rest", "scan"
print(name, end="", flush=True)
Path(name).touch()
deadline = time.monotonic() + 5
while not Path(other).exists():
    assert time.monotonic() < deadline
    time.sleep(.01)
print(" finished")
sys.exit(1 if Path("fail-" + name).exists() else 0)
"""
        for fail in (None, "scan", "rest"):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as folder:
                if fail:
                    (Path(folder) / ("fail-" + fail)).touch()
                result = subprocess.run([sys.executable, "-B", ROOT / "tools/compiler_tests.py",
                                         sys.executable, "-c", harness, "--", *filters],
                                        cwd=folder, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, int(bool(fail)), result.stderr)
                self.assertCountEqual(result.stdout.splitlines(), ["scan finished", "rest finished"])

    def test_a_job_with_an_unreleased_compiler_gets_no_key_and_no_write_token(self):
        # Parsed, so that a shared block or permission counts where it is used.
        workflows = {path.name: yaml.safe_load(path.read_text(encoding="utf-8"))
                     for path in (ROOT / ".github/workflows").glob("*.yml")}
        jobs = {(file, name): body for file, spec in workflows.items() for name, body in spec["jobs"].items()}

        def takes_the_compiler(body):
            text = json.dumps(body)
            # Its sources, or a host that another job built from them.
            return ("orimovo/kscript-lang" in text or "tools/compilers.py checkout" in text or any(
                "download-artifact" in step.get("uses", "")
                and re.search("host-linux-x64-|desktop-host-", json.dumps(step.get("with", {})))
                for step in body.get("steps", [])))

        found = {key for key, body in jobs.items() if takes_the_compiler(body)}
        # A caller's rights reach the jobs of the workflow that it calls.
        while True:
            files = {file for file, _ in found}
            callers = {key for key, body in jobs.items()
                       if body.get("uses", "").removeprefix("./.github/workflows/") in files}
            if callers <= found:
                break
            found |= callers
        self.assertLessEqual({("libraries.yml", "host"), ("libraries.yml", "desktop-intel"),
                              ("libraries.yml", "service-relay"), ("quick.yml", "tests")}, found)
        for publisher in ("catalog", "programs", "tag", "publish"):
            self.assertNotIn(("libraries.yml", publisher), found)
        for file, name in sorted(found):
            body, spec = jobs[file, name], workflows[file]
            with self.subTest(workflow=file, job=name):
                # Without either, the repository's own setting would decide.
                rights = body.get("permissions", spec.get("permissions"))
                if rights is None:
                    # A called workflow without its own takes those of the callers, checked here too.
                    self.assertTrue(any(other.get("uses") == f"./.github/workflows/{file}" and key in found
                                        for key, other in jobs.items()))
                else:
                    self.assertIsInstance(rights, dict)
                    self.assertNotIn("write", rights.values())
                self.assertNotIn("environment", body)
                self.assertNotIn("secrets", body)
                self.assertNotIn("secrets.", json.dumps([body, spec.get("env")]))

    def test_the_publisher_records_the_tested_compiler(self):
        catalog = job("libraries", "catalog")
        self.assertIn("TESTED_COMPILER: ${{ needs.discover.outputs.compiler }}", catalog)
        self.assertIn('--tested-compiler "$TESTED_COMPILER"', catalog)


    def test_a_tag_waits_for_every_job_that_the_required_check_waits_for(self):
        def needs(name):
            return set(re.search(r"needs: \[(.*?)\]", job("libraries", name))[1].split(", "))

        waits = needs("tag")
        # The service verifier and program packager must both block a tag.
        self.assertLessEqual({"programs", "services"}, waits)
        self.assertEqual(needs("services"), {"versions", "service-shards", "service-relay", "relay-clock"})
        self.assertIn("mac-packages", waits)
        self.assertEqual(needs("mac-packages"), {"mac-package-host", "mac-package-shards"})
        covered = waits | needs("mac-packages") | needs("programs") | needs("services") | {"discover", "build"}
        self.assertEqual(needs("ci-ok") - covered, set())
        self.assertLessEqual({"services", "cost", "desktop"}, waits)
        self.assertIn("python3 -B examples/relay/check.py ", job("libraries", "service-relay"))

    def test_the_required_run_tolerates_no_failure(self):
        workflow = (ROOT / ".github/workflows/libraries.yml").read_text()
        for tolerance in ("continue-on-error", "!cancelled()"):
            self.assertNotIn(tolerance, workflow)

    def test_the_other_compiler_is_tested_apart_and_stops_nothing(self):
        other = (ROOT / ".github/workflows/other-kscript.yml").read_text()
        self.assertIn("uses: ./.github/workflows/branch.yml", other)
        self.assertIn("tools/compilers.py other", other)
        self.assertIn("pull_request:", other)
        for refused in (": write", "secrets", "environment:", "continue-on-error", "always()",
                        "pull_request_target", "workflow_run"):
            self.assertNotIn(refused, other)
        self.assertIn("workflow_call:", (ROOT / ".github/workflows/branch.yml").read_text())
        # Only this run goes on after a failed test.
        self.assertIn("carry_on: true", other)
        self.assertNotIn("CARRY_ON", (ROOT / ".github/workflows/libraries.yml").read_text())
        self.assertIn("tools/compilers.py gate", job("libraries", "discover"))
        self.assertNotIn("ref: main", job("libraries", "discover"))
        self.assertIn("github.ref_name == github.event.repository.default_branch", job("libraries", "discover"))


if __name__ == "__main__":
    unittest.main()
