"""A change after which an old call builds and means something else is refused."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import api_check  # noqa: E402


def found(before, after):
    """The names of the functions that are refused."""
    lines = api_check.broken({"p": [before]}, {"p": [after]})
    return [line.split()[1].rstrip(":") for line in lines]


class ApiCheck(unittest.TestCase):
    def refused(self, before, after):
        self.assertEqual(found(before, after), ["f"])

    def kept(self, before, after):
        self.assertEqual(found(before, after), [])

    def test_arguments_that_change_place(self):
        old = "export fn f(from: email, to: email) => 1"
        self.refused(old, "export fn f(to: email, from: email) => 1")
        self.refused(old, "export fn f(to: email, from: email? = null) => 1")
        self.refused("export fn f(title: string) => 1", "export fn f(message: string) => 1")
        self.refused("export fn f(encoded: string) => 1", "export fn f(value: any) => 1")
        self.refused("export fn f(seconds: int) => 1", "export fn f(limit: float) => 1")

    def test_a_new_type_or_a_new_name_is_the_way_out(self):
        old = "export fn f(k: string, seconds: ExpirySeconds) => 1"
        self.kept(old, "export fn f(k: string, ttl: duration) => 1")
        self.kept("export fn f(count: int) => 1", "export fn f(name: string) => 1")
        self.kept("export fn f(a: string, b: string) => 1", "export fn g(b: string, a: string) => 1")

    def test_a_changed_default(self):
        old = "export fn f(a: int, limit: int = 10) => 1"
        self.refused(old, "export fn f(a: int, limit: int = 20) => 1")
        # A call that leaves it out no longer builds.
        self.kept(old, "export fn f(a: int, limit: int) => 1")
        self.kept(old, "export fn f(a: int, limit: int = 10, more: bool = false) => 1")
        self.kept("export fn f(a: int) => 1", "export fn f(a: int = 1) => 1")

    def test_a_method_and_one_of_several_forms(self):
        self.refused("export fn f(self: Note, a: string, b: string) => 1",
                     "export fn f(self: Note, b: string, a: string) => 1")
        # Another receiver is another function.
        self.kept("export fn f(self: Note, a: string) => 1", "export fn f(self: Page, b: string) => 1")
        # One form keeps the old meaning.
        self.kept("export fn f(a: string) => 1",
                  "export fn f(a: string) => 1\nexport fn f(b: int, a: string) => 2")

    def test_the_base_is_the_highest_catalogue_tag(self):
        self.assertEqual(api_check.last_catalogue(["catalog/99.1", "catalog/755.1", "catalog/755.2",
                                                   "http/v1.0.0"]), "catalog/755.2")
        with self.assertRaises(ValueError):
            api_check.last_catalogue(["http/v1.0.0"])

    def test_the_command_compares_the_head_with_the_last_catalogue(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            source = repo / "libraries/kscript-p/src/index.kscript"
            source.parent.mkdir(parents=True)
            (repo / "libraries/kscript-p/kscript.json").write_text("{}")

            def commit(text):
                source.write_text(text)
                for args in (["add", "."], ["commit", "-qm", "change"]):
                    subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c",
                                    "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                                    *args], check=True, capture_output=True)

            subprocess.run(["git", "-C", repo, "init", "-q"], check=True)
            commit("export fn f(a: string, b: string) => 1\n")
            subprocess.run(["git", "-C", repo, "-c", "tag.gpgsign=false", "tag", "catalog/1.1"],
                           check=True)
            self.assertEqual(api_check.main([], repo), 0)
            commit("export fn f(b: string, a: string) => 1\n")
            self.assertEqual(api_check.main([], repo), 1)


if __name__ == "__main__":
    unittest.main()
