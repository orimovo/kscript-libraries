"""tools/test_list.sh, with made-up lists, in the bash of this system."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "tools/test_list.sh"
ROOT = HELPER.parents[1]
sys.path.insert(0, str(HELPER.parent))
# One download of the pinned KScript serves every copy of the tools.
os.environ.setdefault("KSCRIPT_TOOLS_CACHE", str(ROOT / "target/pinned-kscript"))
WORKERS = int(re.search(r"let workers = (\d+)", (ROOT / "tools/service_parts.kscript").read_text())[1])


def plan(rows, *args):
    """What tools/service_parts.kscript prints, as worker by command."""
    done = subprocess.run([shutil.which("bash"), "tools/kscript_tool.sh", "service_parts", "\n".join(rows), *args],
                          cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        raise ValueError(done.stdout + done.stderr)
    return {name: int(worker) for worker, name in (row.split(" ", 1) for row in done.stdout.splitlines())}


class ServiceWorkers(unittest.TestCase):
    def test_isolated_checks_overlap_and_keep_each_assignment_once(self):
        from threading import Barrier
        from unittest.mock import patch
        from scurry_services import run_shard

        first = ["tests/worker_command.py", "tests/worker_deaths.py --only=lost-two-senders",
                 "tests/redis.py", "tests/real_images.py", "tests/unknown.py", "tests/new_projects.py",
                 "tests/new_projects.py --only=postgres", "tests/new_projects.py --only=without-a-store"]
        second = ["tests/new_projects.py --only=matrix-2", "tests/new_projects.py --only=deployments-none",
                  "tests/make_files.py --only=guide", "tests/storage.py --entry storage-plans.test.kscript"]
        meet = Barrier(2, timeout=5)

        def worker(names):
            self.assertIn(names, (first, second))
            meet.wait()
            return dict.fromkeys(names, 1.25)

        with patch.dict(os.environ, STABLE_EDITOR="false"), patch("scurry_services.execute", worker):
            self.assertEqual(run_shard(first + second), dict.fromkeys(first + second, 1.25))

    def test_serial_cases_and_both_worker_failures(self):
        from unittest.mock import patch
        from scurry_services import run_shard

        names = ["tests/worker_command.py", "tests/storage.py"]
        with patch.dict(os.environ, STABLE_EDITOR="true"), patch("scurry_services.execute") as run:
            run_shard(names)
            run.assert_called_once_with(names)
        with patch.dict(os.environ, STABLE_EDITOR="false"):
            with patch("scurry_services.execute") as run:
                run_shard(names[:1])
                run.assert_called_once_with(names[:1])
                with self.assertRaises(ValueError):
                    run_shard(names * 2)
            for failed in names:
                def fail(group):
                    if failed in group:
                        raise subprocess.CalledProcessError(9, "test")
                    return dict.fromkeys(group, 1)

                with self.subTest(failed=failed), patch("scurry_services.execute", fail):
                    with self.assertRaises(subprocess.CalledProcessError):
                        run_shard(names)


class Schedule(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Windows has no mock Docker script")
    def test_parallel_database_deployments_have_separate_tools(self):
        import new_projects
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            tools = []
            for database in new_projects.DATABASES:
                project = Mock(root=Path(tmp) / ("docker-" + database))
                project.run.side_effect = InterruptedError
                with self.assertRaises(InterruptedError):
                    new_projects.fake_docker(project, {}, database)
                tools.append(Path(project.run.call_args.args[4]))
            self.assertEqual(len(set(tools)), len(tools))
            self.assertTrue(all(t.name == "docker" and t.is_file() for t in tools))

    def test_stalled_apt_download_refreshes_indexes_before_install(self):
        import runpy
        from unittest.mock import patch

        install = runpy.run_path(str(ROOT / ".github/actions/apt/install.py"))["install"]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, RUNNER_TEMP=tmp), \
                patch("subprocess.check_output", return_value=""), patch("subprocess.run") as run:
            run.side_effect = [subprocess.CalledProcessError(124, "timeout"), None, None, None]
            install("valgrind")
        probe, refresh, retry, install_cmd = [call.args[0] for call in run.call_args_list]
        self.assertEqual(probe[:5], ["sudo", "timeout", "--kill-after=5s", "30s", "apt-get"])
        self.assertIn("--download-only", probe)
        self.assertIn("update", refresh)
        self.assertEqual(retry, ["sudo", *probe[4:]])
        self.assertEqual(install_cmd, ["sudo", "apt-get", "install", "-y", "--no-install-recommends", "valgrind"])
        self.assertTrue(all(call.kwargs["check"] for call in run.call_args_list))

    def test_service_runners_leave_redis_port_free(self):
        action = (HELPER.parents[1] / ".github/actions/apt/action.yml").read_text()
        self.assertIn("sudo systemctl stop redis-server", action)

    def test_service_plan_accounts_for_the_two_database_workers(self):
        rows = [f"{seconds} {name}" for seconds, name in zip(range(20, 9, -1), "abcdefghijk")]
        later = {name: worker for worker, name in enumerate("abcdefghij", 3)}
        # Workers 1 and 2 start loaded, and stay the lightest until that is more.
        self.assertEqual(plan(rows, "--serverSeconds", "7"), {**later, "k": 1})
        self.assertEqual(plan(rows, "--serverSeconds", "30"), {**later, "k": 12})
        self.assertEqual(plan(rows, "--serverSeconds", "0"), plan(rows))
        with self.assertRaises(ValueError):
            plan(rows, "--serverSeconds", "-1")

    def test_longest_first_and_shared_images_do_not_depend_on_file_order(self):
        rows = ["5 tests/real_images.py", "5 tests/search_server.py --real",
                "8 b", "8 a", "7 c", "3 d", "2 e", "1 f"]
        expected = {"tests/real_images.py": 1, "tests/search_server.py --real": 1,
                    "a": 2, "b": 3, "c": 4, "d": 5, "e": 6, "f": 7}
        self.assertEqual(plan(rows), expected)
        self.assertEqual(plan(reversed(rows)), expected)
        with self.assertRaises(ValueError):
            plan(rows + ["9 a"])


@unittest.skipIf(sys.platform == "win32", "The exit statuses in question are those of the old bash of macOS")
class Lists(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "tools").mkdir()
        (self.root / "tests").mkdir()
        shutil.copy2(HELPER, self.root / "tools")
        note = "import sys\nwith open('ran', 'a') as file: print(sys.argv[0], file=file)\n"
        for name in ("worker_deaths", "workers", "other", "client_waits", "ai_slow", "real_images", "search_server",
                     "new_projects", "make_files", "readme_examples", "database_command", "portable", "client_web"):
            (self.root / f"tests/{name}.py").write_text(note, encoding="utf-8")
        (self.root / "tests/bad.py").write_text("raise SystemExit(7)\n", encoding="utf-8")

    def run_list(self, lines, part="", carry="", said=None, ecosystem=""):
        """The exit status of a list with these lines, and the tests that ran."""
        (self.root / "list.sh").write_text(f"set -euo pipefail\nsource tools/test_list.sh\n{lines}\nlist_slowest\n", encoding="utf-8")
        (self.root / "ran").unlink(missing_ok=True)
        env = {"PATH": os.environ["PATH"], "KSCRIPT_TEST_PART": part, "KSCRIPT_TEST_CARRY_ON": carry,
               "ECOSYSTEM_OUTPUT": ecosystem, "KSCRIPT_TOOLS_CACHE": os.environ["KSCRIPT_TOOLS_CACHE"]}
        done = subprocess.run(["bash", "list.sh"], cwd=self.root, env=env, capture_output=True, timeout=60)
        if said is not None:
            said.append(done.stderr.decode())
        ran = self.root / "ran"
        return done.returncode, ran.read_text(encoding="utf-8").split() if ran.exists() else []

    def test_asking_for_a_test_follows_the_selection_and_runs_nothing(self):
        ask = ("if list_selects -B tests/real_images.py; then echo yes >> ran; else echo no >> ran; fi\n"
               "python3 -B tests/other.py")
        self.assertEqual(self.run_list(ask), (0, ["yes", "tests/other.py"]))
        self.assertEqual(self.run_list(ask, "queues"), (1, ["yes"]))
        self.assertEqual(self.run_list(ask, "rest"), (0, ["no", "tests/other.py"]))

    def test_images_are_fetched_by_digest_and_a_failure_is_reported(self):
        from unittest.mock import patch
        import pull_images

        with patch("subprocess.run") as run:
            self.assertEqual(pull_images.main(), 0)
            fetched = [call.args[0][-1] for call in run.call_args_list]
            pinned = [image for _, image in pull_images.PROVIDERS] + [pull_images.UBUNTU]
            self.assertCountEqual(fetched, pinned)
            run.side_effect = subprocess.CalledProcessError(1, "docker")
            self.assertEqual(pull_images.main(), 1)
            run.reset_mock()
            for refused in ([], ["docker.io/library/redis:latest"]):
                with self.assertRaises(ValueError):
                    pull_images.main(refused)
            run.assert_not_called()

    def test_mac_package_shards_cover_the_measured_commands(self):
        from scurry_packages import PACKAGES, inventory
        from unittest.mock import patch
        # Original successful macOS package job 161239982337.
        seed = json.loads((HELPER.parent.parent / ".scurry/packages.json").read_text())
        with patch.dict(os.environ, RUNNER_OS="macOS"):
            names = inventory(PACKAGES)
        self.assertTrue(seed.keys() <= names.keys(), seed.keys() - names.keys())
        self.assertIn("tests/ide/check.py --editor", names)
        self.assertIn("tests/library_examples.py", names)

    def test_package_host_bundle_preserves_executables_and_refuses_paths(self):
        from scurry_packages import bundle, install
        import tarfile
        archive, target = self.root / "archive", self.root / "target"
        for name in ("kscript", "kscript-helper", "kscript.d"):
            binary = self.root / name
            binary.write_text(name)
            binary.chmod(0o755)
        bundle(archive, self.root)
        install(archive, target)
        self.assertCountEqual([path.name for path in target.iterdir()], ["kscript", "kscript-helper"])
        for path in target.iterdir():
            self.assertEqual(path.read_text(), path.name)
            self.assertTrue(os.access(path, os.X_OK))
        with tarfile.open(archive, "w") as out:
            out.add(self.root / "kscript", arcname="../kscript-escape")
            out.add(self.root / "kscript", arcname="kscript")
        with self.assertRaises(ValueError):
            install(archive, self.root / "other")

    def test_nested_tests_do_not_inherit_the_outer_shard(self):
        (self.root / "tests/other.py").write_text(
            'import os\nassert "KSCRIPT_SERVICE_SELECTION" not in os.environ\n'
            'assert "KSCRIPT_SERVICE_TIMINGS" not in os.environ\n')
        (self.root / "selected").write_text("tests/other.py\n")
        env = dict(os.environ, KSCRIPT_SERVICE_SELECTION="selected", KSCRIPT_SERVICE_TIMINGS="report")
        subprocess.run(["bash", "-c", "source tools/test_list.sh; python3 -B tests/other.py"],
                       cwd=self.root, env=env, check=True)
        self.assertEqual((self.root / "report").read_text().split("\t")[1], "tests/other.py\n")

    def test_scurry_selects_only_assigned_commands_and_rejects_failure(self):
        selected, timings = self.root / "selected", self.root / "timings"
        commands = """export KSCRIPT_SERVICE_SELECTION=selected KSCRIPT_SERVICE_TIMINGS=timings
