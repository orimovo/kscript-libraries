"""Check the release assets with disposable copies of the library tree."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
CATALOG = "kscript-libraries-v1.json"
EDITOR = "kscript-ide.vsix"


class Catalog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.libs = self.root / "libraries"
        shutil.copytree(ROOT / "libraries", self.libs)
        # Keep both channel tests independent of the checkout's current versions.
        for path in self.libs.glob("kscript-*/kscript.json"):
            data = json.loads(path.read_bytes())
            # A package's compiler range has its own test.
            data.pop("kscript", None)
            path.write_text(json.dumps(data | {"version": "1.2.3+build-1"}))
        (self.root / "tools").mkdir()
        for tool in ("catalog.py", "compiler_range.py", "releases.py", "editor_update.py"):
            shutil.copyfile(ROOT / "tools" / tool, self.root / "tools" / tool)
        self.manifest = self.libs / "kscript-io/kscript.json"
        self.entry = self.libs / "kscript-io/src/index.kscript"
        self.editor = self.root / EDITOR
        self.output = self.root / "new output"
        metadata = dict(publisher="orimovo", name="kscript-ide", version="1.2.3+build-1")
        with ZipFile(self.editor, "w") as archive:
            archive.writestr("extension/package.json", json.dumps(metadata))

    def cli(self, *extra):
        return subprocess.run([sys.executable, "-B", self.root / "tools/catalog.py",
                               "--editor", self.editor, "--output", self.output, *extra],
                              capture_output=True, text=True)

    def bundle(self, channel):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), channel)
        return {p.name: p.read_bytes() for p in self.output.iterdir()}

    def reject(self):
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertFalse(self.output.exists())

    def test_provider_layout_preserves_catalogue_and_rejects_collisions(self):
        original = self.bundle("stable")
        self.output = self.root / "relocated"
        providers = self.root / "providers"
        providers.mkdir()
        package = self.libs / "kscript-io"
        moved = package.rename(providers / package.name)
        self.assertEqual(original, self.bundle("stable"))
        self.output = self.root / "ambiguous"
        shutil.copytree(moved, package)
        self.reject()

    def test_starter_lock_holds_the_sources_of_this_tree(self):
        # The full run finds a stale one too, but a pull request does not have it.
        lock = json.loads((ROOT / "libraries/_starter/kscript.lock").read_bytes())
        for name, entry in lock["files"].items():
            if name.startswith("kscript-"):
                digest = sha256((ROOT / "libraries" / name).read_bytes()).hexdigest()
                self.assertEqual(entry["sha256"], digest, f"run kscript lock again: {name}")

    def test_starter_lock_matches_the_starter_manifest_not_the_example_environment(self):
        # libraries/kscript.json is the environment library examples resolve
        # against. The web starter's manifest and its lock are kept apart.
        files = json.loads(self.bundle("stable")[CATALOG])["files"]
        digest = sha256(files["kscript.json"].encode("utf-8")).hexdigest()
        self.assertIn(digest, files["kscript.lock"])
        self.assertNotEqual(files["kscript.json"], (self.libs / "kscript.json").read_bytes().decode())

    def test_the_issues_starter_is_the_tested_example_with_the_client(self):
        self.assertFalse(any(k.startswith("_starter/issues/") for k in json.loads(self.bundle("stable")[CATALOG])["files"]))
        shutil.copytree(ROOT / "examples/issues-web", self.root / "examples/issues-web")
        (self.root / "tests").mkdir(exist_ok=True)
        shutil.copyfile(ROOT / "tests/issue-contract.test.kscript", self.root / "tests/issue-contract.test.kscript")
        self.output = self.root / "with starter"
        files = json.loads(self.bundle("stable")[CATALOG])["files"]
        # Every source of the example ships, and every package it names is here.
        for path in (ROOT / "examples/issues-web").glob("*.kscript"):
            self.assertEqual(files["_starter/issues/" + path.name], path.read_bytes().decode())
        named = json.loads(files["_starter/issues/kscript.json"])["dependencies"]
        self.assertNotIn("path", named.pop("kscript/mcp"))
        for dep in named.values():
            self.assertIn(dep["path"] + "/src/index.kscript", files)
        # A missing source is an error, not a smaller starter.
        (self.root / "examples/issues-web/STARTER.md").unlink()
        self.output = self.root / "incomplete"
        self.reject()
        # Without one of its packages there is no starter at all.
        shutil.copyfile(ROOT / "examples/issues-web/STARTER.md", self.root / "examples/issues-web/STARTER.md")
        waiting = {"kscript/view"}
        for _ in self.libs.glob("kscript-*"):  # And the packages that need it.
            for path in self.libs.glob("kscript-*/kscript.json"):
                data = json.loads(path.read_bytes())
                if data["name"] in waiting or waiting & data["dependencies"].keys():
                    waiting.add(data["name"])
                    path.write_text(json.dumps(data | {"kscript": ">=9.0.0"}))
        self.output = self.root / "without view"
        self.assertEqual(self.cli("--compiler", "0.5.0").returncode, 0)
        files = json.loads((self.output / CATALOG).read_bytes())["files"]
        self.assertFalse(any(k.startswith("_starter/") for k in files))

    def test_the_sign_in_pages_come_with_the_browser_half_of_their_package(self):
        files = json.loads(self.bundle("stable")[CATALOG])["files"]
        pages = {k.removeprefix("_starter/auth/"): v for k, v in files.items() if k.startswith("_starter/auth/")}
        self.assertEqual(pages.pop("passkeys/public/passkey.js"), (self.libs / "kscript-auth/client/passkey.js").read_bytes().decode())
        kept = {p.relative_to(self.libs / "_starter/auth").as_posix(): p.read_bytes().decode()
                for p in (self.libs / "_starter/auth").rglob("*") if p.is_file()}
        self.assertEqual(pages, kept)
        # A missing file is an error, not fewer pages.
        (self.libs / "_starter/auth/password/auth.test.kscript").unlink()
        self.output = self.root / "incomplete"
        self.reject()

    def test_compiler_range_keeps_only_supported_packages(self):
        graph = self.libs / "kscript-graph/kscript.json"
        graph.write_text(json.dumps(json.loads(graph.read_bytes()) | {"kscript": ">=0.5.0"}))
        self.reject()  # A declared range needs the bundled compiler version.
        self.output = self.root / "old"
        result = self.cli("--compiler", "0.4.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        files = json.loads((self.output / CATALOG).read_bytes())["files"]
        self.assertFalse(any(key.startswith("kscript-graph/") for key in files))
        self.assertIn("kscript-io/kscript.json", files)
        self.output = self.root / "new"
        self.assertEqual(self.cli("--compiler", "0.5.0").returncode, 0)
        files = json.loads((self.output / CATALOG).read_bytes())["files"]
        self.assertIn("kscript-graph/src/index.kscript", files)
        for bad in ("not a range", ""):
            graph.write_text(json.dumps(json.loads(graph.read_bytes()) | {"kscript": bad}))
            self.output = self.root / f"bad{len(bad)}"
            self.assertNotEqual(self.cli("--compiler", "0.5.0").returncode, 0)
            self.assertFalse(self.output.exists())
        # A package that stays must find each package it needs.
        graph.write_text(json.dumps(json.loads(graph.read_bytes()) | {"kscript": ">=9.0.0"}))
        io = json.loads(self.manifest.read_bytes())
        self.manifest.write_text(json.dumps(io | {"dependencies": {"kscript/graph": {"shared": True}}}))
        self.output = self.root / "broken"
        self.assertNotEqual(self.cli("--compiler", "0.5.0").returncode, 0)
        self.assertFalse(self.output.exists())
        self.manifest.write_text(json.dumps(io | {"dependencies": {"kscript/graph": {"shared": True}}, "kscript": ">=9.0.0"}))
        self.assertEqual(self.cli("--compiler", "0.5.0").returncode, 0)
        self.manifest.write_text(json.dumps(io))
        ide = self.libs / "kscript-ide/kscript.json"
        graph.write_text(json.dumps(json.loads(graph.read_bytes()) | {"kscript": "*"}))
        ide.write_text(json.dumps(json.loads(ide.read_bytes()) | {"kscript": ">=9.0.0"}))
        self.output = self.root / "no-editor"
        self.assertNotEqual(self.cli("--compiler", "0.5.0").returncode, 0)

    def test_build_download_and_extension(self):
        builds = self.root / "builds"
        chrome = builds / "library-chrome"
        chrome.mkdir(parents=True)
        with ZipFile(chrome / "chrome.zip", "w") as archive:
            archive.writestr("manifest.json", '{"manifest_version":3}')
        extra = self.libs / "kscript-html/ci"
        extra.mkdir(exist_ok=True)
        (extra / "build.sh").touch()
        html = builds / "library-html"
        html.mkdir()
        (html / "sample.txt").write_text("example")
        args = [sys.executable, "-B", self.root / "tools/catalog.py", "--editor", self.editor,
                "--builds", builds, "--tag", "catalog/42.1", "--output", self.output]
        subprocess.run(args, check=True)
        catalog = self.output / CATALOG
        assets = json.loads(catalog.read_bytes())["artifacts"]
        self.assertEqual(set(assets), {"chrome", "html"})
        with ZipFile(BytesIO((self.output / "library-html.zip").read_bytes())) as archive:
            self.assertEqual(archive.read("sample.txt"), b"example")
        package = self.output / "library-chrome.zip"
        destination = self.root / "extension"
        install = [sys.executable, ROOT / "tools/kscript-library", "chrome", "extension",
                   "--catalog", catalog, "--archive", package, "--output", destination]
        subprocess.run(install, check=True)
        self.assertTrue((destination / "manifest.json").is_file())
        self.assertNotEqual(subprocess.run(install, capture_output=True).returncode, 0)
        install[-1] = self.root / "invalid"
        package.write_bytes(b"tampered")
        self.assertNotEqual(subprocess.run(install, capture_output=True).returncode, 0)
        self.assertFalse(install[-1].exists())
        with ZipFile(package, "w") as archive:
            archive.writestr("../escape.js", "bad")
            archive.writestr("manifest.json", '{"manifest_version":3}')
        assets["chrome"].update(size=package.stat().st_size, sha256=sha256(package.read_bytes()).hexdigest())
        catalog.write_text(json.dumps({"artifacts": assets}))
        self.assertNotEqual(subprocess.run(install, capture_output=True).returncode, 0)
        self.assertFalse((self.root / "escape.js").exists())

    def test_editor_refresh_leaves_unrelated_packages_and_web_lock_on_stable(self):
        base = self.root / "stable"
        shutil.copytree(self.libs, base)
        self.entry.write_text("do not promote this source")
        self.manifest.write_text(json.dumps(json.loads(self.manifest.read_bytes()) | {"version":"1.2.4-rc.1"}))
        (self.libs / "_starter/kscript.lock").write_text("preview lock")
        (self.libs / "kscript-lsp/src/index.kscript").write_text("new editor protocol")
        command = [sys.executable, "-B", self.root / "tools/editor_update.py", base,
                   "--editor", self.editor, "--output", self.output]
        subprocess.run(command, check=True)
        files = json.loads((self.output / CATALOG).read_bytes())["files"]
        self.assertEqual(files["kscript-lsp/src/index.kscript"], "new editor protocol")
        self.assertEqual(files["kscript-io/src/index.kscript"], (base / "kscript-io/src/index.kscript").read_bytes().decode())
        self.assertEqual(files["kscript.lock"], (base / "_starter/kscript.lock").read_bytes().decode())

    def test_exact_sources_checksums_and_repeatability(self):
        self.entry.write_bytes('echo "🧭"\r\n'.encode("utf-8"))
        assets = self.bundle("stable")
        self.output = self.root / "second"
        self.assertEqual(assets, self.bundle("stable"))
        self.assertEqual(set(assets), {CATALOG, EDITOR, "SHA256SUMS"})
        self.assertEqual(assets[EDITOR], self.editor.read_bytes())
        expected = "".join(f"{sha256(assets[name]).hexdigest()}  {name}\n"
                           for name in (CATALOG, EDITOR))
        self.assertEqual(assets["SHA256SUMS"], expected.encode("ascii"))
        names = ["kscript.json", "web.kscript", "kscript.lock",
                 "_components/home.kscript", "_components/hello-card.kscript"]
        for folder in self.libs.glob("kscript-*"):
            names.extend([folder.name + "/kscript.json", folder.name + "/src/index.kscript"])
            manifest = json.loads((folder / "kscript.json").read_bytes())
            names.extend(folder.name + "/" + name for name in manifest.get("parts", []))
        moved = {"kscript.json": "_starter/kscript.json", "kscript.lock": "_starter/kscript.lock"}
        files = {name: (self.libs / moved.get(name, name)).read_bytes().decode("utf-8") for name in names}
        for path in (self.libs / "_starter/auth").rglob("*.kscript"):
            files[path.relative_to(self.libs).as_posix()] = path.read_bytes().decode("utf-8")
        files["_starter/auth/passkeys/public/passkey.js"] = (self.libs / "kscript-auth/client/passkey.js").read_bytes().decode("utf-8")
        self.assertEqual(json.loads(assets[CATALOG]), dict(
            schemaVersion=1, ideSha256=sha256(assets[EDITOR]).hexdigest(), files=files))

    def test_the_tested_compiler_is_recorded_only_as_a_full_commit(self):
        self.assertEqual(self.cli("--tested-compiler", "a" * 40).returncode, 0)
        self.assertEqual(json.loads((self.output / CATALOG).read_bytes())["testedCompiler"], "a" * 40)
        for bad in ("", "main", "a" * 39, "A" * 40, "a" * 40 + "\n"):
            self.output = self.root / "refused"
            with self.subTest(bad=bad):
                self.assertNotEqual(self.cli("--tested-compiler", bad).returncode, 0)
                self.assertFalse(self.output.exists())

    def test_every_tagged_package_version_is_listed_for_lib_update(self):
        def git(*args):
            subprocess.run(["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                            "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
                            "-c", "core.autocrlf=false", *args], check=True, capture_output=True)

        manifest = self.manifest.read_bytes()
        source = self.entry.read_bytes()
        parts = [(self.libs / "kscript-io" / name).read_bytes()
                 for name in json.loads(manifest).get("parts", [])]
        git("init", "-q")
        git("add", "libraries")
        git("commit", "-qm", "packages")
        git("tag", "io/v1.2.3+build-1")
        git("tag", "catalog/1.1")
        # A later change has no tag, so it is no release yet.
        self.entry.write_bytes(source + b"\n")
        digests = "".join(sha256(text).hexdigest() for text in [source, *parts])
        code = sha256(digests.encode()).hexdigest() if parts else digests
        both = sha256(manifest).hexdigest() + code
        files = json.loads(self.bundle("stable")[CATALOG])["files"]
        self.assertEqual(files["released.txt"],
                         f"kscript/io 1.2.3+build-1 {sha256(both.encode()).hexdigest()}\n")

    def test_contracts_are_explicit_relative_and_distinct(self):
        data = json.loads(self.manifest.read_bytes())
        for parts in ([], ["src/index.kscript"], ["src/../other.kscript"], ["src/missing.kscript"],
                      ["src/types.kscript"] * 2, ["./src/types.kscript"], ["../types.kscript"]):
            with self.subTest(parts=parts):
                self.manifest.write_text(json.dumps(data | {"parts": parts}))
                self.reject()

    def test_a_catalogue_package_imports_no_file_of_its_own(self):
        # A path dependency can, so the package's own tests pass. From the
        # catalogue the compiler refuses the import.
        source = self.entry.read_bytes()
        for line in (b'import "./tables.kscript" as tables\n', b'import "../tables.kscript" as tables\n'):
            with self.subTest(line=line):
                self.entry.write_bytes(line + source)
                self.reject()

    def test_prerelease_of_any_library_prevents_latest(self):
        data = json.loads(self.manifest.read_bytes())
        self.manifest.write_text(json.dumps(data | {"version": "1.0.0-rc.1+build"}))
        self.bundle("prerelease")

    def test_invalid_package_or_mismatched_editor(self):
        data = json.loads(self.manifest.read_bytes())
        for bad in (dict(name="kscript/math"), dict(version="1.0"), dict(kind="app"),
                    dict(exports={".": "../other.kscript"})):
            with self.subTest(bad=bad):
                self.manifest.write_text(json.dumps(data | bad))
                self.reject()
        self.manifest.write_text(json.dumps(data))
        with ZipFile(self.editor, "w") as archive:
            archive.writestr("extension/package.json", json.dumps(
                dict(publisher="other", name="kscript-ide", version="0.1.0")))
        self.reject()

    def test_asset_limits_and_encoding(self):
        self.entry.write_bytes(b"\xff")
        self.reject()
        self.entry.write_bytes(b"x" * (4 * 1024 * 1024))
        self.reject()
        self.entry.write_bytes(b"echo 1")
        # Keep a valid ZIP central directory. Padding the archive externally
        # could make ZIP parsing fail independently of the asset byte limit.
        with ZipFile(self.editor, "a") as archive:
            archive.writestr("extension/icon.png", bytes(128 * 1024))
        self.reject()

    def test_full_editor_fits_the_developer_budget(self):
        with ZipFile(self.editor, "a") as archive:
            archive.writestr("extension/icon.png", bytes(85 * 1024))
        self.bundle("stable")

    def test_no_links_or_missing_sources(self):
        outside = self.entry.parent.rename(self.root / "outside")
        self.reject()
        self.entry.parent.symlink_to(outside, target_is_directory=True)
        self.reject()

    def test_existing_output_is_preserved(self):
        self.output.mkdir()
        previous = self.output / CATALOG
        previous.write_bytes(b"previous")
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertEqual(previous.read_bytes(), b"previous")


if __name__ == "__main__":
    unittest.main()
