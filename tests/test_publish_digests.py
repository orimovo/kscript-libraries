"""The publisher takes only the files that its jobs made."""

from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
SCRIPT = ROOT / "tools/same_files.sh"
sys.path.insert(0, str(ROOT / "tools"))

import builds  # noqa: E402


@unittest.skipIf(os.name == "nt", "the step runs under bash on Linux")
class Publisher(unittest.TestCase):
    def step(self):
        workflow = (WORKFLOWS / "libraries.yml").read_text(encoding="utf-8")
        publish = workflow.split("\n  publish:\n")[1]
        step = publish.split("      - name: Require each file to be the one that its job made\n")[1]
        return textwrap.dedent(step.split("        run: |\n")[1].split("      - id: collect\n")[0])

    def passes(self, change):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            listed = {}
            for name, files in (("catalog", ["SHA256SUMS", "kscript-libraries-v1.json"]),
                                ("native", ["kscript-services-linux-x64", "kscript-desktop-windows-x64.exe"]),
                                ("lists", ["kscript-packages-v1.json", "sign.tsv"])):
                (root / name).mkdir()
                lines = []
                for file in files:
                    (root / name / file).write_bytes(file.encode())
                    # As a Windows runner writes one of them.
                    mark = " *" if file.endswith(".exe") else "  "
                    lines.append(sha256(file.encode()).hexdigest() + mark + file)
                # An empty line is what a platform without a build leaves.
                listed[name.upper()] = "\n".join(["", *lines, ""])
            change(root)
            done = subprocess.run(["bash", "-c", self.step()], cwd=root, env={**os.environ, **listed},
                                  capture_output=True, timeout=30)
            return done.returncode == 0

    def test_the_made_files_pass(self):
        self.assertTrue(self.passes(lambda root: None))

    def test_a_changed_missing_or_extra_file_stops_the_step(self):
        for folder, file in (("catalog", "SHA256SUMS"), ("native", "kscript-services-linux-x64"),
                             ("lists", "sign.tsv")):
            for change in (lambda root: (root / folder / file).write_bytes(b"other"),
                           lambda root: (root / folder / file).unlink(),
                           lambda root: (root / folder / "added").write_bytes(b"x"),
                           lambda root: (root / folder / ".hidden").write_bytes(b"x")):
                with self.subTest(folder):
                    self.assertFalse(self.passes(change))

    def test_every_program_that_is_collected_is_one_a_job_listed(self):
        publish = (WORKFLOWS / "libraries.yml").read_text(encoding="utf-8").split("\n  publish:\n")[1]
        native = publish.split("          NATIVE: |\n")[1].split("        run: |\n")[0]
        # The Debian build, five systems of the two tools, five of the window and Intel's.
        self.assertEqual(native.count("needs."), 12)
        for workflow, job in (("ci-companions.yml", "companions"), ("ci-desktop.yml", "desktop")):
            text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
            for output in [line for line in native.split("\n") if f"needs.{job}.outputs." in line]:
                system = output.split("outputs.")[1].split()[0]
                self.assertIn(f"value: ${{{{ jobs.{job}.outputs.{system} }}}}", text)
                self.assertIn(f"{system}: ${{{{ steps.digests.outputs.{system} }}}}", text)


@unittest.skipIf(os.name == "nt", "the script runs on Linux")
class Libraries(unittest.TestCase):
    def passes(self, change):
        with tempfile.TemporaryDirectory() as folder:
            builds = Path(folder)
            lines = []
            for file in ("library-chrome/extension/a b.js", "library-ide/kscript-ide.vsix"):
                (builds / file).parent.mkdir(parents=True, exist_ok=True)
                (builds / file).write_bytes(file.encode())
                lines.append(sha256(file.encode()).hexdigest() + "  " + file)
            change(builds)
            done = subprocess.run(["bash", str(SCRIPT), folder], env={**os.environ, "LISTED": "\n".join(lines) + "\n\n"},
                                  capture_output=True, timeout=30)
            return done.returncode == 0

    def test_the_made_files_pass(self):
        self.assertTrue(self.passes(lambda builds: None))

    def test_a_changed_missing_or_extra_file_stops_the_step(self):
        for change in (lambda builds: (builds / "library-ide/kscript-ide.vsix").write_bytes(b"other"),
                       lambda builds: (builds / "library-chrome/extension/a b.js").unlink(),
                       lambda builds: (builds / "library-chrome/added").write_bytes(b"x"),
                       lambda builds: (builds / "library-new").symlink_to("library-ide")):
            self.assertFalse(self.passes(change))

    def test_every_library_build_has_an_output_and_each_reader_compares(self):
        text = (WORKFLOWS / "ci-build.yml").read_text(encoding="utf-8")
        libraries = (WORKFLOWS / "libraries.yml").read_text(encoding="utf-8")
        for slug in builds.discover():
            self.assertIn(f"value: ${{{{ jobs.library.outputs.files-{slug} }}}}", text)
            self.assertIn(f"files-{slug}: ${{{{ steps.digests.outputs.files-{slug} }}}}", text)
            self.assertIn(f"${{{{ needs.build.outputs.files-{slug} }}}}", libraries)
        self.assertIn("run: bash tools/same_files.sh target/builds\n", libraries)
        self.assertIn("run: bash tools/same_files.sh target/catalog\n", libraries)


if __name__ == "__main__":
    unittest.main()