python3 -B tests/other.py
python3 -B tests/bad.py
python3 -B tests/worker_deaths.py"""
        selected.write_text("tests/other.py\ntests/worker_deaths.py\n")
        wanted = ["tests/other.py", "tests/worker_deaths.py"]
        self.assertEqual(self.run_list(commands), (0, wanted))
        self.assertEqual([row.split("\t")[1] for row in timings.read_text().splitlines()], wanted)
        selected.write_text("tests/bad.py\n")
        self.assertEqual(self.run_list(commands), (7, []))
        self.assertNotIn("bad.py", timings.read_text())

    def test_scurry_inventory_covers_the_service_list_and_all_generator_cases(self):
        sys.path.insert(0, str(HELPER.parent))
        self.addCleanup(sys.path.pop, 0)
        from unittest.mock import patch
        from scurry_services import inventory, run_shard
        root = HELPER.parent.parent
        names = set(inventory())
        # Check real discovered commands as well as synthetic assignments.
        with patch.dict(os.environ, STABLE_EDITOR="false"), \
                patch("scurry_services.execute", side_effect=lambda group: dict.fromkeys(group, 1)) as run:
            self.assertEqual(set(run_shard(sorted(names))), names)
        self.assertEqual(run.call_count, 2)
        self.assertCountEqual([name for call in run.call_args_list for name in call.args[0]], names)
        # The historical timings pin the 99 original commands, including all
        # storage entries. New checks are discovered without a timing sample.
        seed = json.loads((root / ".scurry/services.json").read_text())
        self.assertTrue(seed.keys() <= names, seed.keys() - names)
        # Every part that a long script names is a command of its own, and none is lost.
        for script, count in (("make_files", 32), ("new_projects", 17), ("worker_deaths", 37),
                              ("worker_command", 3)):
            path = f"tests/{script}.py"
            listed = subprocess.check_output([sys.executable, "-B", path, "--list"], cwd=root, text=True).split()
            self.assertEqual(len(listed), count, path)
            found = {name for name in names if name.startswith(path)}
            self.assertEqual(found, {f"{path} --only={part}" for part in listed})
            if script == "worker_command":
                self.assertEqual(listed, ["sqlite", "postgres", "redis"])
                self.assertTrue(all(seed[name] > 0 for name in found))
        self.assertIn("tests/storage.py --entry storage-claim.test.kscript --nested-loops", names)
        self.assertIn("tests/real_images.py", names)
        self.assertIn("tests/search_server.py --real", names)

    def test_worker_command_parts_cover_the_same_stores_and_fail_when_missing(self):
        from unittest.mock import patch
        from worker_command import selected_places

        postgres = "postgresql://localhost/kscript_test"
        redis = "redis://localhost/2"
        with patch.dict(os.environ, KSCRIPT_TEST_REDIS=redis):
            all_stores = selected_places(self.root, [postgres], None)
            self.assertEqual(all_stores, [self.root, postgres, redis])
            for part, place in zip(("sqlite", "postgres", "redis"), all_stores):
                self.assertEqual(selected_places(self.root, [postgres], part), [place])
        no_worker = [sys.executable, "-B", "tests/worker_command.py", "/usr/bin/false", "unused"]
        self.assertEqual(subprocess.run(no_worker, cwd=ROOT, capture_output=True).returncode, 0)
        self.assertNotEqual(subprocess.run(no_worker + ["--only=sqlite"], cwd=ROOT, capture_output=True).returncode, 0)
        with patch.dict(os.environ, KSCRIPT_TEST_REDIS=""):
            self.assertEqual(selected_places(self.root, [], None), [self.root])
            for part in ("postgres", "redis"):
                with self.assertRaises(SystemExit):
                    selected_places(self.root, [], part)

    def test_the_parts_together_run_every_test_once(self):
        names = ["tests/real_images.py", "tests/other.py", "tests/search_server.py", "tests/client_waits.py",
                 "tests/ai_slow.py", "tests/worker_deaths.py", "tests/workers.py", "tests/new_projects.py",
                 "tests/make_files.py", "tests/readme_examples.py", "tests/database_command.py",
                 "tests/portable.py", "tests/client_web.py"]
        lines = "\n".join(f"python3 -B {name}" for name in names)
        parts = {
            "deaths": ["tests/ai_slow.py", "tests/worker_deaths.py", "tests/portable.py", "tests/client_web.py"],
            "generators": ["tests/new_projects.py", "tests/make_files.py", "tests/database_command.py"],
            "queues": ["tests/real_images.py", "tests/search_server.py", "tests/client_waits.py", "tests/workers.py",
                       "tests/readme_examples.py"],
            "rest": ["tests/other.py"],
        }
        for part, expected in parts.items():
            self.assertEqual(self.run_list(lines, part), (0, expected), part)
        self.assertCountEqual(sum(parts.values(), []), names)
        self.assertEqual(self.run_list(lines), (0, names))
        # The language repo still calls the original three parts.
        recorded = []
        for part in ("deaths", "queues", "rest"):
            code, ran = self.run_list(lines, part, ecosystem=".")
            self.assertEqual(code, 0)
            recorded.extend(ran)
        self.assertCountEqual(recorded, names)

    def test_weighted_workers_cover_the_exact_service_invocations(self):
        # Record the real script calls without starting databases or containers.
        for name in ("kscript_tool.sh", "service_parts.kscript", "service_times.txt"):
            shutil.copy2(HELPER.with_name(name), self.root / "tools")
        services = HELPER.with_name("test_services.sh").read_text()
        before = services[services.index("python3 -B tests/provider_dispatch.py"):services.index("\n", services.index("python3 -B tests/adapter_integrity.py")) + 1]
        after = services[services.index("python3 -B tests/storage.py"):services.index('exit "$images"')]
        script = """
