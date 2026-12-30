"""The range that a catalogue gives for KScript, with a stand-in for the release.

Run with python3 -B tests/works_with.py. It needs no KScript.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from works_with import CATALOG, RIGHTS, judge  # noqa: E402

# Fails `check` of an application that imports the name in BROKEN, and says what
# the application gave that package.
STAND_IN = """#!{python}
import json, sys
from pathlib import Path
behaviour = {behaviour!r}
if behaviour == "crash":
    sys.exit(2)
if behaviour == "unsigned":
    print(json.dumps({{"diagnostics": [{{"code": "KS_CATALOG_SIGNATURE"}}]}}))
    sys.exit(3)
if sys.argv[1] == "check":
    text = Path(sys.argv[2]).read_text()
    grants = json.loads(Path("kscript.json").read_text())["dependencies"]
    assert grants["kscript/http"] == {{"path": "kscript-http", "service": True}}
    assert Path("kscript-http/src/index.kscript").read_text() == "echo 1"
    assert sys.argv[2].endswith(".test.kscript") == ("kscript/test-app" in text)
    assert "kscript/mcp" not in text
    if behaviour in text:
        print(json.dumps({{"diagnostics": [{{"code": "KS_TYPE"}}]}}))
        sys.exit(1)
"""


@unittest.skipIf(os.name == "nt", "The stand-in is a script")
class WorksWith(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        files = {"released.txt": ""}
        for slug in ("http", "html", "mcp", "test-app"):
            files[f"kscript-{slug}/kscript.json"] = json.dumps(dict(name=f"kscript/{slug}"))
            files[f"kscript-{slug}/src/index.kscript"] = "echo 1"
        (self.folder / CATALOG).write_text(json.dumps(dict(files=files)))
        (self.folder / RIGHTS).write_text(json.dumps(dict(packages={"kscript/http": dict(rights=["service"])})))

    def release(self, behaviour):
        path = self.folder / "kscript"
        path.write_text(STAND_IN.format(python=sys.executable, behaviour=behaviour))
        path.chmod(0o755)
        return judge(self.folder, "0.22.1", str(path))

    def test_a_release_that_compiles_every_library_is_the_oldest_that_works(self):
        self.assertEqual(self.release("nothing breaks"), (">=0.22.1", None))

    def test_a_library_that_does_not_compile_needs_a_later_release(self):
        value, warning = self.release("kscript/html")
        self.assertEqual(value, ">0.22.1")
        self.assertIn("need a KScript after 0.22.1::kscript/html (KS_TYPE)", warning)

    def test_a_check_that_could_not_run_says_so_and_never_loosens(self):
        for value, warning in (self.release("crash"), self.release("unsigned"),
                               judge(self.folder, "0.22.1", ""),
                               judge(self.folder, "0.22.1", str(self.folder / "absent"))):
            self.assertEqual(value, ">0.22.1")
            self.assertIn("was not checked", warning)


if __name__ == "__main__":
    unittest.main()
