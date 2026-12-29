"""Test publication policy, version grammar, package content drift and tag idempotency offline."""
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from releases import SEMVER

SCRIPT = Path(__file__).resolve().parents[1] / "tools/releases.py"


class Release(unittest.TestCase):
    def test_publisher_isolates_the_signing_seed(self):
        # tests/registry.py exercises the Bash steps. Check how Actions connects them.
        workflow = (SCRIPT.parents[1] / ".github/workflows/libraries.yml").read_text()
        publish = workflow.split("\n  publish:\n")[1]
        self.assertIn("environment: registry-release", publish)
        self.assertNotIn("actions/checkout@", publish)
        before, signing = publish.split("      - id: sign\n")
        sign, rest = signing.split("      - id: verify\n")
        verify, release = rest.split("      - id: release\n")
        seed = "${{ secrets.KSCRIPT_REGISTRY_SIGNING_KEY }}"
        self.assertIn("KSCRIPT_REGISTRY_SIGNING_KEY: " + seed, sign)
        self.assertEqual(workflow.count(seed), 1)
        self.assertIn("HAS_SIGNING_KEY: ${{ secrets.KSCRIPT_REGISTRY_SIGNING_KEY != '' }}", before)
        # A condition or a tolerated failure would let an unsigned release through.
        self.assertNotIn("\n        if:", publish)
        self.assertNotIn("continue-on-error", publish)
        self.assertIn("VERIFIED: ${{ steps.verify.outcome }}", release)

    @unittest.skipUnless(shutil.which("bash") and shutil.which("jq"), "publication uses Bash and jq")
    def test_catalogue_order_on_a_moving_main(self):
        workflow = (SCRIPT.parents[1] / ".github/workflows/libraries.yml").read_text()
        publish = workflow.split("\n  publish:\n")[1]
        self.assertIn("concurrency: library-catalog-release", publish)
        release = publish.split("      - id: release\n")[1]
        policy = release.split("          # Under the publication lock", 1)[1].split(
            '          if [[ "$STABLE_EDITOR"', 1)[0].split("\n", 1)[1]
        check = policy[policy.index("          head=$(gh api"):]
        self.assertIn(check, publish.split("      - id: sign\n")[0])
        stub = """
            set -euo pipefail
            gh() {
              case "$1:$2" in
                api:graphql) printf '%s' "$PAGES"; return "$API_STATUS" ;;
                api:*/git/ref/tags/catalog/10.1) echo "$PRIOR" ;;
                api:*/compare/cccccccccccccccccccccccccccccccccccccccc...*) echo "$RELATION" ;;
                api:*/git/ref/heads/main) echo "$HEAD_SHA" ;;
                api:*/compare/*) echo "$BASE_SHA" ;;
                *) exit 2 ;;
              esac
            }
        """
        sha = "a" * 40
        def page(tag, draft=False):
            node = dict(isDraft=draft, tagName=tag)
            return json.dumps(dict(data=dict(repository=dict(releases=dict(nodes=[node])))))

        pages = page("catalog/9.9") + page("catalog/10.1") + page("catalog/11.1", True)
        env = dict(os.environ, GITHUB_REPOSITORY="test/repo", GITHUB_SHA=sha,
                   GITHUB_EVENT_NAME="push", GITHUB_REF="refs/heads/main", STABLE_EDITOR="false",
                   GITHUB_RUN_NUMBER="10", GITHUB_RUN_ATTEMPT="2", PAGES=pages, API_STATUS="0",
                   HEAD_SHA="b" * 40, BASE_SHA=sha, PRIOR="c" * 40, RELATION="ahead")
        for result, changes in [
            ("publish", {}), ("publish", dict(HEAD_SHA=sha, GITHUB_EVENT_NAME="workflow_dispatch")),
            ("skip", dict(PAGES=pages + page("catalog/10.10"))),
            ("skip", dict(PAGES=pages + page("catalog/10.2"))),
            ("publish", dict(RELATION="identical")), ("fail", dict(PRIOR="")),
            ("fail", dict(RELATION="diverged")), ("fail", dict(RELATION="behind")),
            ("fail", dict(BASE_SHA="c" * 40)), ("fail", dict(GITHUB_EVENT_NAME="workflow_dispatch")),
            ("fail", dict(STABLE_EDITOR="true")), ("fail", dict(GITHUB_REF="refs/heads/topic")),
            ("fail", dict(API_STATUS="1")), ("fail", dict(PAGES="")),
            ("fail", dict(PAGES=page("catalog/bad"))),
        ]:
            with self.subTest(changes=changes):
                run = subprocess.run(["bash", "-c", stub + policy + "echo publish"], text=True,
                                     env=env | changes, capture_output=True, timeout=10)
                self.assertEqual(run.returncode == 0, result != "fail", run.stderr)
                self.assertEqual("publish" in run.stdout, result == "publish", run.stdout)

    def test_versions(self):
        for v in ("0.0.0", "1.2.3-beta.2", "1.2.3-rc.10+git.024", "1.2.3-alpha.0"):
            self.assertIsNotNone(SEMVER.fullmatch(v))
        for v in ("1.2", "v1.0.0", "0.02.1", "1.2.3-rc.01", "1.2.3-..", "1.2.3+"):
            self.assertIsNone(SEMVER.fullmatch(v))

    def test_immutable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "libraries/kscript-math"
            package.mkdir(parents=True)
            def git(*args):
                subprocess.run(["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid",
                                *args], check=True, cwd=root, capture_output=True)
            def save(version):
                (package / "kscript.json").write_text(json.dumps(
                    dict(name="kscript/math", kind="library", version=version)))
                git("add", "-A")
                git("commit", "-m", "change")
            def check():
                return subprocess.run([sys.executable, "-B", SCRIPT], cwd=root,
                                      capture_output=True, text=True)
            git("init")
            save("0.1.0")
            self.assertIn("math/v0.1.0", check().stdout)
            git("tag", "math/v0.1.0")
            self.assertIn("[]", check().stdout)
            (root / "providers").mkdir()
            package = package.rename(root / "providers" / package.name)
            save("0.1.0")
            self.assertIn("[]", check().stdout)
            (package / "helper.kscript").write_text("echo 1")
            save("0.1.0")
            self.assertNotEqual(check().returncode, 0)
            save("0.1.1-rc.1")
            self.assertIn("math/v0.1.1-rc.1", check().stdout)


if __name__ == "__main__":
    unittest.main()
