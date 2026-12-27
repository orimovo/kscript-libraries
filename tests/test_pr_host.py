"""Check local Preflight inputs, archive installation and the queue fallback."""
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import pr_host
from scurry_packages import bundle


class Hosts(unittest.TestCase):
    def test_compiler_and_toolchain_changes_always_miss(self):
        def key(compiler=b"sha", rust=b"rustc", cargo=b"cargo"):
            with patch.object(pr_host.subprocess, "check_output", side_effect=[compiler, rust, cargo]) as run:
                result = pr_host.compiler_key()
                self.assertTrue(all(call.kwargs["cwd"] == "toolchain" for call in run.call_args_list))
                return result
        self.assertEqual(len({key(), key(compiler=b"next"), key(rust=b"next"), key(cargo=b"next")}), 4)

    def test_only_a_complete_executable_host_is_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "kscript"
            binary.write_bytes(b"fixture")
            binary.chmod(0o755)
            archive = root / "test-host.tar"
            dest = root / "target/release"
            bundle(archive, root)
            pr_host.stage(archive, dest)
            self.assertEqual((dest / "kscript").read_bytes(), binary.read_bytes())
            self.assertEqual((dest / "kscript").stat().st_mode & 0o777, 0o755)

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
                    pr_host.stage(archive, dest)
                self.assertEqual(list(dest.parent.iterdir()), [])

    def test_same_build_flags_and_no_privileged_consumer(self):
        source = (ROOT / ".github/workflows/prebuild.yml").read_text()
        full = (ROOT / ".github/workflows/libraries.yml").read_text()
        self.assertNotIn(": write", source)
        self.assertIn("github.event.pull_request.head.repo.id == github.event.repository.id", source)
        self.assertIn("ref: ${{ github.event.pull_request.head.sha }}", source)
        for step in ("CARGO_PROFILE_RELEASE_LTO:", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS:",
                     "run: cargo build --locked --release --features host,"):
            line, = [s.strip() for s in source.splitlines() if step in s]
            self.assertEqual(full.count(line), 2)
        self.assertIn("preflight: save", source)
        self.assertIn("preflight: restore", full)
        self.assertIn("github.ref != 'refs/heads/main' && inputs.compiler == '' && !inputs.stable_editor", full)
        self.assertNotIn("reuse-host", full.split("\n  tag:\n")[1])
        self.assertIn("steps.reuse.outputs.preflight-hit == 'true'", full)
        self.assertEqual(full.count("if: steps.install.outputs.installed != 'true'"), 2)
        self.assertIn("*install-host\n      - *host-cache\n      - *package-build", full)


if __name__ == "__main__":
    unittest.main()
