"""The signer pin, with a disposable repository and made-up releases. Nothing is fetched."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import signer_pin  # noqa: E402
from signer_pin import PIN, PROGRAM, Stop  # noqa: E402


class SignerPin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.released = {}
        self.git("init", "-q", "-b", "main")
        self.write("registry/src/main.rs", "one")
        self.release("catalog/5.1", b"first")
        self.write(PIN, self.pin("catalog/5.1"))
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=test", "-c", "user.email=test@localhost", *args],
                                       cwd=self.root, text=True).strip()

    def write(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text)

    def commit(self, main=True):
        self.git("add", "-A")
        self.git("commit", "-qm", "change", "--allow-empty")
        head = self.git("rev-parse", "HEAD")
        if main:
            self.git("update-ref", "refs/remotes/origin/main", head)
        return head

    def release(self, tag, program, main=True):
        self.commit(main)
        self.git("tag", tag)
        sums = f"{sha256(program).hexdigest()}  {PROGRAM}\n".encode()
        self.released[tag] = {"SHA256SUMS": sums, PROGRAM: program}

    def fetch(self, _repository, tag, asset):
        return self.released[tag][asset]

    def pin(self, tag, **values):
        files = self.released[tag]
        return json.dumps(dict(tag=tag, sumsSha256=sha256(files["SHA256SUMS"]).hexdigest(),
                               linuxX64Sha256=sha256(files[PROGRAM]).hexdigest()) | values, indent=2)

    def verify(self, only=True):
        return signer_pin.verify("o/r", self.base, only, self.root, self.fetch)

    def move(self, content, main=False, **other):
        self.git("checkout", "-q", "--detach", self.base)
        self.write(PIN, content)
        for name, text in other.items():
            self.write(name, text)
        self.commit(main)

    def test_an_unchanged_pin_needs_no_rebuild(self):
        self.write("readme", "x")
        self.commit(False)
        self.assertIsNone(self.verify())

    def test_a_newer_tag_on_main_is_rebuilt(self):
        self.write("registry/src/main.rs", "two")
        self.release("catalog/6.1", b"second")
        self.base = self.git("rev-parse", "HEAD")
        self.move(self.pin("catalog/6.1"))
        self.assertEqual(self.verify(), self.git("rev-parse", "catalog/6.1"))

    def test_what_is_refused(self):
        self.write("registry/src/main.rs", "two")
        self.release("catalog/6.1", b"second")
        self.base = self.git("rev-parse", "HEAD")
        self.release("catalog/7.1", b"off main", main=False)
        self.released["catalog/4.1"] = self.released["catalog/5.1"]
        self.git("tag", "catalog/4.1", "catalog/5.1")
        for content, error in (
                (self.pin("catalog/6.1", linuxX64Sha256="0" * 64), "does not hold the digests"),
                (self.pin("catalog/6.1", sumsSha256="0" * 64), "does not hold the digests"),
                (self.pin("catalog/7.1"), "not on main"),
                (self.pin("catalog/4.1"), "is older than"),
                ("{}", "is not valid")):
            with self.subTest(error):
                self.move(content)
                with self.assertRaisesRegex(Stop, error):
                    self.verify()
        self.move(self.pin("catalog/4.1", goesBackFrom="catalog/5.1"))
        self.assertTrue(self.verify())
        self.move(self.pin("catalog/6.1"), other="x")
        with self.assertRaisesRegex(Stop, "changes nothing else"):
            self.verify()
        # A queue commit holds what is queued with it.
        self.assertTrue(self.verify(only=False))
        (self.root / PIN).unlink()
        self.commit(False)
        with self.assertRaisesRegex(Stop, "is missing"):
            self.verify()

    def test_a_program_that_its_list_does_not_name_is_refused(self):
        self.released["catalog/5.1"][PROGRAM] = b"other"
        with self.assertRaisesRegex(Stop, "not the one"):
            signer_pin.released("o/r", "catalog/5.1", self.fetch)

    def proposed(self, tag, held=(), opened=()):
        calls = []

        def call(_repository, path, method="GET", **body):
            calls.append((method, path, body))
            if path.startswith("git/matching-refs"):
                return list(held)
            if path.startswith("pulls?"):
                return list(opened)
            return dict(sha="s", object=dict(sha="h"), tree=dict(sha="t"))

        said = signer_pin.propose("o/r", tag, self.git("rev-parse", "HEAD"), self.root, self.fetch, call)
        return said, calls

    def test_a_pull_request_is_opened_only_for_a_changed_signer(self):
        self.write("readme", "x")
        self.release("catalog/6.1", b"first")
        said, calls = self.proposed("catalog/6.1")
        self.assertIn("is the one of", said)
        self.assertEqual(calls, [])
        self.write("registry/src/main.rs", "two")
        self.release("catalog/8.1", b"second")
        said, calls = self.proposed("catalog/8.1")
        self.assertIn("Opened", said)
        writes = [(method, path) for method, path, _ in calls if method != "GET"]
        self.assertEqual(writes, [("POST", "git/blobs"), ("POST", "git/trees"), ("POST", "git/commits"),
                                  ("POST", "git/refs"), ("POST", "pulls")])
        tree = next(body for _, path, body in calls if path == "git/trees")
        self.assertEqual([entry["path"] for entry in tree["tree"]], [PIN])
        self.assertEqual(calls[-1][2]["head"], "ci/signer-pin")
        said, calls = self.proposed("catalog/8.1", held=[dict(ref="refs/heads/ci/signer-pin")], opened=[{}])
        self.assertIn("Moved", said)
        self.assertEqual([path for method, path, _ in calls if method == "PATCH"], ["git/refs/heads/ci/signer-pin"])
        self.assertNotIn(("POST", "pulls"), [(method, path) for method, path, _ in calls])

    def test_the_checked_in_pin_is_valid(self):
        self.assertTrue(signer_pin.load()["tag"])


if __name__ == "__main__":
    unittest.main()
