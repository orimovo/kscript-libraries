"""Publishing package versions and lists, with a disposable key and a stand-in for GitHub.

The lists are written by tools/publish.py, and the publishing job's own shell
steps do the rest, run here with the signer and stand-ins for gh and curl.

Run with python3 -B tests/publish.py /path/to/kscript-registry
"""
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock
from zipfile import ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import publish  # noqa: E402
from publish import BUNDLE, CATALOG, INDEX, PACKAGES, RIGHTS, WITHDRAWN, Stop  # noqa: E402

KEY = "KSCRIPT_REGISTRY_SIGNING_KEY"
EDITOR = "kscript-ide.vsix"
SIGNATURE = "kscript-registry-v1.sig"

# gh and curl of the job's steps. A release is a folder, a draft has a mark, and
# the branch is one file.
GH = """#!{python}
import base64, json, os, shutil, sys
from pathlib import Path
hub = Path(os.environ["HUB"])
args = sys.argv[1:]
def tagged(tag):
    return hub / "releases" / tag.replace("/", "~")
with (hub / "calls").open("a") as log:
    log.write(" ".join(args) + "\\n")
if args[0] == "api" and "--paginate" in args:
    for folder in sorted((hub / "releases").iterdir()):
        draft = (folder / ".draft").exists()
        print(folder.name.replace("~", "/"), str(draft).lower(), folder.name, sep="\\t")
elif args[:3] == ["api", "-X", "DELETE"]:
    shutil.rmtree(hub / "releases" / args[3].rsplit("/", 1)[1])
elif args[:2] == ["release", "create"]:
    folder = tagged(args[2])
    fail = hub / "fail"
    if fail.exists() and fail.read_text() == args[2]:
        folder.mkdir()
        (folder / ".draft").touch()
        sys.exit("the run stopped")
    folder.mkdir()
    shutil.copy(args[3], folder / "package.kspkg")
elif args[0] == "api" and "matching-refs" in args[1]:
    head = hub / "head"
    if head.exists():
        print(head.read_text())
elif args[0] == "api" and "/contents/" in args[1]:
    print(base64.b64encode((hub / "newest").read_bytes()).decode())
elif args[0] == "api" and "/git/blobs" in args[1]:
    (hub / "blob").write_bytes(base64.b64decode(json.load(sys.stdin)["content"]))
    print("blob")
elif args[0] == "api" and ("/git/trees" in args[1] or "/git/commits" in args[1]):
    json.load(sys.stdin)
    print("sha-" + args[1].rsplit("/", 1)[1])
elif args[0] == "api" and ("/git/refs" in args[1] or "PATCH" in args):
    json.load(sys.stdin)
    shutil.copy(hub / "blob", hub / "newest")
    (hub / "head").write_text("h1")
else:
    sys.exit("unknown call: " + " ".join(args))
"""

CURL = """#!{python}
import os, shutil, sys
from pathlib import Path
url = sys.argv[-1]
tag, asset = url.split("/releases/download/")[1].rsplit("/", 1)
held = Path(os.environ["HUB"]) / "releases" / tag.replace("/", "~") / asset
if "-o" in sys.argv:
    shutil.copy(held, sys.argv[sys.argv.index("-o") + 1])
else:
    sys.stdout.buffer.write(held.read_bytes())
"""


class Releases:
    """What tools/publish.py reads, from the same folders."""

    def __init__(self, hub):
        self.hub = hub

    def releases(self):
        return {f.name.replace("~", "/"): sorted(a.name for a in f.iterdir())
                for f in (self.hub / "releases").iterdir() if not (f / ".draft").exists()}

    def download(self, tag, asset):
        return (self.hub / "releases" / tag.replace("/", "~") / asset).read_bytes()


BRANCH = "release/newest"


def step(name):
    """The shell of a step of the publishing job."""
    workflow = (ROOT / ".github/workflows/libraries.yml").read_text().split("\n  publish:\n")[1]
    body = workflow.split(f"      - id: {name}\n")[1].split("\n      - ")[0].split("        run: |\n")[1]
    return textwrap.dedent(body.split("        working-directory:")[0])