cli=host service=provider KSCRIPT_CATALOG=catalog KSCRIPT_TEST_POSTGRES=socket
docker() { :; }
redis-server() { :; }
list_python3() { local IFS=,; echo "$*" >> ran; }
python3 -B tests/not_yet_timed.py
""" + before + after
        code, expected = self.run_list(script)
        self.assertEqual(code, 0)
        self.assertIn("-B,tests/not_yet_timed.py", expected)
        combined = []
        for worker in range(1, WORKERS + 1):
            code, commands = self.run_list(script, str(worker))
            self.assertEqual(code, 0, worker)
            self.assertEqual("-B,tests/not_yet_timed.py" in commands, worker == 1)
            self.assertEqual(any("real_images.py" in cmd for cmd in commands),
                             any("search_server.py" in cmd for cmd in commands))
            combined.extend(commands)
        self.assertCountEqual(combined, expected)
        self.assertFalse((self.root / "target/pinned-kscript").exists(), "The nested tool ignored the shared cache")
        self.assertEqual(self.run_list("python3 -B tests/bad.py", "1")[0], 7)
        self.assertEqual(self.run_list(script, str(WORKERS + 1))[0], 2)

    def test_ecosystem_keeps_the_two_generators_apart(self):
        lines = ("python3 -B tests/make_files.py\npython3 -B tests/new_projects.py\n"
                 "python3 -B tests/client_waits.py\npython3 -B tests/readme_examples.py")
        self.assertEqual(self.run_list(lines, "deaths", ecosystem="."), (0, ["tests/make_files.py", "tests/client_waits.py"]))
        self.assertEqual(self.run_list(lines, "queues", ecosystem="."), (0, ["tests/new_projects.py"]))
        self.assertEqual(self.run_list(lines, "rest", ecosystem="."), (0, ["tests/readme_examples.py"]))

    def test_service_pairs_keep_every_command_and_propagate_failures(self):
        # Run the actual list after database setup with a recording Python.
        services = HELPER.with_name("test_services.sh").read_text()
        tail = services[services.index("python3 -B tests/database_command.py"):services.index('exit "$images"')]
        stub = """
