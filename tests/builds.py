"""Exercise custom CI builds offline with disposable library packages."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
MARK_BUILD = 'touch ran "$KSCRIPT_OUTPUT_DIR/file"'


class Builds(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.output = self.root / "build output"
        (self.root / "tools").mkdir()
        for name in ("builds.py", "releases.py"):
            shutil.copyfile(TOOLS / name, self.root / "tools" / name)

    def package(self, slug, script=None, **overrides):
        folder = self.root / "libraries" / f"kscript-{slug}"
        folder.mkdir(parents=True, exist_ok=True)
        manifest = dict(name=f"kscript/{slug}", kind="library", version="1.2.3")
        (folder / "kscript.json").write_text(json.dumps(manifest | overrides))
        if script is not None:
            (folder / "ci").mkdir(exist_ok=True)
            (folder / "ci/build.sh").write_text(script, newline="\n")
        return folder

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "tools/builds.py", *args],
                              cwd=self.root, capture_output=True, text=True,
                              env=os.environ | {"GITHUB_TOKEN": "test-secret"})

    def assert_rejected(self, slug="ide"):
        result = self.cli(slug, "--output", self.output)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(os.path.lexists(self.output))

    def test_discovery_is_sorted_and_does_not_execute_scripts(self):
        self.package("zeta", "touch ran")
        self.package("math")
        self.package("ide", "touch ran")
        result = self.cli("--list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), ["ide", "zeta"])
        self.assertFalse(list(self.root.rglob("ran")))

    def test_provider_builds_and_ambiguous_names(self):
        provider = self.package("demo", MARK_BUILD)
        root = self.root / "providers"
        root.mkdir()
        provider = provider.rename(root / provider.name)
        self.assertEqual(json.loads(self.cli("--list").stdout), ["demo"])
        self.package("demo")
        self.assertNotEqual(self.cli("--list").returncode, 0)
        self.assert_rejected("demo")
        self.assertFalse((provider / "ran").exists())
        shutil.rmtree(self.root / "libraries")
        self.assertEqual(self.cli("demo", "--output", self.output).returncode, 0)
        self.assertTrue((self.output / "file").is_file())

    def test_build_only_selected_package(self):
        other = self.package("other", "touch ran")
        package = self.package("ide", """
            set -eu
            [[ -d $KSCRIPT_OUTPUT_DIR ]]
            [[ -z $(ls -A "$KSCRIPT_OUTPUT_DIR") && -z ${GITHUB_TOKEN+x} ]]
            # Git Bash spells paths as /d/a/...; pwd -W gives the Windows form.
            { pwd -W 2>/dev/null || pwd; echo "$KSCRIPT_OUTPUT_DIR"; echo "$KSCRIPT_PACKAGE $KSCRIPT_VERSION"; } \
                > "$KSCRIPT_OUTPUT_DIR/info"
        """)
        result = self.cli("ide", "--output", self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        cwd, stage, identity = (self.output / "info").read_text().splitlines()
        self.assertEqual(Path(cwd), package)
        self.assertTrue(Path(stage).is_absolute(), stage)
        self.assertEqual(identity, "kscript/ide 1.2.3")
        self.assertFalse((other / "ran").exists())

    def test_missing_script_and_invalid_slug(self):
        self.package("math")
        package = self.package("ide", MARK_BUILD)
        self.assert_rejected("math")
        self.assert_rejected("ide/../kscript-ide")
        self.assertFalse((package / "ran").exists())

    def test_invalid_identity_is_rejected_before_execution(self):
        for invalid in (dict(name="kscript/other"), dict(kind="app"), dict(version="1.2")):
            with self.subTest(invalid=invalid):
                package = self.package("ide", MARK_BUILD, **invalid)
                self.assert_rejected()
                self.assertFalse((package / "ran").exists())

    def test_symlinked_script_is_rejected(self):
        package = self.package("ide", MARK_BUILD)
        script = package / "ci/build.sh"
        outside = script.rename(self.root / "outside.sh")
        script.symlink_to(outside)
        self.assert_rejected()
        self.assertFalse((package / "ran").exists())

    def test_existing_output_is_preserved(self):
        package = self.package("ide", MARK_BUILD)
        self.output.mkdir()
        previous = self.output / "file"
        previous.write_text("previous build")
        result = self.cli("ide", "--output", self.output)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(previous.read_text(), "previous build")
        self.assertFalse((package / "ran").exists())

    def test_empty_failed_or_symlinked_output_is_not_published(self):
        for script in ("true", MARK_BUILD + "\nexit 1",
                       MARK_BUILD + '\nexport MSYS=winsymlinks:nativestrict\nln -s "$PWD/kscript.json" "$KSCRIPT_OUTPUT_DIR/link"'):
            with self.subTest(script=script):
                self.package("ide", script)
                self.assert_rejected()


if __name__ == "__main__":
    unittest.main()