class Publishing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tree = self.root / "tree"
        (self.tree / "libraries").mkdir(parents=True)
        (self.tree / "registry").mkdir()
        self.hub = self.root / "hub"
        (self.hub / "releases").mkdir(parents=True)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        for name, text in (("gh", GH), ("curl", CURL)):
            (self.tools / name).write_text(text.replace("{python}", sys.executable))
            (self.tools / name).chmod(0o755)
        self.run_number = 0
        self.rekey()
        self.versions = dict(demo="1.0.0", other="0.1.0")
        self.body = dict(demo="echo 1\n", other='echo "\\u00e9\\t"\n')
        self.declare(demo=["service"])
        patch = mock.patch.object(publish, "print", lambda *args, **kwargs: None, create=True)
        patch.start()
        self.addCleanup(patch.stop)

    def rekey(self):
        self.seed = secrets.token_hex(32)
        self.pin = subprocess.check_output([CLI, "public-key"], text=True, env={KEY: self.seed}).strip()

    def declare(self, **rights):
        (self.tree / "libraries/rights.json").write_text(json.dumps(
            {f"kscript/{name}": value for name, value in rights.items()}))

    def withdraw(self, name, version, reason="broken"):
        (self.tree / "libraries/withdrawn.json").write_text(json.dumps(
            [dict(name=f"kscript/{name}", version=version, reason=reason)]))

    def made(self):
        return sorted(f.name.replace("~", "/") for f in (self.hub / "releases").iterdir()
                      if f.name.startswith("pkg~"))

    def folder(self):
        work = Path(tempfile.mkdtemp(dir=self.root))
        folder = work / "catalog"
        folder.mkdir()
        files = {}
        for slug, version in self.versions.items():
            files[f"kscript-{slug}/kscript.json"] = json.dumps(dict(name=f"kscript/{slug}", version=version))
            files[f"kscript-{slug}/src/index.kscript"] = self.body[slug]
        (folder / EDITOR).write_bytes(b"editor")
        (folder / CATALOG).write_text(json.dumps(dict(
            schemaVersion=1, ideSha256=sha256(b"editor").hexdigest(), files=files)))
        return folder

    def shell(self, name, folder, **values):
        env = dict(PATH=f"{self.tools}:{os.environ['PATH']}", HUB=str(self.hub), RUNNER_TEMP=str(folder.parent),
                   TMPDIR=str(folder.parent), GITHUB_REPOSITORY="test/repo", GITHUB_SHA="fixture", CHANNEL="prerelease",
                   GITHUB_RUN_NUMBER=str(self.run_number), GITHUB_RUN_ATTEMPT="1", PACE="0",
                   KSCRIPT_REGISTRY_PUBLIC_KEY=self.pin, PUBLISHED="true") | values
        return subprocess.run(["bash", "-c", step(name)], cwd=folder, env=env, capture_output=True, text=True,
                              timeout=60)

    def must(self, name, folder, **values):
        done = self.shell(name, folder, **values)
        if done.returncode:
            raise Stop(done.stderr)
        return done.stdout

    def release(self, range_=">=0.22.1", **options):
        """One publishing run: the lists, then the steps of the job."""
        folder = self.folder()
        signer = folder.parent / "signer"
        shutil.copy(CLI, signer)
        lists = folder.parent / "lists"
        publish.lists(Releases(self.hub), self.pin, folder, lists, range_, root=self.tree, **options)
        self.run_number += 1
        self.must("sign", folder, **{KEY: self.seed})
        self.must("verify", folder)
        self.must("packages", folder)
        catalogue = self.hub / "releases" / f"catalog~{self.run_number}.1"
        shutil.copytree(folder, catalogue)
        self.must("newest", folder)
        out = {name: json.loads((folder / name).read_bytes()) for name in (PACKAGES, WITHDRAWN, RIGHTS)}
        out[BUNDLE] = sorted(n.removeprefix("./") for n in ZipFile(folder / BUNDLE).namelist())
        out[INDEX] = folder / INDEX
        return out

    def test_each_version_is_published_once_and_listed(self):
        first = self.release()
        tags = ["pkg/kscript-demo/1.0.0", "pkg/kscript-other/0.1.0"]
        self.assertEqual(self.made(), tags)
        entry = first[PACKAGES]["packages"]["kscript/demo"]["1.0.0"]
        held = Releases(self.hub).download(tags[0], "package.kspkg")
        self.assertEqual(sha256(held[148:]).hexdigest(), entry["file"])
        self.assertEqual(first[PACKAGES]["kscript"], ">=0.22.1")
        other = first[PACKAGES]["packages"]["kscript/other"]["0.1.0"]
        self.assertEqual(first[RIGHTS]["packages"], {
            "kscript/demo": {"1.0.0": dict(digest=entry["digest"], rights=["service"])},
            "kscript/other": {"0.1.0": dict(digest=other["digest"], rights=[])}})
        sums = (first[INDEX].parent / "SHA256SUMS").read_text()
        for name in (PACKAGES, WITHDRAWN, RIGHTS, BUNDLE):
            self.assertIn(f"  {name}\n", sums)
        self.assertEqual(first[BUNDLE], ["kscript-demo-1.0.0.kspkg", "kscript-other-0.1.0.kspkg"])
        # KScript has no decompressor, so every entry is stored as it is.
        with ZipFile(first[INDEX].parent / BUNDLE) as bundle:
            self.assertEqual({entry.compress_type for entry in bundle.infolist()}, {ZIP_STORED})
        self.assertIn(PACKAGES, json.loads(first[INDEX].read_bytes())["sha256"])
        self.assertEqual((self.hub / "newest").read_bytes(), (first[INDEX].parent / SIGNATURE).read_bytes().hex().encode()
                         + b"\n" + first[INDEX].read_bytes())

        self.versions["demo"], self.body["demo"] = "1.1.0", "echo 3\n"
        self.declare(demo=["service", "write"])
        second = self.release()
        self.assertEqual(self.made(), ["pkg/kscript-demo/1.0.0", "pkg/kscript-demo/1.1.0", "pkg/kscript-other/0.1.0"])
        self.assertEqual(list(second[PACKAGES]["packages"]["kscript/demo"]), ["1.0.0", "1.1.0"])
        # Listed rights hold per version.
        rights = second[RIGHTS]["packages"]["kscript/demo"]
        self.assertEqual((rights["1.0.0"]["rights"], rights["1.1.0"]["rights"]),
                         (["service"], ["service", "write"]))
        self.assertEqual(second[BUNDLE], ["kscript-demo-1.1.0.kspkg", "kscript-other-0.1.0.kspkg"])

    def test_a_published_version_never_changes(self):
        self.release()
        self.body["demo"] = "echo changed\n"
        with self.assertRaisesRegex(Stop, "published with other files"):
            self.release()
        # Also when no list names it yet: the release itself is compared.
        shutil.rmtree(self.hub / "releases/catalog~1.1")
        with self.assertRaisesRegex(Stop, "published with other files"):
            self.release()
        self.assertEqual(len(self.made()), 2)

    def test_a_dry_run_says_what_would_be_published_and_writes_nothing(self):
        folder = self.folder()
        lists = folder.parent / "lists"
        releases = Releases(self.hub)
        publish.lists(releases, self.pin, folder, lists, ">=0.22.1", root=self.tree)
        files = json.loads((folder / CATALOG).read_bytes())["files"]
        said = publish.plan(files, set(releases.releases()), folder, lists)
        self.assertIn("2 package releases to create, 0 there already", said)
        self.assertIn("| pkg/kscript-demo/1.0.0 |", said)
        self.assertIn("The next run keeps what", said)
        # The estimate is of a stored bundle: no smaller than the files in it.
        estimate = int(said.split(f"| {BUNDLE}, about | ")[1].split(" |")[0].replace(",", ""))
        self.assertGreater(estimate, 2 * 148 + sum(len(files[f"kscript-{s}/src/index.kscript"]) for s in self.versions))
        stored = []
        with mock.patch.object(publish, "ZipFile", lambda *a: stored.append(a[2:]) or ZipFile(*a)):
            publish.plan(files, set(releases.releases()), folder, lists)
        self.assertEqual(stored, [(ZIP_STORED,)])
        self.assertEqual(list((self.hub / "releases").iterdir()), [])
        self.release()
        said = publish.plan(files, set(releases.releases()), folder, lists)
        self.assertIn("0 package releases to create, 2 there already", said)

    def test_a_run_that_stopped_halfway_is_run_again(self):
        (self.hub / "fail").write_text("pkg/kscript-other/0.1.0")
        with self.assertRaisesRegex(Stop, "stopped"):
            self.release()
        (self.hub / "fail").unlink()
        self.release()
        calls = (self.hub / "calls").read_text().splitlines()
        self.assertIn("api -X DELETE repos/test/repo/releases/pkg~kscript-other~0.1.0", calls)
        created = [call.split()[2] for call in calls if call.startswith("release create")]
        self.assertEqual(created.count("pkg/kscript-demo/1.0.0"), 1)
        self.assertEqual(len(self.made()), 2)

    def test_a_release_that_the_publisher_did_not_sign_is_refused(self):
        self.release()
        # A run that stopped before any list named it.
        shutil.rmtree(self.hub / "releases/catalog~1.1")
        held = self.hub / "releases/pkg~kscript-demo~1.0.0/package.kspkg"
        held.write_bytes(b"kscript-package-v1 " + b"0" * 128 + held.read_bytes()[147:])
        with self.assertRaisesRegex(Stop, "did not sign"):
            self.release()

    def test_the_signer_and_the_list_have_to_agree(self):
        folder = self.folder()
        shutil.copy(CLI, folder.parent / "signer")
        publish.lists(Releases(self.hub), self.pin, folder, folder.parent / "lists", ">=0.22.1", root=self.tree)
        table = folder.parent / "lists/sign.tsv"
        table.write_text(table.read_text().replace("k1:", "k1:0", 1))
        done = self.shell("sign", folder, **{KEY: self.seed})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("disagree on kscript/demo", done.stderr)
        self.assertFalse((folder / INDEX).exists())

    def test_a_withdrawn_version_stays_withdrawn_without_rights(self):
        self.release()
        self.withdraw("demo", "1.0.0")
        out = self.release()
        entry = out[RIGHTS]["packages"]["kscript/demo"]["1.0.0"]
        self.assertEqual((entry["rights"], entry["reason"]), ([], "broken"))
        self.assertEqual([item["version"] for item in out[WITHDRAWN]["withdrawn"]], ["1.0.0"])
        self.assertEqual(out[BUNDLE], ["kscript-other-0.1.0.kspkg"])
        # The line taken out of the tree changes nothing.
        (self.tree / "libraries/withdrawn.json").unlink()
        self.assertEqual(self.release()[WITHDRAWN], out[WITHDRAWN])
        self.withdraw("demo", "9.0.0")
        with self.assertRaisesRegex(Stop, "Cannot withdraw"):
            self.release()

    def test_a_withdrawn_digest_never_gets_a_right_again(self):
        gone = dict(digest="k1:a", rights=[], reason="broken")
        old = {"kscript/demo": {"1.0.0": gone}}
        item = dict(name="kscript/demo", version="1.0.0", digest="k1:a", reason="broken")
        publish.check_rights(old, old, [item])
        for new in ({}, {"kscript/demo": {}}, {"kscript/demo": {"1.0.0": dict(digest="k1:a", rights=["write"])}},
                    {"kscript/demo": {"1.0.0": gone | dict(rights=["write"])}},
                    {"kscript/demo": {"1.0.0": gone | dict(digest="k1:b")}}):
            with self.subTest(new=new), self.assertRaisesRegex(Stop, "for good"):
                publish.check_rights(old, new, [item])
        other = {"kscript/copy": {"1.0.0": dict(digest="k1:a", rights=["write"])}}
        with self.assertRaisesRegex(Stop, "withdrawn and cannot have rights"):
            publish.check_rights({}, other, [item])

    def test_the_last_list_must_be_signed_and_complete(self):
        self.release()
        assets = self.hub / "releases/catalog~1.1"
        for name, content, error in ((PACKAGES, b"{}", "does not match"), (SIGNATURE, bytes(64), "not signed")):
            with self.subTest(name):
                good = (assets / name).read_bytes()
                (assets / name).write_bytes(content)
                with self.assertRaisesRegex(Stop, error):
                    self.release()
                (assets / name).write_bytes(good)

    def test_readers_limits_stop_the_run(self):
        for name in (PACKAGES, WITHDRAWN, RIGHTS):
            with self.subTest(name), mock.patch.dict(publish.LIMITS, {name: 10}):
                with self.assertRaisesRegex(Stop, "readers take"):
                    self.release()

    def test_a_range_of_another_form_publishes_nothing(self):
        for value in ("", ">=0.22", ">=0.22.1-rc.1", "^0.22.1", ">=0.22.1\n"):
            with self.subTest(value), self.assertRaisesRegex(Stop, "KScript range"):
                self.release(value)
        self.assertEqual(self.made(), [])

    def test_a_maintenance_release_keeps_the_lists(self):
        first = self.release()
        folder = self.folder()
        lists = folder.parent / "lists"
        publish.lists(Releases(self.hub), self.pin, folder, lists, "", root=self.tree, carry=True)
        self.assertEqual(json.loads((lists / PACKAGES).read_bytes()), first[PACKAGES])
        self.assertEqual((lists / "sign.tsv").read_text(), "")
        self.assertTrue((lists / BUNDLE).is_file())

    def test_a_right_given_later_does_not_reach_a_published_version(self):
        first = self.release()
        self.declare(demo=["service", "write"], other=["write"])
        second = self.release()
        self.assertEqual(second[RIGHTS], first[RIGHTS])

    def test_a_release_that_appeared_after_the_lists_stops_the_job(self):
        self.release()
        early = self.folder()
        shutil.copy(CLI, early.parent / "signer")
        publish.lists(Releases(self.hub), self.pin, early, early.parent / "lists", ">=0.22.1", root=self.tree)
        self.withdraw("demo", "1.0.0")
        self.release()
        self.run_number += 1
        self.versions["demo"] = "1.1.0"
        self.must("sign", early, **{KEY: self.seed})
        done = self.shell("packages", early)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("since the lists were made", done.stderr)
        # A run that a later one has overtaken publishes nothing.
        self.run_number = 0
        self.assertIn("already covers", self.must("packages", early))
        self.assertEqual(len(self.made()), 2)

    def test_every_list_must_be_in_the_signed_index(self):
        folder = self.folder()
        lists = folder.parent / "lists"
        publish.lists(Releases(self.hub), self.pin, folder, lists, ">=0.22.1", root=self.tree)
        self.run_number = 1
        # A signer from before the lists leaves one out.
        (folder.parent / "signer").write_text(
            f'#!/bin/sh\n"{CLI}" "$@" || exit\n[ "$1" != sign ] || sed -i \'s/"{RIGHTS}":"[0-9a-f]*",//\' '
            f'kscript-registry-v1.json\n')
        (folder.parent / "signer").chmod(0o755)
        done = self.shell("sign", folder, **{KEY: self.seed})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f"left {RIGHTS} out", done.stderr)

    def test_lists_that_an_earlier_release_had_cannot_be_missing(self):
        self.release()
        folder = self.folder()
        # A newer release, signed, from a pipeline that knows no lists.
        signer = folder.parent / "signer"
        shutil.copy(CLI, signer)
        subprocess.run([signer, "sign", folder, "prerelease", "catalog/5.1", self.pin], env={KEY: self.seed},
                       check=True, capture_output=True)
        shutil.copytree(folder, self.hub / "releases/catalog~5.1")
        with self.assertRaisesRegex(Stop, "catalog/1.1 has lists"):
            self.release()

    def test_a_forgotten_key_file_is_refused(self):
        self.release()
        index = (self.hub / "releases/catalog~1.1" / INDEX).read_bytes()
        named = dict(tag="catalog/1.1", sha256=sha256(index).hexdigest(), publicKey=self.pin)
        self.rekey()
        (self.tree / "registry/replaced-key.json").write_text(json.dumps(named))
        self.release()
        with self.assertRaisesRegex(Stop, "[Rr]emove registry/replaced-key.json"):
            self.release()

    def test_only_the_signer_gets_the_key(self):
        for tool in ("jq", "zip", "cp", "mkdir", "cat", "wc"):
            real = shutil.which(tool)
            (self.tools / tool).write_text(
                f'#!/bin/sh\n[ -z "${{{KEY}+x}}" ] || {{ echo "{tool} has the key" >&2; exit 9; }}\nexec {real} "$@"\n')
            (self.tools / tool).chmod(0o755)
        folder = self.folder()
        self.run_number = 1
        shutil.copy(CLI, folder.parent / "signer")
        publish.lists(Releases(self.hub), self.pin, folder, folder.parent / "lists", ">=0.22.1", root=self.tree)
        self.must("sign", folder, **{KEY: self.seed})

    def test_an_empty_bundle_is_said(self):
        self.release()
        self.withdraw("demo", "1.0.0")
        (self.tree / "libraries/withdrawn.json").write_text(json.dumps(
            [dict(name=f"kscript/{n}", version=v, reason="broken") for n, v in self.versions.items()]))
        with self.assertRaisesRegex(Stop, "bundle would be empty"):
            self.release()

    def test_the_newest_version_is_not_the_last_in_text_order(self):
        order = ["1.9.0", "1.10.0-rc.2", "1.10.0-rc.10", "1.10.0"]
        self.assertEqual(sorted(reversed(order), key=publish.version_order), order)
        packages = {"kscript/demo": {v: {} for v in sorted(order)}}
        with io.BytesIO() as buffer:
            with ZipFile(buffer, "w") as archive:
                for v in ("1.9.0", "1.10.0"):
                    archive.writestr(f"kscript-demo-{v}.kspkg", v)
            previous = buffer.getvalue()
        self.assertEqual(list(publish.bundle_plan(packages, [], {}, previous)), ["kscript-demo-1.10.0.kspkg"])

    def test_the_branch_has_a_name_that_the_rules_allow(self):
        # The pattern of the ruleset "Branch prefixes", which covers every branch but main.
        self.assertRegex(BRANCH, r"^(feat|feature|fix|bugfix|hotfix|breaking|perf|chore|docs|ci|build|refactor|"
                                 r"test|style|revert|deps|infra|release)/.+")
        self.release()
        shell = step("newest")
        self.assertIn(f"branch={BRANCH}\n", shell)
        self.assertIn(f"refs/heads/{BRANCH}", shell)
        self.assertNotRegex(shell, r"heads/newest")

    def test_a_damaged_newest_file_is_written_again(self):
        self.release()
        (self.hub / "newest").write_bytes(b"00\n{")
        out = self.release()
        self.assertTrue((self.hub / "newest").read_bytes().endswith(out[INDEX].read_bytes()))

    def test_a_file_from_someone_else_does_not_hold_newest_back(self):
        self.release()
        (self.hub / "newest").write_bytes(b"00" * 64 + b'\n{"tag":"catalog/999.1"}')
        out = self.release()
        self.assertTrue((self.hub / "newest").read_bytes().endswith(out[INDEX].read_bytes()))

    def test_newest_never_goes_back(self):
        self.release()
        later = self.release()
        held = (self.hub / "newest").read_bytes()
        folder = self.folder()
        index = json.loads(later[INDEX].read_bytes())
        (folder / INDEX).write_text(json.dumps(index | dict(tag="catalog/1.1")))
        (folder / SIGNATURE).write_bytes(bytes(64))
        self.assertIn("later release is named already", self.must("newest", folder))
        self.assertIn("Nothing was released", self.must("newest", folder, PUBLISHED=""))
        self.assertEqual((self.hub / "newest").read_bytes(), held)

    def test_after_a_key_replacement_the_named_index_is_taken_over(self):
        self.release()
        old_pin = self.pin
        index = (self.hub / "releases/catalog~1.1" / INDEX).read_bytes()
        # Published after the trusted index, with the old key.
        self.versions["demo"], self.body["demo"] = "1.1.0", "echo 3\n"
        self.release()
        self.rekey()
        with self.assertRaisesRegex(Stop, "not signed with the publisher key"):
            self.release()
        named = dict(tag="catalog/1.1", sha256=sha256(index).hexdigest(), publicKey=old_pin)
        (self.tree / "registry/replaced-key.json").write_text(json.dumps(named | dict(sha256="0" * 64)))
        with self.assertRaisesRegex(Stop, "is not the one"):
            self.release()
        (self.tree / "registry/replaced-key.json").write_text(json.dumps(named))
        # The releases of the trusted versions carry the old signature. The list
        # is the proof of them, so the step takes them.
        self.versions["demo"], self.body["demo"] = "1.2.0", "echo 4\n"
        out = self.release()
        self.assertEqual(list(out[PACKAGES]["packages"]["kscript/demo"]), ["1.0.0", "1.2.0"])
        self.assertEqual(list(out[PACKAGES]["packages"]["kscript/other"]), ["0.1.0"])


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python3 -B tests/publish.py PATH_TO_KSCRIPT_REGISTRY")
    CLI = Path(sys.argv.pop(1)).resolve()
    unittest.main()