cli=host service=provider KSCRIPT_TEST_POSTGRES=socket
redis=(python3 -B tests/redis_server.py python3 -B)
list_python3() {
  local IFS=,
  echo "$*" >> ran
  local test=$2
  if [[ "$test" == tests/redis_server.py ]]; then test=$5; fi
  if [[ "$test" == tests/database_command.py ]]; then
    [[ "$KSCRIPT_TEST_POSTGRES" == socket ]] || return 9
  elif [[ "$test" == tests/make_files.py ]]; then
    [[ -z "${KSCRIPT_TEST_POSTGRES:-}" && "$5" == socket ]] || return 9
  fi
  if [[ "$test" == "$first" || "$test" == "$second" ]]; then
    touch "$test.started"
    for ((i=0; i<200; i++)); do
      if [[ -f "$first.started" && -f "$second.started" ]]; then break; fi
      sleep 0.01
    done
    [[ "$i" -lt 200 ]] || return 8
  fi
  [[ "$test" != "$fail" ]] || return 7
}
"""
        def run(part, fail="", ecosystem="", first="", second=""):
            setup = f"fail={fail} first={first} second={second}\n"
            return self.run_list(setup + stub + tail, part, ecosystem=ecosystem)

        code, all_args = run("")
        self.assertEqual(code, 0)
        combined = []
        for part in ("deaths", "generators", "queues", "rest"):
            code, args = run(part)
            self.assertEqual(code, 0)
            if part == "generators":
                self.assertIn("tests/database_command.py", args[0])
            combined.extend(args)
        self.assertCountEqual(combined, all_args)
        for part, left, right in (("generators", "make_files", "new_projects"),
                                  ("queues", "schedule", "readme_examples"),
                                  ("queues", "client_waits", "worker_command"), ("rest", "mail_smtp", "rooms")):
            first, second = f"tests/{left}.py", f"tests/{right}.py"
            with self.subTest(pair=(left, right)):
                self.assertEqual(run(part, first=first, second=second)[0], 0)
                self.assertEqual(run(part, first)[0], 7)
                self.assertEqual(run(part, second)[0], 7)
        code, serial = run("queues", ecosystem=".")
        self.assertEqual(code, 0)
        self.assertLess(next(i for i, cmd in enumerate(serial) if "tests/schedule.py" in cmd),
                        next(i for i, cmd in enumerate(serial) if "tests/worker_command.py" in cmd))
        self.assertNotIn("tests/readme_examples.py", " ".join(serial))

    def test_packages_overlap_and_both_times_are_kept(self):
        for name, peer in (("build", "web"), ("web", "build")):
            (self.root / f"tests/{name}.py").write_text(f"""
