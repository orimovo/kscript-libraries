"""Exercise the standalone registry command with disposable signing keys only."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
KEY = "KSCRIPT_REGISTRY_SIGNING_KEY"
INDEX = "kscript-registry-v1.json"
SIGNATURE = "kscript-registry-v1.sig"
CATALOGUE = "kscript-libraries-v1.json"
EDITOR = "kscript-ide.vsix"
ASSETS = [f"kscript-{tool}-{system}-{cpu}" + (".exe" if system == "windows" else "")
          for tool in ("services", "registry")
          for system in ("linux", "macos", "windows")
          for cpu in ("x64", "arm64")]


class Registry(unittest.TestCase):
    def command(self, *args, seed=None, error=None):
        env = os.environ.copy()
        env.pop(KEY, None)
        if seed is not None:
            env[KEY] = seed
        result = subprocess.run([CLI, *args], capture_output=True, text=True, env=env, timeout=15)
        if seed:
            self.assertNotIn(seed, result.stdout + result.stderr)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertEqual(result.returncode, 1, result)
            self.assertIn(error, result.stderr)
        return result.stdout.strip()

    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.state = self.root / "trusted state"
        self.seed = secrets.token_hex(32)
        self.pin = self.command("public-key", seed=self.seed)
        self.assertRegex(self.pin, r"^[0-9a-f]{64}$")
        self.source = self.root / "unsigned"
        self.source.mkdir()
        editor = b"editor"
        (self.source / EDITOR).write_bytes(editor)
        catalogue = dict(schemaVersion=1, ideSha256=sha256(editor).hexdigest(),
                         files={"kscript-demo/src/index.kscript": "echo 1"})
        (self.source / CATALOGUE).write_bytes(json.dumps(catalogue).encode())

    def sign(self, tag="catalog/10.2", channel="stable", source=None):
        folder = shutil.copytree(source or self.source, self.root / secrets.token_hex(6))
        self.command("sign", folder, channel, tag, self.pin, seed=self.seed)
        return folder

    def verify(self, folder, tag="catalog/10.2", channel="stable", *, asset=None, error=None):
        selection = [] if asset is None else [asset]
        return self.command("verify", folder, channel, tag, self.pin, self.state, *selection,
                            error=error)

    def test_actual_catalogue_and_all_platforms_are_signed_reproducibly(self):
        manifest = json.loads((ROOT / "libraries/kscript-ide/kscript.json").read_bytes())
        editor = self.root / EDITOR
        with ZipFile(editor, "w") as archive:
            archive.writestr("extension/package.json", json.dumps(
                dict(name="kscript-ide", publisher="orimovo", version=manifest["version"])))
        bundle = self.root / "catalog"
        channel = subprocess.check_output([sys.executable, "-B", ROOT / "tools/catalog.py",
                                           "--editor", editor, "--output", bundle], text=True).strip()
        for name in ASSETS:
            (bundle / name).write_bytes(name.encode())
        release = self.sign(channel=channel, source=bundle)
        copy = self.sign(channel=channel, source=bundle)
        for name in (INDEX, SIGNATURE, "SHA256SUMS"):
            self.assertEqual((release / name).read_bytes(), (copy / name).read_bytes())
        self.assertEqual((release / SIGNATURE).stat().st_size, 64)
        index = json.loads((release / INDEX).read_bytes())
        self.assertEqual(index, dict(
            schemaVersion=1, registry="orimovo/kscript-libraries", channel=channel, tag="catalog/10.2",
            sha256={name: sha256((bundle / name).read_bytes()).hexdigest()
                    for name in [CATALOGUE, EDITOR, *ASSETS]}))
        self.verify(release, channel=channel)
        self.verify(copy, channel=channel)
        self.command("sign", release, channel, "catalog/10.2", self.pin, seed=self.seed, error="replace")
        self.verify(release, channel=channel)

    def test_stale_signature_does_not_leave_partial_index(self):
        (self.source / SIGNATURE).write_bytes(b"stale")
        self.command("sign", self.source, "stable", "catalog/10.2", self.pin,
                     seed=self.seed, error="replace")
        self.assertFalse((self.source / INDEX).exists())
        self.assertEqual((self.source / SIGNATURE).read_bytes(), b"stale")

    def test_no_implicit_key_or_unsigned_fallback(self):
        wrong = self.command("public-key", seed=secrets.token_hex(32))
        self.verify(self.source, error=INDEX)
        self.command("sign", self.source, "stable", "catalog/10.2", wrong,
                     seed=self.seed, error="does not match")
        self.command("sign", self.source, "stable", "catalog/10.2", self.pin, error=KEY)
        self.command("public-key", seed="invalid-seed", error="signing seed")
        self.assertFalse((self.source / INDEX).exists())
        release = self.sign()
        for pin, reason in ((wrong, "signature"), ("00" * 32, "public key"), ("", "public key")):
            self.command("verify", release, "stable", "catalog/10.2", pin, self.state, error=reason)
        self.verify(release, channel="prerelease", error="channel or tag")
        self.verify(release, tag="catalog/10.3", error="channel or tag")
        self.assertFalse(self.state.exists())

    def test_signature_catalogue_and_editor_are_all_checked_before_recording(self):
        folder = self.sign()
        for name, reason in ((SIGNATURE, "signature"), (INDEX, "signature"),
                             (CATALOGUE, "signed digest"), (EDITOR, "VSIX")):
            with self.subTest(file=name):
                path = folder / name
                original = path.read_bytes()
                path.write_bytes(bytes([original[0] ^ 1]) + original[1:]
                                 if name == SIGNATURE else original + b" ")
                self.verify(folder, error=reason)
                self.assertFalse(self.state.exists())
                path.write_bytes(original)
        (folder / SIGNATURE).unlink()
        self.verify(folder, error=SIGNATURE)
        self.assertFalse(self.state.exists())

    def test_select_a_single_native_asset_or_catalogue_only(self):
        for name in ASSETS:
            (self.source / name).write_text(name)
        folder = self.sign()
        for name in ASSETS[1:]:
            (folder / name).unlink()
        self.verify(folder, error="incomplete")
        self.assertIn(ASSETS[0], self.verify(folder, asset=ASSETS[0]))
        (folder / ASSETS[0]).write_text("tampered")
        self.verify(folder, asset=ASSETS[0], error="signed digest")
        self.verify(folder, asset="../unsigned/" + ASSETS[0], error="unsupported")
        (folder / ASSETS[0]).unlink()
        self.verify(folder, error="missing signed files")
        self.assertNotIn(ASSETS[0], self.verify(folder, asset="catalogue"))

    def test_unlisted_or_incomplete_native_assets_are_rejected(self):
        folder = self.sign()
        for name in ASSETS:
            (folder / name).write_text(name)
        self.verify(folder, error="signed digest")
        self.verify(folder, asset=ASSETS[0], error="signed digest")
        for name in (ASSETS[0], ASSETS[-1], "kscript-services-linux-mips"):
            (self.source / name).write_text(name)
            self.command("sign", self.source, "stable", "catalog/10.2", self.pin,
                         seed=self.seed, error="incomplete" if name in ASSETS else "unsupported")
            (self.source / name).unlink()

    def test_rollback_by_run_and_attempt_and_reuse_of_tag(self):
        old = self.sign("catalog/9.100")
        self.verify(old, "catalog/9.100")
        current = self.sign()
        self.verify(current)
        receipt = self.state / "stable.json"
        before = receipt.read_bytes()
        self.verify(old, "catalog/9.100", error="rollback")
        self.verify(self.sign("catalog/10.1"), "catalog/10.1", error="rollback")
        (self.source / CATALOGUE).write_bytes((self.source / CATALOGUE).read_bytes() + b" ")
        self.verify(self.sign(), error="changed at the same tag")
        broken = self.sign("catalog/11.1")
        (broken / EDITOR).write_bytes(b"replaced")
        self.verify(broken, "catalog/11.1", error="VSIX")
        self.verify(self.sign("catalog/1.1", "prerelease"), "catalog/1.1", "prerelease")
        self.assertEqual(receipt.read_bytes(), before)
        self.verify(self.sign("catalog/10.10"), "catalog/10.10")
        self.verify(current, error="rollback")

    def test_concurrent_updates_cannot_lower_the_highest_tag(self):
        releases = [(self.sign(f"catalog/{i}.1"), f"catalog/{i}.1") for i in range(1, 8)]

        def check(pair):
            folder, tag = pair
            return subprocess.run([CLI, "verify", folder, "stable", tag, self.pin, self.state],
                                  capture_output=True, text=True, timeout=15)

        with ThreadPoolExecutor(max_workers=7) as workers:
            results = list(workers.map(check, reversed(releases)))
        self.assertEqual(results[0].returncode, 0, results[0].stderr)
        for result in results[1:]:
            if result.returncode:
                self.assertIn("rollback", result.stderr)
        self.verify(*releases[-2], error="rollback")

    def test_malformed_state_and_untrusted_state_directory(self):
        folder = self.sign()
        self.command("verify", folder, "stable", "catalog/10.2", self.pin, folder, error="outside")
        self.verify(folder)
        receipt = self.state / "stable.json"
        receipt.write_text("broken")
        self.verify(folder, error="")
        self.assertEqual(receipt.read_text(), "broken")

    def test_bad_tag_size_or_editor_does_not_sign(self):
        for tag in ("catalog/1.0", "catalog/0.1", "catalog/2.01", "catalog/1", "1.1", "catalog/+1.1"):
            self.command("sign", self.source, "stable", tag, self.pin, seed=self.seed, error="")
        for content in (b"", b"oversized" * 8192, b"wrong"):
            (self.source / EDITOR).write_bytes(content)
            self.command("sign", self.source, "stable", "catalog/1.2", self.pin, seed=self.seed, error="")
        self.assertFalse((self.source / INDEX).exists())

    @unittest.skipIf(os.name == "nt", "Windows symlink creation may require privileges")
    def test_reject_symlinks(self):
        folder = self.sign()
        (folder / CATALOGUE).unlink()
        (folder / CATALOGUE).symlink_to(self.source / CATALOGUE)
        self.verify(folder, error="invalid file")
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python3 -B tests/registry.py PATH_TO_KSCRIPT_REGISTRY")
    CLI = Path(sys.argv.pop(1)).resolve()
    unittest.main()
