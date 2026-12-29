"""The programs a branch's service tests may restore, and how the tests are shared out."""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import service_cache  # noqa: E402

ENV = {"ImageOS": "ubuntu24", "ImageVersion": "1", "RUNNER_ARCH": "X64"}


def keys(compiler="a" * 40, services="1", lock=True, rust="1", env=ENV):
    def run(root, *args):
        if args[:2] == ("git", "rev-parse"):
            return compiler + "\n"
        if args[-1] == "services":
            tree = f"100644 blob {services}\tservices/src/main.rs\n"
            return tree + (f"100644 blob {services}\tservices/Cargo.lock\n" if lock else "")
        if args[0] == "git":
            return ""
        return rust

    return service_cache.keys(ROOT, env, run)


class Keys(unittest.TestCase):
    def test_every_input_makes_another_key(self):
        first = keys()
        self.assertEqual(first, keys())
        for changed in (keys(compiler="b" * 40), keys(env=dict(ENV, ImageVersion="2")),
                        keys(env=dict(ENV, RUSTFLAGS="-Cdebug-assertions"))):
            self.assertNotEqual(first["host"], changed["host"])
            self.assertNotEqual(first["native"], changed["native"])
        # services/ has its lock file in it. The compiler host does not.
        self.assertNotEqual(first["native"], keys(services="2")["native"])
        self.assertEqual(first["host"], keys(services="2")["host"])
        self.assertNotEqual(first["host"], keys(rust="2")["host"])

    def test_the_job_that_fills_mains_cache_and_a_pull_request_make_the_same_keys(self):
        first = keys()
        for unkeyed in ("KSCRIPT_CATALOG", "CARGO_TARGET_DIR"):
            self.assertEqual(first, keys(env=dict(ENV, **{unkeyed: "/elsewhere"})), unkeyed)
        for keyed in ("KSCRIPT_CATALOGUE_PUBLIC_KEY", "KSCRIPT_FAST_TARGET",
                      "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER"):
            changed = keys(env=dict(ENV, **{keyed: "other"}))
            self.assertNotEqual(first["host"], changed["host"], keyed)
            self.assertNotEqual(first["native"], changed["native"], keyed)

    def test_an_unknown_input_gives_no_key(self):
        for broken in ({"compiler": "main"}, {"compiler": ""}, {"lock": False}):
            with self.subTest(broken), self.assertRaises(ValueError):
                keys(**broken)
        with self.assertRaises(KeyError):
            keys(env={"ImageOS": "ubuntu24"})


class Workflows(unittest.TestCase):
    def test_only_the_tests_read_the_cache_and_only_by_an_exact_key(self):
        action = (ROOT / ".github/actions/service-binaries/action.yml").read_text()
        self.assertNotRegex(action, r"(?m)^\s*restore-keys:")
        users = {path.name for path in (ROOT / ".github/workflows").glob("*.yml")
                 if "actions/service-binaries" in path.read_text()}
        # Never libraries.yml or a workflow of its jobs, which publish.
        self.assertEqual(users, {"branch-services.yml", "service-cache.yml"})

    def test_the_jobs_cover_every_worker_and_both_halves_of_the_servers(self):
        workflow = (ROOT / ".github/workflows/branch-services.yml").read_text()
        planner = (ROOT / "tools/service_parts.kscript").read_text()
        workers = int(re.search(r"let workers = (\d+)", planner)[1])
        parts = re.search(r"part: \[([\d, ]+)\]", workflow)[1]
        self.assertEqual([int(part) for part in parts.split(",")], list(range(1, workers + 1)))
        self.assertIn("KSCRIPT_TEST_SERVERS: ${{ matrix.part == 1 && 'first' || matrix.part == 2 && 'second' || '' }}",
                      workflow)
        for variable in ("KSCRIPT_TEST_MYSQL", "KSCRIPT_TEST_MYSQL84"):
            self.assertIn(f"{variable}: ${{{{ matrix.part <= 2 && ", workflow)
        self.assertEqual(workflow.count("image: ${{ matrix.part <= 2 && "), 2)
        services = (ROOT / "tools/test_services.sh").read_text()
        self.assertIn('tools/test_servers.sh "$cli" "$service" "${KSCRIPT_TEST_SERVERS:-all}"', services)


if __name__ == "__main__":
    unittest.main()