from pathlib import Path
import time
Path("{name}").touch()
for _ in range(500):
    if Path("{peer}").exists():
        break
    time.sleep(0.01)
else:
    raise SystemExit(8)
""", encoding="utf-8")
        said = []
        self.assertEqual(self.run_list("list_packages cli tests/build.py tests/web.py", said=said), (0, []))
        slowest = said[0].split("The slowest tests:")[1]
        for name in ("web", "build"):
            self.assertIn(f"tests/{name}.py", slowest)

    def test_either_package_can_fail_and_carry_on_still_reports_both(self):
        for pair in ("bad other", "other bad", "bad bad"):
            lines = "list_packages cli " + " ".join(f"tests/{name}.py" for name in pair.split())
            self.assertEqual(self.run_list(lines)[0], 7)
        said = []
        lines = "list_packages cli tests/bad.py tests/bad.py tests/other.py"
        self.assertEqual(self.run_list(lines, carry="1", said=said), (1, ["tests/other.py"]))
        self.assertEqual(said[0].split("Failed tests:\n")[1].split(), ["tests/bad.py"] * 2)
        self.assertEqual(self.run_list("ECOSYSTEM_OUTPUT=. list_packages cli tests/other.py tests/workers.py"),
                         (0, ["tests/workers.py", "tests/other.py"]))

    def test_later_package_groups_keep_earlier_failures_and_times(self):
        lines = ("list_packages cli tests/bad.py tests/other.py\n"
                 "list_packages cli tests/workers.py tests/client_waits.py")
        said = []
        code, ran = self.run_list(lines, carry="1", said=said)
        self.assertEqual(code, 1)
        self.assertCountEqual(ran, ["tests/other.py", "tests/workers.py", "tests/client_waits.py"])
        times, failures = said[0].split("The slowest tests:\n")[1].split("Failed tests:\n")
        self.assertCountEqual([line.split()[-1] for line in times.splitlines()], [*ran, "tests/bad.py"])
        self.assertEqual(failures.split(), ["tests/bad.py"])

    def test_a_failure_ends_the_list_with_its_status(self):
        self.assertEqual(self.run_list("python3 -B tests/bad.py\npython3 -B tests/other.py"), (7, []))

    def test_carried_on_every_test_runs_and_the_list_still_fails(self):
        said = []
        lines = "python3 -B tests/bad.py\npython3 -B tests/workers.py\npython3 -B tests/bad.py --again\npython3 -B tests/other.py"
        code, ran = self.run_list(lines, carry="1", said=said)
        self.assertEqual((code, ran), (1, ["tests/workers.py", "tests/other.py"]))
        # Each failed test is named where the list ends.
        self.assertEqual(said[0].split("Failed tests:\n")[1].split(), ["tests/bad.py", "tests/bad.py", "--again"])
        self.assertEqual(self.run_list("python3 -B tests/other.py", carry="1"), (0, ["tests/other.py"]))
        # tools/test_services.sh names its failures from a trap, and ends itself.
        ending = """trap 'code=$?; list_slowest || code=1; exit "$code"' EXIT\npython3 -B tests/bad.py\nexit 0"""
        self.assertEqual(self.run_list(ending, carry="1"), (1, []))

    def test_carried_on_a_failure_in_a_subshell_still_fails_the_list(self):
        # Also when no test ran outside one.
        self.assertEqual(self.run_list("(python3 -B tests/bad.py)", carry="1"), (1, []))
        for line in ("(python3 -B tests/bad.py)", 'x="$(python3 -B tests/bad.py)"', "python3 -B tests/bad.py | cat"):
            with self.subTest(line):
                self.assertEqual(self.run_list(f"{line}\npython3 -B tests/other.py", carry="1"), (1, ["tests/other.py"]))

    def test_carried_on_a_list_that_the_shell_cannot_finish_still_fails(self):
        code, _ = self.run_list('python3 -B tests/other.py\necho "$unset_name"', carry="1")
        self.assertNotEqual(code, 0)

    def test_a_list_that_the_shell_cannot_finish_fails(self):
        # With a trap on EXIT, the old bash of macOS ends such a list with success.
        for line in ('echo "$unset_name"', "echo ${other.name}"):
            with self.subTest(line):
                code, _ = self.run_list(f"python3 -B tests/other.py\n{line}\npython3 -B tests/workers.py")
                self.assertNotEqual(code, 0)

    def test_a_part_that_runs_nothing_or_is_not_known_fails(self):
        self.assertNotEqual(self.run_list("python3 -B tests/other.py", "deaths")[0], 0)
        self.assertNotEqual(self.run_list("python3 -B tests/other.py", "fast"), (0, ["tests/other.py"]))


class MissingRuntime(unittest.TestCase):
    def test_only_the_missing_target_is_offline_and_its_error_must_match(self):
        from unittest.mock import patch
        import app_program

        kept = {"cwd": ROOT, "env": {"KSCRIPT_HOME": "home"}}
        command = ["kscript", "build", "--app"]
        diagnostic = {"code": "KS_APP", "message": "There is no KScript runtime for amiga here"}
        with patch.object(app_program, "run") as run:
            run.return_value = (3, json.dumps({"diagnostics": [diagnostic]}), "")
            app_program.missing_runtime(kept, command, "parts")
            run.assert_called_once_with([*command, "--parts", "parts", "--target", "amiga"],
                                        cwd=ROOT, env={"KSCRIPT_HOME": "home", "KSCRIPT_NO_DOWNLOADS": "1"})
            self.assertEqual(kept["env"], {"KSCRIPT_HOME": "home"})
            for change in ({"code": "KS_IO"}, {"message": "Broken manifest"}):
                run.return_value = (3, json.dumps({"diagnostics": [diagnostic | change]}), "")
                with self.assertRaises(AssertionError):
                    app_program.missing_runtime(kept, command, "parts")


@unittest.skipIf(sys.platform == "win32", "The stand-ins are shell scripts")
class Windows(unittest.TestCase):
    """tools/test_windows.sh with stand-ins for cargo and python."""

    TESTS = ["app_files.py", "window_program.py", "app_program.py", "desktop_editor.py", "desktop_samples.py"]

    def run_windows(self, carry, failing, system="macOS"):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tools").mkdir()
            (root / "bin").mkdir()
            (root / "target-artifacts").mkdir()
            for window in ("kscript-desktop-macos-arm64", "kscript-desktop-macos-arm64.exe"):
                (root / "target-artifacts" / window).write_text("")
            shutil.copy2(HELPER.parent / "test_windows.sh", root / "tools")
            python = ('#!/bin/sh\ncase "$2" in tests/*) echo "${2#tests/}" >> ran;; esac\n'
                      f'case "$2" in tests/{failing}) exit 7;; esac\n')
            for name, text in (("cargo", "#!/bin/sh\n"), ("python3", python), ("python", python)):
                (root / "bin" / name).write_text(text, encoding="utf-8")
                (root / "bin" / name).chmod(0o755)
            env = {"PATH": f"{root / 'bin'}:/usr/bin:/bin", "RUNNER_OS": system, "KSCRIPT_TEST_CARRY_ON": carry}
            done = subprocess.run(["bash", "tools/test_windows.sh", "macos-arm64"], cwd=root, env=env,
                                  capture_output=True, timeout=60)
            return done.returncode, (root / "ran").read_text(encoding="utf-8").split()

    def test_prepare_display_before_binary_and_install_once(self):
        for platform, place, package in [
            ("windows-x64", "ucrt64", "mingw-w64-ucrt-x86_64-mesa"),
            ("windows-arm64", "clangarm64", "mingw-w64-clang-aarch64-mesa"),
            ("linux-arm64", "", ""),
        ]:
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                script = (HELPER.parent / "test_windows.sh").read_text()
                (root / "run").write_text(script.replace("/c/", "./c/"))
                env = {"PATH": f"{root}:/usr/bin:/bin", "RUNNER_OS": "Windows" if place else "Linux"}
                install = 'echo "$*" >> installs; exit "${FAIL:-0}"'
                for name, body in {
                    "sudo": install, "c/msys64/usr/bin/pacman.exe": install,
                    "cygpath": "echo gl", "xvfb-run": "exit 0", "python3": "exit 0", "python": "exit 0",
                }.items():
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("#!/bin/sh\n" + body + "\n")
                    path.chmod(0o755)
                cmd = ["bash", "run", platform]
                failure = subprocess.run([*cmd, "--prepare"], env={**env, "FAIL": "8"}, cwd=root, timeout=10)
                self.assertEqual(failure.returncode, 8)
                log = root / "installs"
                log.write_text("")
                subprocess.run([*cmd, "--prepare"], cwd=root, env=env, timeout=10, check=True)
                before = log.read_text()
                if place:
                    self.assertEqual(before.splitlines(), [f"-Sy --noconfirm --needed {package}"])
                else:
                    self.assertEqual(len(before.splitlines()), 2)
                    self.assertIn("apt-get install", before)
                    self.assertIn("xvfb", before)
                ext = ".exe" if place else ""
                for path in (f"target-artifacts/kscript-desktop-{platform}{ext}", "toolchain/target/debug/kscript" + ext,
                             f"c/msys64/{place}/bin/mesa.dll", "c/Windows/System32/version.dll"):
                    (root / path).parent.mkdir(parents=True, exist_ok=True)
                    (root / path).touch()
                subprocess.run([*cmd, "--prebuilt", "--prepared"], cwd=root, env=env, timeout=10, check=True)
                self.assertEqual(log.read_text(), before)
                if place:
                    self.assertTrue((root / "target/gl/mesa.dll").exists())

    def test_prebuilt_windows_overlaps_files_with_mesa_and_waits_for_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = (HELPER.parent / "test_windows.sh").read_text()
            (root / "run").write_text(script.replace("/c/", "./c/"))
            for path in ("toolchain/target/debug/kscript.exe", "target-artifacts/kscript-desktop-windows-x64.exe",
                         "c/msys64/ucrt64/bin/mesa.dll", "c/Windows/System32/version.dll"):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).touch()
            for name, body in {
                "python": """echo "$2" >> ran
