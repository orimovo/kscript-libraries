"""Exercise the standalone registry command with disposable signing keys only."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
KEY = "KSCRIPT_REGISTRY_SIGNING_KEY"
INDEX = "kscript-registry-v1.json"
SIGNATURE = "kscript-registry-v1.sig"
CATALOGUE = "kscript-libraries-v1.json"
EDITOR = "kscript-ide.vsix"
RIGHTS = "kscript-rights-v1.json"
ASSETS = [f"kscript-{tool}-{system}-{cpu}" + (".exe" if system == "windows" else "")
          for tool in ("services", "registry")
          for system in ("linux", "macos", "windows")
          for cpu in ("x64", "arm64")]


class RegistryFixture(unittest.TestCase):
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


class Registry(RegistryFixture):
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
                                           "--editor", editor, "--output", bundle,
                                           # Every package, whichever release it waits for.
                                           "--compiler", "1000.0.0", "--tag", "catalog/10.2"], text=True).strip()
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
                    for name in [CATALOGUE, EDITOR, RIGHTS, *ASSETS]}))
        self.check_rights(bundle)
        self.verify(release, channel=channel)
        self.verify(copy, channel=channel)
        self.command("sign", release, channel, "catalog/10.2", self.pin, seed=self.seed, error="replace")
        self.verify(release, channel=channel)

    def check_rights(self, bundle):
        """Every listed package has the digest of each of its files, as the catalogue holds them."""
        listed = json.loads((bundle / RIGHTS).read_bytes())
        self.assertEqual((listed["schemaVersion"], listed["tag"]), (1, "catalog/10.2"))
        declared = json.loads((ROOT / "libraries/rights.json").read_bytes())
        self.assertEqual({name: package["rights"] for name, package in listed["packages"].items()}, declared)
        files = json.loads((bundle / CATALOGUE).read_bytes())["files"]
        for name, package in listed["packages"].items():
            folder = name.replace("/", "-")
            manifest = json.loads(files[f"{folder}/kscript.json"])
            self.assertEqual(package["version"], manifest["version"])
            self.assertEqual(package["files"], {
                path: sha256(files[f"{folder}/{path}"].encode()).hexdigest()
                for path in ["kscript.json", "src/index.kscript", *manifest.get("parts", [])]})

    def pad(self, size):
        """Trailing spaces keep the catalogue valid, so only its size differs."""
        path = self.source / CATALOGUE
        data = path.read_bytes().rstrip()
        path.write_bytes(data + b" " * (size - len(data)))

    def test_a_catalogue_of_up_to_16_mib_is_signed_and_read(self):
        self.pad(16 << 20)
        self.verify(self.sign())
        self.pad((16 << 20) + 1)
        self.command("sign", self.source, "stable", "catalog/10.2", self.pin, seed=self.seed,
                     error="invalid file or size")

    def test_every_file_of_a_release_is_listed_or_known_to_be_unsigned(self):
        optional = {RIGHTS: 256 << 10, "kscript-rights-v2.json": 1 << 20,
                    "kscript-packages-v1.json": 16 << 20, "kscript-withdrawn-v1.json": 1 << 20,
                    "kscript-bundle-v1.zip": 32 << 20}
        for number, (name, limit) in enumerate(optional.items(), 1):
            with self.subTest(name=name):
                # A tag of its own: a verified one never changes.
                tag = f"catalog/10.{number}"
                (self.source / name).write_bytes(b"x" * limit)
                release = self.sign(tag)
                self.assertIn(name, json.loads((release / INDEX).read_bytes())["sha256"])
                self.verify(release, tag)
                (release / name).write_bytes(b"changed")
                self.verify(release, tag, error="signed digest")
                (self.source / name).write_bytes(b"x" * (limit + 1))
                self.command("sign", self.source, "stable", "catalog/10.2", self.pin, seed=self.seed,
                             error="invalid file or size")
                (self.source / name).unlink()
        for name in optional:
            with self.subTest(link=name):
                outside = self.root / "outside"
                outside.write_bytes(b"x")
                (self.source / name).symlink_to(outside)
                self.command("sign", self.source, "stable", "catalog/10.2", self.pin, seed=self.seed,
                             error="invalid file or size")
                (self.source / name).unlink()
        unsigned = ("SHA256SUMS", "library-demo.zip", "kscript-desktop-linux-x64")
        for name in unsigned:
            (self.source / name).write_bytes(b"published")
        listed = json.loads((self.sign() / INDEX).read_bytes())["sha256"]
        self.assertFalse(set(unsigned) & set(listed))
        for name in ("kscript-Foo-v1.json", "kscript-foo.json", "kscript-foo-v01.json", "foo-v1.json",
                     "kscript-foo-v0.json", "kscript--v1.json", "kscript-foo-v1.txt",
                     "kscript-desktop-linux-mips", "notes.txt"):
            with self.subTest(unknown=name):
                (self.source / name).write_bytes(b"unknown")
                self.command("sign", self.source, "stable", "catalog/10.2", self.pin, seed=self.seed,
                             error="unknown file")
                self.assertFalse((self.source / INDEX).exists())
                (self.source / name).unlink()

    def test_a_list_of_a_later_name_is_signed_named_and_checked(self):
        names = ["kscript-packages-v2.json", "kscript-new-list-v12.zip", "kscript-services-v2.json",
                 "kscript-registry-v2.json"]
        for name in names:
            (self.source / name).write_bytes(b"x")
        folder = shutil.copytree(self.source, self.root / "later")
        said = self.command("sign", folder, "stable", "catalog/10.2", self.pin, seed=self.seed)
        for name in names:
            self.assertIn(f"Listed a file of a later name: {name}", said)
        self.assertNotIn(f"later name: {CATALOGUE}", said)
        listed = json.loads((folder / INDEX).read_bytes())["sha256"]
        self.assertEqual(sorted(listed), sorted([CATALOGUE, EDITOR, *names]))
        self.verify(folder)
        (folder / names[0]).write_bytes(b"y")
        self.verify(folder, error="signed digest")
        (folder / names[0]).unlink()
        self.verify(folder, error="missing signed files")
        with (self.source / names[0]).open("wb") as file:
            file.truncate((32 << 20) + 1)
        self.command("sign", self.source, "stable", "catalog/10.2", self.pin, seed=self.seed,
                     error="invalid file or size")

    def test_a_changed_list_of_rights_is_refused(self):
        (self.source / RIGHTS).write_bytes(b'{"schemaVersion":1}')
        release = self.sign()
        self.assertIn(RIGHTS, json.loads((release / INDEX).read_bytes())["sha256"])
        (release / RIGHTS).write_bytes(b'{"schemaVersion":2}')
        self.verify(release, error="signed digest")
        (release / RIGHTS).unlink()
        self.verify(release, error="signed")
        self.assertFalse(self.state.exists())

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


def encoded(name, version, files):
    """A package as a second program writes it, apart from the signer."""
    def quote(text):
        short = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}
        return '"' + "".join(short.get(c, f"\\u{ord(c):04x}" if ord(c) < 32 else c) for c in text) + '"'
    listed = ",".join(f"{quote(path)}:{quote(files[path])}" for path in sorted(files, key=str.encode))
    return (f'{{"files":{{{listed}}},"format":1,"name":{quote(name)},"version":{quote(version)}}}').encode()


def digest(files):
    lines = "".join(f"{sha256(files[path].encode()).hexdigest()}  {len(files[path].encode())}  {path}\n"
                    for path in sorted(files, key=str.encode))
    return "k1:" + sha256(lines.encode()).hexdigest()


class Packages(RegistryFixture):
    NAME, VERSION = "kscript/demo", "1.0.0-rc.1"

    def files(self, **manifest):
        text = json.dumps(dict(name=self.NAME, version=self.VERSION, parts=["src/types.kscript"]) | manifest)
        return {"kscript.json": text, "src/index.kscript": 'echo "\u00e9\t\x01"\n', "src/types.kscript": "// t\n"}

    def catalogue(self, files, raw=None):
        path = self.root / f"{secrets.token_hex(6)}.json"
        keys = {f"kscript-demo/{name}": text for name, text in files.items()}
        keys["kscript-demo/README.md"] = "not part of a package"
        path.write_bytes(raw or json.dumps(dict(files=keys)).encode())
        return path

    def package(self, catalogue, error=None, name=None, version=None):
        output = self.root / secrets.token_hex(6)
        said = self.command("package", catalogue, name or self.NAME, version or self.VERSION, self.pin, output,
                            seed=self.seed, error=error)
        if error is None:
            return output, json.loads(said)
        self.assertFalse(output.exists())

    def check(self, path, error=None, name=None, version=None, pin=None):
        said = self.command("verify-package", path, name or self.NAME, version or self.VERSION, pin or self.pin,
                            error=error)
        return json.loads(said) if error is None else None

    def test_every_package_of_the_catalogue_is_written_one_way(self):
        editor = self.root / EDITOR
        manifest = json.loads((ROOT / "libraries/kscript-ide/kscript.json").read_bytes())
        with ZipFile(editor, "w") as archive:
            archive.writestr("extension/package.json", json.dumps(
                dict(name="kscript-ide", publisher="orimovo", version=manifest["version"])))
        bundle = self.root / "catalog"
        subprocess.check_output([sys.executable, "-B", ROOT / "tools/catalog.py", "--editor", editor,
                                 "--output", bundle, "--compiler", "1000.0.0", "--tag", "catalog/10.2"])
        held = json.loads((bundle / CATALOGUE).read_bytes())["files"]
        folders = sorted(key.removesuffix("/kscript.json") for key in held
                         if key.startswith("kscript-") and key.endswith("/kscript.json"))
        self.assertGreater(len(folders), 50)
        for folder in folders:
            with self.subTest(folder):
                manifest = json.loads(held[f"{folder}/kscript.json"])
                name, version = manifest["name"], manifest["version"]
                files = {path: held[f"{folder}/{path}"]
                         for path in ["kscript.json", "src/index.kscript", *manifest.get("parts", [])]}
                output, said = self.package(bundle / CATALOGUE, name=name, version=version)
                body = encoded(name, version, files)
                head, _, rest = output.read_bytes().partition(b"\n")
                self.assertEqual((len(head), head[:19], rest), (147, b"kscript-package-v1 ", body))
                self.assertEqual(said, dict(name=name, version=version, digest=digest(files),
                                            size=sum(len(t.encode()) for t in files.values()),
                                            file=sha256(body).hexdigest()))
                self.assertEqual(self.check(output, name=name, version=version), said)

    def test_a_package_is_signed_once_and_checked_with_the_public_key(self):
        catalogue = self.catalogue(self.files())
        output, said = self.package(catalogue)
        self.assertEqual(self.check(output), said)
        self.assertNotIn(b"README", output.read_bytes())
        before = output.read_bytes()
        self.command("package", catalogue, self.NAME, self.VERSION, self.pin, output, seed=self.seed, error="exists")
        self.assertEqual(output.read_bytes(), before)
        other = self.command("public-key", seed=secrets.token_hex(32))
        self.command("package", catalogue, self.NAME, self.VERSION, other, self.root / "new", seed=self.seed,
                     error="does not match")
        self.command("package", catalogue, self.NAME, self.VERSION, self.pin, self.root / "new", error=KEY)
        self.assertFalse((self.root / "new").exists())
        self.check(output, pin=other, error="signature")
        self.check(output, name="kscript/other", error="another package")
        self.check(output, version="1.0.0", error="another package")

    def test_a_changed_package_is_refused(self):
        output, _ = self.package(self.catalogue(self.files()))
        head, _, body = output.read_bytes().partition(b"\n")
        changed = self.root / "changed"
        for whole, error in (
                (head + b"\n" + body.replace(b"// t", b"// u"), "signature"),
                (head + b"\n" + body + b"\n", "not written"),
                (head + b"\n" + body.replace(b'"format":1', b'"format": 1'), "not written"),
                (head + b"\n" + body.replace(b'"format":1', b'"format":2'), "not written"),
                (head + b"\n" + body.replace(b'"format":1', b'"extra":1,"format":1'), "not written"),
                (head + b"\n" + body.replace(b'"format":1', b'"format":1,"format":1'), "twice"),
                (head.upper() + b"\n" + body, "not a signed"),
                (body, "not a signed"),
                (head, "not a signed")):
            with self.subTest(error=error, start=whole[:30]):
                changed.write_bytes(whole)
                self.check(changed, error=error)
        changed.write_bytes(b"x" * ((8 << 20) + 1))
        self.check(changed, error="invalid file or size")
        link = self.root / "link"
        link.symlink_to(output)
        self.check(link, error="invalid file or size")

    def test_what_is_no_package_is_not_signed(self):
        files = self.files()
        for changes, error in ((dict(name="kscript/other"), "another package"), (dict(version="2.0.0"), "another"),
                               (dict(parts=["lib/a.kscript"]), "invalid parts"), (dict(parts="x"), "invalid parts"),
                               (dict(parts=["src/index.kscript"]), "invalid parts"),
                               (dict(parts=["src/absent.kscript"]), "has no src/absent.kscript"),
                               (dict(parts=["src/../a"]), "has no"), (dict(parts=["src/CON"]), "has no")):
            with self.subTest(changes=changes):
                self.package(self.catalogue(files | self.files(**changes) if "parts" not in changes
                                            else files | {"kscript.json": self.files(**changes)["kscript.json"]}),
                             error=error)
        unsafe = files | {"kscript.json": self.files(parts=["src/CON"])["kscript.json"], "src/CON": "x"}
        self.package(self.catalogue(unsafe), error="unsafe path")
        twice = files | {"kscript.json": files["kscript.json"][:-1] + ',"a":{"b":1,"b":2}}'}
        self.package(self.catalogue(twice), error="twice")
        self.package(self.catalogue(files, raw=b'{"files":{},"files":{}}'), error="twice")
        self.package(self.catalogue(files | {"src/types.kscript": "x" * ((1 << 20) + 1)}), error="too large")
        for name, version in (("kscript/Demo", self.VERSION), ("demo", self.VERSION), (self.NAME, "1.0"),
                              (self.NAME, "1.0.0-rc.01")):
            self.package(self.catalogue(files), name=name, version=version, error="invalid")

    def test_an_index_is_no_package_and_a_package_is_no_index(self):
        output, _ = self.package(self.catalogue(self.files()))
        release = shutil.copytree(self.source, self.root / "release")
        self.command("sign", release, "stable", "catalog/10.2", self.pin, seed=self.seed)
        self.check(release / INDEX, error="not a signed")
        head, _, body = output.read_bytes().partition(b"\n")
        (release / INDEX).write_bytes(body)
        (release / SIGNATURE).write_bytes(bytes.fromhex(head.split()[1].decode()))
        self.command("verify", release, "stable", "catalog/10.2", self.pin, self.state, error="signature")


@unittest.skipUnless(sys.platform == "linux", "The publication job runs on Linux")
class Publication(RegistryFixture):
    """Run the workflow's Bash steps offline, with a disposable signer and no GitHub credentials."""

    def setUp(self):
        super().setUp()
        self.workflow = (ROOT / ".github/workflows/libraries.yml").read_text().split("\n  publish:\n")[1]
        self.output = self.root / "output"
        self.env = dict(PATH=os.defpath, GITHUB_REPOSITORY="test/repo", GITHUB_SHA="fixture",
                        GITHUB_RUN_NUMBER="10", GITHUB_RUN_ATTEMPT="2", GITHUB_OUTPUT=str(self.output),
                        RUNNER_TEMP=str(self.root), TEST_SIGNER=str(CLI), CHANNEL="stable",
                        STABLE_EDITOR="false", KSCRIPT_REGISTRY_PUBLIC_KEY=self.pin,
                        HAS_SIGNING_KEY="true", VARIABLE_TAG="catalog/9.1", PREVIOUS_INDEX='{"sha256":{}}',
                        VARIABLE_SHA=sha256(CLI.read_bytes()).hexdigest())
        self.env["PIN"] = self.pinned()
        for name in ASSETS:
            (self.source / name).write_text(name)
        (self.source / "SHA256SUMS").write_text("".join(
            f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in self.source.iterdir()))
        # What the job `lists` gives: here no library, see tests/publish.py.
        (self.root / "lists").mkdir()
        (self.root / "lists/sign.tsv").write_text("")
        for name in ("kscript-packages-v1.json", "kscript-withdrawn-v1.json", "kscript-rights-v2.json",
                     "kscript-bundle-v1.zip"):
            (self.root / "lists" / name).write_text("{}")

    def pinned(self, **values):
        """registry/signer.json as the released commit has it."""
        return json.dumps(dict(tag="catalog/9.1", sumsSha256="0" * 64,
                               linuxX64Sha256=sha256(CLI.read_bytes()).hexdigest()) | values)

    def step(self, name, *, fail=False, **values):
        step = self.workflow.split(f"      - id: {name}\n")[1].split("\n      - ")[0]
        script = textwrap.dedent(step.split("        run: |\n")[1])
        stub = """
            gh() {
              case "$1:$2" in
                api:*/git/ref/heads/main) echo "$GITHUB_SHA" ;;
                api:graphql) echo '{"data":{"repository":{"releases":{"nodes":[{"tagName":"catalog/9.1","isDraft":false}]}}}}' ;;
                api:*/git/ref/tags/catalog/9.1) echo cccccccccccccccccccccccccccccccccccccccc ;;
                api:*/compare/cccccccccccccccccccccccccccccccccccccccc...*) echo ahead ;;
                api:*/releases/latest) echo catalog/11.1 ;;
                api:*/contents/registry/signer.json?ref=fixture) [[ -n "$PIN" ]] || exit 1; printf %s "$PIN" | base64 ;;
                release:download)
                  if [[ "$*" == *kscript-registry-v1.json* ]]; then
                    [[ -n "$PREVIOUS_INDEX" ]] || exit 1
                    printf %s "$PREVIOUS_INDEX" > "${@: -1}"
                  else cp "$TEST_SIGNER" "$RUNNER_TEMP/signer"; fi ;;
                api:*/git/refs) echo mock-tag ;;
                release:create) echo "$*" ;;
                *) exit 2 ;;
              esac
            }
        """
        self.output.write_text("")
        result = subprocess.run(["bash", "-ec", stub + script], cwd=self.source,
                                env=self.env | values, capture_output=True, text=True, timeout=15)
        self.assertNotIn(self.seed, result.stdout + result.stderr)
        if fail:
            self.assertNotEqual(result.returncode, 0, result)
            self.assertNotIn("mock-tag", result.stdout)
            self.assertEqual(self.output.read_text(), "")
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_signer_configuration_cannot_silently_downgrade(self):
        for channel in ("stable", "prerelease"):
            for setting, value in (("KSCRIPT_REGISTRY_PUBLIC_KEY", ""), ("HAS_SIGNING_KEY", "false"),
                                   ("VARIABLE_TAG", ""), ("VARIABLE_TAG", "catalog/8.1"),
                                   ("VARIABLE_SHA", ""), ("VARIABLE_SHA", "0" * 64),
                                   ("PIN", ""), ("PIN", "{}"), ("PIN", self.pinned(tag="catalog/0.1")),
                                   # File and variables agree, and the program is another.
                                   ("PIN", self.pinned(linuxX64Sha256="1" * 64))):
                with self.subTest(channel=channel, setting=setting, value=value):
                    self.step("signer", fail=True, CHANNEL=channel, **{setting: value})

    def test_variables_that_differ_from_the_file_say_what_to_set(self):
        self.env["VARIABLE_TAG"] = "catalog/8.1"
        script = self.workflow.split("      - id: signer\n")[1].split("\n      - ")[0]
        self.assertLess(script.index("differ from registry/signer.json"), script.index("release download"))
        self.assertIn("settings/variables/actions", script)
        self.step("signer", fail=True)

    def test_nothing_is_published_without_a_key(self):
        self.env.update(KSCRIPT_REGISTRY_PUBLIC_KEY="", HAS_SIGNING_KEY="false", VARIABLE_TAG="", VARIABLE_SHA="")
        for channel, editor in (("stable", "true"), ("stable", "false"), ("prerelease", "false")):
            with self.subTest(channel=channel, editor=editor):
                self.step("signer", fail=True, CHANNEL=channel, STABLE_EDITOR=editor)
                for verified in ("skipped", "failure", "", "success"):
                    self.step("release", fail=True, CHANNEL=channel, VERIFIED=verified)

    def test_native_builds_add_only_their_programs(self):
        """They run other people's build scripts, and what they leave behind is signed next."""
        native = self.root / "native"
        native.mkdir()
        windows = [name.replace("services", "desktop") for name in ASSETS if "services" in name]
        for name in windows:
            (native / name).write_text(name)
        catalogue = json.loads((self.source / CATALOGUE).read_bytes())
        catalogue["programs"] = {"desktop": {name: {
            "name": name, "sha256": sha256(name.encode()).hexdigest()} for name in windows}}
        (self.source / CATALOGUE).write_text(json.dumps(catalogue))
        (self.source / "SHA256SUMS").write_text("".join(
            f"{sha256((self.source / name).read_bytes()).hexdigest()}  {name}\n" for name in (CATALOGUE, EDITOR)))
        expected = {p.name: p.read_bytes() for p in self.source.iterdir() if p.name != "SHA256SUMS"}
        expected |= {name: name.encode() for name in windows}
        for name in ASSETS:
            (self.source / name).rename(native / name)
        planted = b'{"files":{"planted":"echo 1"}}'
        (native / CATALOGUE).write_bytes(planted)
        (native / "library-planted.zip").write_bytes(b"planted")
        (native / "SHA256SUMS").write_text(f"{sha256(planted).hexdigest()}  {CATALOGUE}\n")
        # As Actions does before the step: merge the artifacts into the folder that the job names.
        folder = self.workflow.split("pattern: native-*\n          path: ")[1].split("\n")[0]
        if folder != native.name:
            shutil.copytree(native, self.source, dirs_exist_ok=True)
        self.step("collect")
        self.assertEqual({p.name: p.read_bytes() for p in self.source.iterdir() if p.name != "SHA256SUMS"}, expected)
        listed = [line.split()[1] for line in (self.source / "SHA256SUMS").read_text().splitlines()]
        self.assertEqual(sorted(listed), sorted(expected))
        # A program that the catalogue does not name is not published under its name.
        for name in [*ASSETS, *windows]:
            (self.source / name).rename(native / name)
        (native / windows[0]).write_text("another one")
        (self.source / "SHA256SUMS").write_text(
            f"{sha256((self.source / CATALOGUE).read_bytes()).hexdigest()}  {CATALOGUE}\n")
        self.step("collect", fail=True)

    def test_mismatch_and_tampering_stop_publication(self):
        self.step("signer")
        self.step("sign", fail=True, KSCRIPT_REGISTRY_SIGNING_KEY=secrets.token_hex(32))
        self.assertFalse((self.source / INDEX).exists())
        self.step("sign", KSCRIPT_REGISTRY_SIGNING_KEY=self.seed)
        (self.source / SIGNATURE).write_bytes(bytes(64))
        self.step("verify", fail=True)
        self.step("release", fail=True, VERIFIED="failure")

    def signed_release(self):
        self.step("signer")
        self.step("sign", KSCRIPT_REGISTRY_SIGNING_KEY=self.seed)
        self.step("verify")
        result = self.step("release", VERIFIED="success")
        for name in (INDEX, SIGNATURE):
            self.assertIn(name + ": OK", result)
        return result

    def add_rights(self):
        (self.source / RIGHTS).write_text(RIGHTS)
        with (self.source / "SHA256SUMS").open("a") as sums:
            sums.write(f"{sha256(RIGHTS.encode()).hexdigest()}  {RIGHTS}\n")

    def unsigned_by_an_earlier_signer(self):
        """A release folder whose signed index does not name the list of rights."""
        self.signed_release()
        self.add_rights()

    def test_a_signed_list_of_rights_is_published(self):
        self.add_rights()
        self.assertIn(f" {RIGHTS} kscript-bundle-v1.zip kscript-packages-v1.json kscript-rights-v2.json "
                      "kscript-withdrawn-v1.json SHA256SUMS ", self.signed_release())

    def test_an_unsigned_list_of_rights_stays_out(self):
        self.unsigned_by_an_earlier_signer()
        result = self.step("release", VERIFIED="success")
        self.assertIn("release create catalog/10.2 ", result)
        self.assertNotIn(f" {RIGHTS} ", result)
        self.assertNotIn(RIGHTS, (self.source / "SHA256SUMS").read_text())

    def test_the_list_of_rights_cannot_be_dropped_again(self):
        self.unsigned_by_an_earlier_signer()
        # The release before had it, or what it had cannot be read.
        for previous in (json.dumps({"sha256": {RIGHTS: "0" * 64}}), "", "not an index"):
            with self.subTest(previous=previous):
                self.step("release", fail=True, VERIFIED="success", PREVIOUS_INDEX=previous)

    def test_verified_stable_is_latest(self):
        self.assertIn("--verify-tag --latest ", self.signed_release())

    def test_verified_preview_stays_off_latest(self):
        self.env["CHANNEL"] = "prerelease"
        self.assertIn("--prerelease --latest=false", self.signed_release())

    def test_a_lone_index_or_signature_is_not_published(self):
        self.env["CHANNEL"] = "prerelease"
        self.signed_release()
        for name in (INDEX, SIGNATURE):
            with self.subTest(name=name):
                content = (self.source / name).read_bytes()
                (self.source / name).write_bytes(b"")
                self.step("release", fail=True, VERIFIED="success")
                (self.source / name).write_bytes(content)


