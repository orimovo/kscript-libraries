"""Check how the programs of a release get into its catalogue."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import programs

CATALOG = "kscript-libraries-v1.json"


class Programs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.catalogue, self.native = self.root / "catalogue", self.root / "native"
        self.catalogue.mkdir()
        self.native.mkdir()
        self.old = json.dumps({"files": {"a": "é"}, "ideSha256": "0" * 64, "schemaVersion": 1}).encode()
        (self.catalogue / CATALOG).write_bytes(self.old)
        (self.catalogue / "SHA256SUMS").write_text(
            f"{sha256(self.old).hexdigest()}  {CATALOG}\n{'0' * 64}  kscript-ide.vsix\n")
        for name in programs.NAMES:
            for system in programs.SYSTEMS:
                self.path(name, system).write_bytes(programs.HEAD[system.split("-")[0]] + f"{name} {system}".encode())

    def path(self, name, system):
        return self.native / (f"kscript-{name}-{system}" + (".exe" if "windows" in system else ""))

    def add(self, tag="catalog/12.3"):
        programs.add(self.catalogue, self.native, tag)

    def reject(self, **values):
        with self.assertRaises((ValueError, OSError)):
            self.add(**values)
        self.assertEqual((self.catalogue / CATALOG).read_bytes(), self.old)

    def test_every_program_has_its_file_size_and_digest(self):
        self.add()
        data = (self.catalogue / CATALOG).read_bytes()
        catalogue = json.loads(data)
        self.assertEqual({key: catalogue[key] for key in ("files", "ideSha256", "schemaVersion")}, json.loads(self.old))
        self.assertEqual({name: len(systems) for name, systems in catalogue["programs"].items()}, {"desktop": 6, "services": 6})
        for name, systems in catalogue["programs"].items():
            for system, entry in systems.items():
                file = self.path(name, system)
                self.assertEqual(entry, {"name": file.name, "tag": "catalog/12.3", "size": file.stat().st_size,
                                         "sha256": sha256(file.read_bytes()).hexdigest()})
        lines = (self.catalogue / "SHA256SUMS").read_text().splitlines()
        self.assertEqual(lines, [f"{sha256(data).hexdigest()}  {CATALOG}", f"{'0' * 64}  kscript-ide.vsix"])

    def test_a_release_without_one_of_them_is_refused(self):
        for system in programs.SYSTEMS:
            file = self.path("desktop", system)
            data = file.read_bytes()
            for wrong in (None, b"", b"#!/bin/sh\n"):
                with self.subTest(system=system, wrong=wrong):
                    file.unlink()
                    if wrong is not None:
                        file.write_bytes(wrong)
                    self.reject()
                    file.write_bytes(data)
        real = self.path("services", "linux-x64")
        with real.open("ab") as large:
            large.truncate(programs.LIMIT + 1)
        self.reject()
        real.rename(self.native / "elsewhere")
        real.symlink_to(self.native / "elsewhere")
        self.reject()

    def test_only_a_finished_catalogue_of_a_release_gets_them(self):
        for tag in ("", "v1.0.0", "catalog/0.1", "catalog/1", "catalog/1.1/x"):
            self.reject(tag=tag)
        sums = self.catalogue / "SHA256SUMS"
        text = sums.read_text()
        for wrong in (text.replace(CATALOG, "other.json"), "0" * 64 + f"  {CATALOG}\n", text + text):
            sums.write_text(wrong)
            self.reject()
        sums.write_text(text)
        self.add()
        with self.assertRaises(ValueError):
            self.add()


if __name__ == "__main__":
    unittest.main()