if [ "$2" = tests/app_files.py ]; then
  for i in $(seq 1 100); do
    if [ -e mesa ]; then exit 7; fi
    sleep 0.02
  done
  exit 8
fi""",
                "c/msys64/usr/bin/pacman.exe": "touch mesa",
                "cygpath": "echo gl",
            }.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("#!/bin/sh\n" + body + "\n")
                path.chmod(0o755)
            env = {"PATH": f"{root}:/usr/bin:/bin", "RUNNER_OS": "Windows"}
            result = subprocess.run(["bash", "run", "windows-x64", "--prebuilt"], env=env, cwd=root, timeout=10)
            self.assertEqual(result.returncode, 7)
            self.assertCountEqual((root / "ran").read_text().split(),
                                  ["tests/" + name for name in self.TESTS if name != "desktop_editor.py"])

    def test_linux_file_checks_overlap_windows_and_propagate_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for path in ("target-artifacts/kscript-desktop-linux-x64", "toolchain/target/debug/kscript"):
                (root / path).parent.mkdir(parents=True)
                (root / path).touch()
            for name, script in {
                "sudo": "exit 0",
                "xvfb-run": """if [ "$2" = -n ]; then
  test "$3" = 170 && test "$8" = tests/app_files.py || exit 9
  shift 2
