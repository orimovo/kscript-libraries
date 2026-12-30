"""The range that a catalogue gives for KScript, with a stand-in for the release.

Run with python3 -B tests/works_with.py. It needs no KScript.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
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

    def test_names_that_would_leave_the_folder_or_the_line_are_refused(self):
        good = json.loads((self.folder / CATALOG).read_text())["files"]
        for files in (good | {"kscript-x/../../outside": "x"}, good | {"kscript-x//a": "x"},
                      good | {"kscript-x/kscript.json": json.dumps(dict(name="kscript/x\n::error::no"))}):
            (self.folder / CATALOG).write_text(json.dumps(dict(files=files)))
            value, warning = self.release("nothing breaks")
            self.assertEqual(value, ">0.22.1")
            self.assertIn("was not checked", warning)
            self.assertNotIn("\n", warning)
        self.assertFalse((self.folder.parent / "outside").exists())


# Records what the alarm asks of GitHub. `run download` gives the range of VALUE,
# and `issue list` puts ISSUES through the filter that the alarm gives.
GH = """#!/bin/sh
printf '%s\\n' "$*" >> "$CALLS"
filter() { while [ "$1" != --jq ]; do shift; done; jq -r "$2"; }
case "$1 $2" in
    "run list") printf '%s' "$RUNS" | filter "$@" ;;
    "run download") [ -n "$VALUE" ] || exit 1; mkdir -p "$7"; printf '%s\\n' "$VALUE" > "$7/works-with.txt" ;;
    "issue list") printf '%s' "$ISSUES" | filter "$@" ;;
    "issue view") printf '%s' "$VIEW" | filter "$@" ;;
esac
"""
TITLE = "The newest KScript release gets no newer libraries"


def issue(number, author="app/github-actions", title=TITLE):
    return dict(number=number, title=title, author=dict(login=author))


def run(number, event="push", conclusion="success"):
    return dict(databaseId=number, url=f"run {number}", event=event, conclusion=conclusion)


@unittest.skipUnless(sys.platform == "linux" and shutil.which("jq"), "The alarm runs on Linux")
class Alarm(unittest.TestCase):
    def alarm(self, value, issues=(), runs=(run(7),), view=None):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/works-with-alarm.yml").read_text()
        script = textwrap.dedent(workflow.split("        run: |\n")[1])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "gh").write_text(GH)
            (root / "gh").chmod(0o755)
            env = dict(PATH=f"{root}:{os.environ['PATH']}", RUNNER_TEMP=str(root), CALLS=str(root / "calls"),
                       VALUE=value, ISSUES=json.dumps(issues), RUNS=json.dumps(runs),
                       VIEW=json.dumps(view or dict(body="", comments=[])))
            done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=15)
            calls = (root / "calls").read_text().splitlines()
            acted = [" ".join(call.split()[1:3 if call.split()[1] != "create" else 2])
                     for call in calls if call.startswith(("issue create", "issue comment", "issue close"))]
            return done.returncode, acted, calls, done.stdout

    def test_one_issue_stands_while_the_newest_release_is_outside_the_range(self):
        later, works = "kscript=>0.22.1", "kscript=>=0.22.1"
        self.assertEqual(self.alarm(later)[:2], (0, ["create"]))
        self.assertEqual(self.alarm(later, [issue(4)])[:2], (0, ["comment 4"]))
        self.assertEqual(self.alarm(works, [issue(4)])[:2], (0, ["close 4"]))
        self.assertEqual(self.alarm(works)[:2], (0, []))
        self.assertEqual(self.alarm("", [issue(4)])[:2], (0, []))
        self.assertEqual(self.alarm("kscript=>0.22.1; rm -rf /")[:2], (1, []))

    def test_each_run_is_named_once(self):
        later, named = "kscript=>0.22.1", "The catalogue says >0.22.1 in run 7, so"
        comment = lambda author, body: dict(author=dict(login=author), body=body)
        for view in (dict(body=named, comments=[]),
                     dict(body="", comments=[comment("github-actions", named)])):
            self.assertEqual(self.alarm(later, [issue(4)], view=view)[:2], (0, []))
        # Another run, one with a longer number, or another author's words.
        for view in (dict(body="says >0.22.1 in run 71, so", comments=[]),
                     dict(body="", comments=[comment("someone", named)])):
            self.assertEqual(self.alarm(later, [issue(4)], view=view)[:2], (0, ["comment 4"]))

    def test_only_an_issue_of_the_workflow_counts(self):
        others = [issue(9, "someone"), issue(8, title="Another")]
        self.assertEqual(self.alarm("kscript=>0.22.1", others)[:2], (0, ["create"]))
        self.assertEqual(self.alarm("kscript=>=0.22.1", others)[:2], (0, []))
        code, acted, calls, _ = self.alarm("kscript=>0.22.1", [*others, issue(4)])
        self.assertEqual((code, acted), (0, ["comment 4"]))
        self.assertTrue(all("--app github-actions" in call for call in calls if call.startswith("issue list")))

    def test_the_newest_run_of_main_is_read_however_it_was_started(self):
        runs = [run(12, "pull_request"), run(11, conclusion="cancelled"), run(10, "workflow_dispatch"), run(9)]
        calls = self.alarm("kscript=>0.22.1", runs=runs)[2]
        self.assertIn("run download 10", "\n".join(calls))
        self.assertEqual(self.alarm("kscript=>0.22.1", runs=[])[:2], (0, []))
        self.assertIn("::warning::No run of main", self.alarm("kscript=>0.22.1", runs=[])[3])

if __name__ == "__main__":
    unittest.main()