@unittest.skipIf(os.name == "nt", "the command is for macOS and Linux")
class PublisherKey(RegistryFixture):
    """Run tools/publisher_key.sh against a stand-in for gh that only records what it is given."""

    GH = """#!/usr/bin/env bash
        case "$*" in *"${FAKE_FAIL:-nothing fails}"*) exit 1 ;; esac
        case "$1:$2" in
          api:repos/orimovo/*) [ "$3 $4" = "--hostname github.com" ] || exit 2; [ "$2" = "repos/$FAKE_FOREIGN" ] && echo false || echo true ;;
          secret:list) [ -z "$FAKE_REFUSE" ] || exit 1; printf %s "$FAKE_EXISTING" ;;
          release:download) while [ "$1" != --dir ]; do shift; done; cp "$FAKE_RELEASE"/* "$2" ;;
          secret:set) printf '%s\n' "$*" >> "$FAKE_LOG"; cat > "$FAKE_SECRET"; ! env | grep -qF "$(cat "$FAKE_SECRET")" ;;
          variable:set) printf '%s\n' "$*" >> "$FAKE_LOG" ;;
          *) exit 2 ;;
        esac
    """

    OP = """#!/usr/bin/env bash
        ! env | grep -qE '=[0-9a-f]{64}$|^OP_(CONNECT_HOST|CONNECT_TOKEN|FORMAT|DEBUG)=' || exit 3
        printf '%s\\n' "$*" >> "$FAKE_OP_LOG"
        case "$1:$2" in
          vault:get) [ "$3" = "$FAKE_VAULT" ] ;;
          item:create) cat > "$FAKE_OP_ITEM"; cat "$FAKE_OP_ITEM"; [ -z "$FAKE_OP_REFUSE" ] || { cat "$FAKE_OP_ITEM" >&2; exit 1; } ;;
          item:get) case "$*" in *" --reveal") ;; *) echo hidden; exit ;; esac
                    [ -z "$FAKE_OP_CHANGED" ] && sed -E 's/.*"CONCEALED","value":"([^"]*)".*/\\1/' "$FAKE_OP_ITEM" || echo other ;;
          *) exit 2 ;;
        esac
    """

    def setUp(self):
        super().setUp()
        self.release = self.root / "release"
        self.release.mkdir()
        tools = self.root / "bin"
        tools.mkdir()
        (tools / "gh").write_text(textwrap.dedent(self.GH))
        (tools / "op").write_text(textwrap.dedent(self.OP))
        for name in ("gh", "op"):
            (tools / name).chmod(0o755)
        for name in ASSETS:
            if name.startswith("kscript-registry-") and not name.endswith(".exe"):
                shutil.copy(CLI, self.release / name)
        self.linux = sha256(CLI.read_bytes()).hexdigest()
        sums = "".join(f"{self.linux}  {p.name}\n" for p in sorted(self.release.iterdir()))
        (self.release / "SHA256SUMS").write_text(sums)
        self.log, self.secret = self.root / "log", self.root / "secret"
        self.op_log, self.item = self.root / "op-log", self.root / "item"
        # The real command pins a published release. Pin this one instead.
        self.pin_file = self.root / "registry/signer.json"
        self.pin_file.parent.mkdir()
        self.pin_file.write_text(json.dumps(dict(tag="catalog/1364.1", sumsSha256=sha256(sums.encode()).hexdigest(),
                                                 linuxX64Sha256=self.linux), indent=2))
        self.script = self.root / "tools/publisher_key.sh"
        self.script.parent.mkdir()
        shutil.copy(ROOT / "tools/publisher_key.sh", self.script)
        self.env = os.environ | dict(PATH=f"{tools}{os.pathsep}{os.environ['PATH']}", FAKE_REFUSE="",
                                     FAKE_EXISTING="", FAKE_FAIL="", FAKE_FOREIGN="", FAKE_RELEASE=str(self.release),
                                     FAKE_LOG=str(self.log), FAKE_SECRET=str(self.secret), FAKE_VAULT="Private",
                                     FAKE_OP_LOG=str(self.op_log), FAKE_OP_ITEM=str(self.item), FAKE_OP_REFUSE="",
                                     FAKE_OP_CHANGED="")

    def run_command(self, *args, fail=False, trace=False, changed=False, **values):
        command = ["bash", *(["-x"] if trace else []), str(self.script), *args]
        result = subprocess.run(command, env=self.env | values, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode != 0, fail, result.stderr)
        if fail:
            self.assertEqual(self.log.exists() or self.secret.exists(), changed)
        return result.stdout + result.stderr

    def test_the_signer_comes_from_the_pin_file(self):
        good = json.loads(self.pin_file.read_text())
        for content in (None, "{}", json.dumps(good | dict(sumsSha256="0" * 64), indent=2),
                        json.dumps(good | dict(linuxX64Sha256="0" * 64), indent=2)):
            with self.subTest(content=content):
                if content is None:
                    self.pin_file.unlink()
                else:
                    self.pin_file.write_text(content)
                self.run_command(fail=True)

    def test_stores_a_matching_pair_and_never_shows_the_private_part(self):
        for trace in (False, True):
            self.log.unlink(missing_ok=True)
            shown = self.run_command(trace=trace)
            seed, log = self.secret.read_text(), self.log.read_text()
            self.assertRegex(seed, r"^[0-9a-f]{64}$")
            self.assertNotIn(seed, shown + log)
            public = self.command("public-key", seed=seed)
            self.assertIn(public, shown)
            # Each repository with its host, which GH_HOST would change otherwise.
            libraries, compiler = "github.com/orimovo/kscript-libraries", "github.com/orimovo/kscript-lang"
            *variables, stored = [line.split() for line in log.splitlines()]
            self.assertEqual(stored[2:], [KEY, "-R", libraries, "--env", "registry-release"])
            self.assertEqual({(x[2], x[4], x[6]) for x in variables}, {
                ("KSCRIPT_REGISTRY_PUBLIC_KEY", libraries, public),
                ("KSCRIPT_REGISTRY_SIGNER_TAG", libraries, "catalog/1364.1"),
                ("KSCRIPT_REGISTRY_SIGNER_SHA256", libraries, self.linux),
                ("KSCRIPT_CATALOGUE_PUBLIC_KEY", compiler, public),
            })

    def test_keeps_a_checked_copy_in_1password_when_told(self):
        self.run_command()
        self.assertFalse(self.op_log.exists())
        for trace in (False, True):
            self.op_log.unlink(missing_ok=True)
            shown = self.run_command("--1password", "Private", trace=trace)
            seed, item = self.secret.read_text(), json.loads(self.item.read_text())
            public = self.command("public-key", seed=seed)
            self.assertEqual([x["value"] for x in item["fields"]], [seed, public])
            self.assertEqual(item["fields"][0]["type"], "CONCEALED")
            self.assertIn(public, item["title"])
            self.assertNotIn(seed, shown + self.op_log.read_text())

    def test_github_stays_unchanged_without_the_copy_in_1password(self):
        self.run_command("--1password", fail=True)
        self.run_command("--1password", "--replace", fail=True)
        self.run_command("--1password", "Other", fail=True)
        for problem in ("FAKE_OP_REFUSE", "FAKE_OP_CHANGED"):
            with self.subTest(problem=problem):
                shown = self.run_command("--1password", "Private", fail=True, **{problem: "1"})
                # The stand-in repeats what it was given in its error, as a real program might.
                self.assertNotIn(json.loads(self.item.read_text())["fields"][0]["value"], shown)

    def test_1password_settings_cannot_redirect_the_copy(self):
        self.run_command("--1password", "Private", OP_CONNECT_HOST="http://127.0.0.1", OP_CONNECT_TOKEN="x",
                         OP_FORMAT="json", OP_DEBUG="true")

    def test_the_same_command_repairs_a_run_that_stopped(self):
        steps = ("KSCRIPT_REGISTRY_SIGNER_TAG", "KSCRIPT_REGISTRY_SIGNER_SHA256", "KSCRIPT_CATALOGUE_PUBLIC_KEY",
                 "secret set")
        for step in steps:
            with self.subTest(step=step):
                self.run_command(fail=True, changed=True, FAKE_FAIL=step)
                self.assertFalse(self.secret.exists())  # Or the next run would find a key and refuse.
                self.run_command()
                public = self.command("public-key", seed=self.secret.read_text())
                self.assertEqual([x.split()[-1] for x in self.log.read_text().splitlines() if "PUBLIC_KEY" in x][-2:],
                                 [public] * 2)
                self.log.unlink()
                self.secret.unlink()

    def test_no_other_command_gets_the_key_in_its_environment(self):
        # A shell passes on a variable that was exported before, whatever is in it now.
        for inherited in (dict(seed="old"), dict(SHELLOPTS="allexport")):
            with self.subTest(**inherited):
                self.run_command(**inherited)

    def test_makes_a_new_key_each_time_and_replaces_only_when_told(self):
        self.run_command()
        first = self.secret.read_text()
        self.log.unlink()
        self.secret.unlink()
        self.run_command(fail=True, FAKE_EXISTING=KEY + "\n")
        self.run_command("--replace", FAKE_EXISTING=KEY + "\n")
        self.assertNotEqual(first, self.secret.read_text())

    def test_changes_nothing_when_it_cannot_trust_what_it_reads(self):
        self.run_command(fail=True, FAKE_REFUSE="1")
        for repository in ("orimovo/kscript-libraries", "orimovo/kscript-lang"):
            self.run_command(fail=True, FAKE_FOREIGN=repository)
        self.run_command("--force", fail=True)
        with (self.release / "SHA256SUMS").open("a") as sums:
            sums.write("0" * 64 + "  extra\n")
        self.run_command(fail=True)

    def test_refuses_a_changed_signing_program(self):
        for path in self.release.glob("kscript-registry-*"):
            with path.open("ab") as program:
                program.write(b"x")
        self.run_command(fail=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python3 -B tests/registry.py PATH_TO_KSCRIPT_REGISTRY")
    CLI = Path(sys.argv.pop(1)).resolve()
    unittest.main()