fi
shift 3
exec "$@" """,
                "python3": """case "$2" in tests/*) echo "${2#tests/}" >> ran;; esac
if [ "$2" = tests/app_files.py ]; then
  for i in $(seq 1 100); do
    if [ -e opened ]; then exit 7; fi
    sleep 0.02
  done
  exit 8
fi
if [ "$2" = tests/window_program.py ]; then touch opened; fi""",
            }.items():
                command = root / name
                command.write_text("#!/bin/sh\n" + script + "\n")
                command.chmod(0o755)
            env = {"PATH": f"{root}:/usr/bin:/bin", "RUNNER_OS": "Linux"}
            result = subprocess.run(["bash", HELPER.parent / "test_windows.sh", "linux-x64", "--prebuilt"],
                                    cwd=root, env=env, timeout=10)
            self.assertEqual(result.returncode, 7)
            self.assertCountEqual((root / "ran").read_text().split(), self.TESTS)

    def test_intel_build_then_run_uses_the_same_tests_and_one_compiler_build(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "target-artifacts").mkdir()
            (root / "target-artifacts/kscript-desktop-macos-x64").touch()
            cargo = root / "cargo"
            cargo.write_text("#!/bin/sh\necho cargo >> ran\nmkdir -p toolchain/target/debug\ntouch toolchain/target/debug/kscript\n")
            cargo.chmod(0o755)
            python = root / "python3"
            python.write_text('#!/bin/sh\ncase "$2" in tests/*) echo "${2#tests/}" >> ran;; esac\n'
                              'if [ "$2" = tests/app_files.py ]; then sleep 0.1; touch finished; fi\n'
                              'if [ "$2" = "$FAIL" ]; then exit 7; fi\n')
            python.chmod(0o755)
            env = {"PATH": f"{root}:/usr/bin:/bin", "RUNNER_OS": "macOS"}
            cmd = ["bash", HELPER.parent / "test_windows.sh", "macos-x64"]
            self.assertNotEqual(subprocess.run([*cmd, "--prebuilt"], cwd=root, env=env, capture_output=True).returncode, 0)
            subprocess.run([*cmd, "--build-only"], cwd=root, env=env, check=True)
            self.assertEqual((root / "ran").read_text().split(), ["cargo"])
            subprocess.run([*cmd, "--prebuilt"], cwd=root, env=env, check=True)
            commands = (root / "ran").read_text().split()
            self.assertCountEqual(commands, ["cargo", *self.TESTS])
            self.assertEqual([c for c in commands if c != "app_files.py"], ["cargo", *self.TESTS[1:]])
            for fail in ("tests/app_files.py", "tests/desktop_samples.py"):
                (root / "finished").unlink()
                result = subprocess.run([*cmd, "--prebuilt"], cwd=root, env=env | {"FAIL": fail}, timeout=10)
                self.assertTrue((root / "finished").exists())
                self.assertEqual(result.returncode, 7)
            self.assertTrue(os.access(root / "toolchain/target/debug/kscript", os.X_OK))

    def test_native_window_requires_lint_tests_and_release_before_staging(self):
        for platform in ("linux-x64", "linux-arm64", "macos-x64", "macos-arm64", "windows-x64", "windows-arm64"):
            for fail in ("clippy", "test", "build", ""):
                with self.subTest(platform=platform, fail=fail):
                    self.check_window(platform, fail)

    def test_linux_window_preflight_and_split_modes(self):
        for mode, option, expected in [
            ("save", "", ["build"]),
            ("restored", "", ["clippy", "test", "glibc"]),
            ("restored", "--build-only", ["glibc"]),
            ("", "--check-only", ["clippy", "test"]),
            ("", "--build-only", ["build", "glibc"]),
        ]:
            with self.subTest(mode=mode, option=option), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "tools").mkdir()
                (root / "prebuilt-native").mkdir()
                (root / "prebuilt-native/kscript-desktop-linux-x64").touch()
                cargo = root / "cargo"
                cargo.write_text('#!/bin/sh\necho "$1" >> ran\n')
                cargo.chmod(0o755)
                (root / "tools/debian12.sh").write_text(
                    'echo build >> ran\nmkdir -p target/window/release\ntouch target/window/release/kscript-desktop\n')
                (root / "tools/debian12_check.sh").write_text('test -f "$1" && echo glibc >> ran\n')
                env = {"PATH": f"{root}:/usr/bin:/bin", "RUNNER_OS": "Linux",
                       "RUSTUP_TOOLCHAIN": "1.95.0", "NATIVE_MODE": mode}
                subprocess.run(["bash", HELPER.parent / "window_program.sh", "linux-x64", option],
                               cwd=root, env=env, timeout=10, check=True)
                self.assertCountEqual((root / "ran").read_text().split(), expected)
                self.assertEqual((root / "target-artifacts/kscript-desktop-linux-x64").exists(),
                                 option != "--check-only")

    def check_window(self, platform, fail):
        windows = platform.startswith("windows-")
        linux = platform.startswith("linux-")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cargo = root / "cargo"
            cargo.write_text("""#!/bin/sh
echo "$1" >> ran
if [ "$1" = build ] || [ "$1" = clippy ]; then
  touch "$1"
  for i in $(seq 1 200); do
    [ -f clippy ] && [ -f build ] && break
    sleep 0.01
  done
  [ -f clippy ] && [ -f build ] || exit 8
fi
if [ "$1" = build ]; then
  mkdir -p target/window/release
  touch "target/window/release/kscript-desktop$EXT"
fi
if [ "$1" = "$FAIL" ]; then exit 7; fi
""")
            cargo.chmod(0o755)
            env = {"PATH": f"{root}:/usr/bin:/bin", "RUNNER_OS": "Windows" if windows else "macOS",
                   "FAIL": fail, "EXT": ".exe" if windows else ""}
            if linux:
                env.update(RUNNER_OS="Linux", RUSTUP_TOOLCHAIN="1.95.0")
                (root / "tools").mkdir()
                (root / "tools/debian12.sh").write_text("""set -eu
[[ $RUSTUP_TOOLCHAIN == "" && "$*" == "cargo +1.95.0 build --locked --release --manifest-path desktop/Cargo.toml --target-dir target/window" ]] || exit 9
echo debian >> ran
shift 2
cargo "$@"
""")
                (root / "tools/debian12_check.sh").write_text('test -f "$1" && echo glibc >> ran\n')
            result = subprocess.run(["bash", HELPER.parent / "window_program.sh", platform],
                                    cwd=root, env=env, timeout=10)
            self.assertEqual(result.returncode, 7 if fail else 0)
            expected = ["clippy", "build"] if fail == "clippy" else ["clippy", "test", "build"]
            if linux:
                expected.append("debian")
                if not fail:
                    expected.append("glibc")
            self.assertCountEqual((root / "ran").read_text().split(), expected)
            self.assertEqual((root / f"target-artifacts/kscript-desktop-{platform}{env['EXT']}").exists(), not fail)

    def test_the_first_failure_ends_it_unless_it_carries_on(self):
        self.assertEqual(self.run_windows("", "app_files.py"), (7, ["app_files.py"]))
        for failing in (self.TESTS[0], self.TESTS[-1]):
            with self.subTest(failing):
                self.assertEqual(self.run_windows("1", failing), (7, self.TESTS))
        self.assertEqual(self.run_windows("1", "none"), (0, self.TESTS))

    @unittest.skipIf(Path("/c/msys64").exists(), "This computer can open a window")
    def test_a_failure_stays_when_no_window_can_be_opened(self):
        self.assertEqual(self.run_windows("1", "app_files.py", "Windows"), (7, ["app_files.py"]))


if __name__ == "__main__":
    unittest.main()
