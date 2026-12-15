"""Test version grammar, package content drift and tag idempotency offline."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from releases import SEMVER

SCRIPT = Path(__file__).resolve().parents[1] / "tools/releases.py"


class Release(unittest.TestCase):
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
                git("add", "libraries")
                git("commit", "-m", "change")
            def check():
                return subprocess.run([sys.executable, "-B", SCRIPT], cwd=root,
                                      capture_output=True, text=True)
            git("init")
            save("0.1.0")
            self.assertIn("math/v0.1.0", check().stdout)
            git("tag", "math/v0.1.0")
            self.assertIn("[]", check().stdout)
            (package / "helper.kscript").write_text("echo 1")
            save("0.1.0")
            self.assertNotEqual(check().returncode, 0)
            save("0.1.1-rc.1")
            self.assertIn("math/v0.1.1-rc.1", check().stdout)


if __name__ == "__main__":
    unittest.main()
