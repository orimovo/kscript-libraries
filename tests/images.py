"""The table of images: its form, its age, and what a registry may answer. No network."""

import contextlib
import datetime
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import images  # noqa: E402

TODAY = datetime.date(2026, 12, 25)


class Fake(images.Registry):
    """Answers as Docker Hub does. `tags` and `indexes` are what it holds."""

    def __init__(self, platforms=("amd64", "arm64"), digest=None, gone=False, extra=(), index=None):
        super().__init__()
        manifests = [{"platform": {"os": "linux", "architecture": name}} for name in platforms]
        self.index = json.dumps({"manifests": manifests}).encode() if index is None else index
        self.right = "sha256:" + sha256(self.index).hexdigest()
        self.value = self.right if digest is None else digest
        self.gone, self.extra, self.asked = gone, extra, []

    def ask(self, url, headers):
        self.asked.append(url)
        if "/token?" in url:
            return b'{"token": "open"}', {}
        if "/tags/list" in url:
            image = url.split("/v2/")[1].split("/tags/")[0]
            [line] = [line for name, line in images.LINES.values() if name == image]
            low, high = (line.replace("\\.", ".").replace(r"\d+", number) for number in ("9", "10"))
            return json.dumps({"tags": [low, high, "latest", "99.0.0", *self.extra]}).encode(), {}
        if self.gone:
            return None, {}
        return self.index, {"Docker-Content-Digest": self.value}


class Images(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.file = Path(self.folder.name) / "images.kscript"
        self.file.write_text(images.FILE.read_text())

    def run_with(self, *arguments, registry=None, today=TODAY):
        with contextlib.redirect_stdout(io.StringIO()):
            images.main(list(arguments), registry or Fake(gone=True), self.file, today)

    def refused(self, *arguments, **options):
        before = self.file.read_text()
        with self.assertRaises(images.Refused):
            self.run_with(*arguments, **options)
        self.assertEqual(self.file.read_text(), before)

    def test_the_table_of_this_revision_has_its_form(self):
        nobody = Fake()
        self.run_with("--check", registry=nobody, today=datetime.date.today())
        self.assertEqual(nobody.asked, [])

    def test_a_change_by_hand_is_refused(self):
        text = self.file.read_text()
        rows = images.read(text)
        wrong = [text + "\n", text.replace("docker.io/library/postgres", "docker.io/library/postgress"), text.replace(images.HEAD, ""),
                 text.replace(rows["postgres"]["version"], "18.1-alpine"), text.replace(rows["redis"]["digest"], "sha256:abc"),
                 text.replace(rows["redis"]["read"], "2026-13-01"), text.replace(rows["redis"]["read"], "2027-01-01"),
                 text + 'export const other: string = "x"\n', images.write({name: rows[name] for name in reversed(rows)}),
                 images.write({name: row for name, row in rows.items() if name != "redis"})]
        for changed in wrong:
            self.assertNotEqual(changed, text)
            self.file.write_text(changed)
            self.refused("--check")

    def test_renewal_stays_in_the_line_and_counts_versions_as_numbers(self):
        registry = Fake(extra=(7, None, ["17.99-alpine"]))
        self.run_with("--renew", registry=registry)
        rows = images.read(self.file.read_text())
        self.assertEqual(rows["postgres"]["version"], "17.10-alpine")
        self.assertEqual({row["digest"] for row in rows.values()}, {registry.right})
        self.assertEqual({row["read"] for row in rows.values()}, {TODAY.isoformat()})
        self.run_with("--check", "--online", registry=Fake())

    def test_an_answer_that_is_not_whole_changes_nothing(self):
        for registry in (Fake(platforms=("amd64",)), Fake(platforms=()), Fake(gone=True), Fake(digest=""), Fake(digest="sha256:x")):
            self.refused("--renew", registry=registry)
        for registry in (Fake(platforms=("arm64",)), Fake(gone=True)):
            self.refused("--check", "--online", registry=registry)

    def test_a_registry_that_answers_something_else_is_refused(self):
        # A sum that does not belong to the content, and content of another form.
        self.refused("--renew", registry=Fake(digest="sha256:" + "b" * 64))
        for index in (b"", b"7", b"[]", b"{", b'{"manifests": 7}', b'{"manifests": [7, {"platform": null}, {"platform": [1]}]}'):
            self.refused("--renew", registry=Fake(index=index))
        # The content of another image under the digest that was asked for.
        rows = images.read(self.file.read_text())
        self.refused("--check", "--online", registry=Fake(digest=rows["mySql"]["digest"]))
        self.refused("--check", "--online", registry=Fake())

    def test_other_words_are_refused(self):
        for arguments in ([], ["--online"], ["--renew", "--check"], ["--help"]):
            self.refused(*arguments)

    def test_an_old_table_is_told_and_passes(self):
        rows = images.read(self.file.read_text())
        self.assertEqual(images.old(rows, datetime.date.fromisoformat(rows["redis"]["read"]) + datetime.timedelta(days=60)), [])
        later = TODAY + datetime.timedelta(days=90)
        self.assertEqual(images.old(rows, later), list(rows))
        self.run_with("--check", today=later)


if __name__ == "__main__":
    unittest.main()
