"""Run with python3 -B tests/app_folders.py /path/to/kscript."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-io"
IMPORT = 'import "kscript/io" as io\n'
FLAG = "--app-data"
SETTINGS = 'let settings = io.app("config")\n'

# What a script does, and what it prints or its code.
CALLS = [
    ('echo settings->readOrNull("a.json")\nsettings->replace("a.json", "[]")\necho settings->read("a.json")\necho settings->readOrNull("a.json")', "null\n[]\n[]"),
    ('settings->append("log", "one\\ntwo\\n")\nsettings->append("log", "three")\nfor line in settings->lines("log") { echo line }', "one\ntwo\nthree"),
    ('echo settings->write("a", "x")\necho settings->writeBytes("b", "yz"->toBytes())\nsettings->replaceBytes("a", settings->bytes("b", from: 1))\n'
     'echo settings->read("a")\necho settings->bytes("b", length: 1).length', "true\ntrue\nz\n1"),
    ('echo settings->createFolder("x/y")\necho settings->createFolder("x/y")\nsettings->write("a.txt", "x")\nsettings->copy("a.txt", "x/b.txt")\n'
     'settings->move("x/b.txt", "x/y/c.txt")\necho settings->list(pattern: "*.txt", deep).items->map(fn(item) => item.name)->join(" ")\n'
     'echo settings->info("x")?.folder\necho settings->exists("x/b.txt")\necho settings->delete("x", all)\necho settings->delete("x")',
     "true\nfalse\na.txt x/y/c.txt\ntrue\nfalse\ntrue\nfalse"),
    ('echo settings->list().items.length\necho settings->list().skipped', "0\n0"),
    ('settings->write("a", "x")\nsettings->write("a", "y")', "KS_EXISTS"),
    ('settings->read("none")', "KS_FILE_MISSING"),
    ('settings->read("../data/a")', "KS_GRANT"),
    ('settings->write(".kscript-app", "x")', "KS_GRANT"),
    ('settings->delete(".kscript-app")', "KS_GRANT"),
    ('settings->write(".KScript-App", "x")', "KS_GRANT"),
    ('settings->delete("")', "KS_GRANT"),
    # Each kind has a folder, and the granted one is not among them.
    ('settings->write("a", "settings")\nio.app("data")->write("a", "data")\nio.writeText("a", "granted")\n'
     'echo settings->read("a")\necho io.app("data")->read("a")\necho io.readText("a")\necho io.app("cache")->exists("a")', "settings\ndata\ngranted\nfalse"),
]


def write(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")


def project(name=None, **more):
    named = {"name": name} if name else {}
    return {"schemaVersion": 1, **named, "dependencies": {"kscript/io": {"path": "kscript-io"}}, **more}


class Test:
    def __init__(self, kscript, top):
        self.kscript, self.top, self.count = kscript, top, 0
        self.env = {name: value for name, value in os.environ.items() if not name.startswith(("XDG_", "KSCRIPT_APP"))}

    def app(self, source, manifest, file="main.kscript"):
        self.count += 1
        app = self.top / f"app-{self.count}"
        write(app, {"kscript.json": manifest, file: IMPORT + source + "\n", "granted/.keep": ""})
        shutil.copytree(PACKAGE, app / "kscript-io")
        self.data = self.top / f"kept-{self.count}"
        return app

    def run(self, app, *command, lock="main.kscript", **env):
        if lock:
            done = subprocess.run([self.kscript, "lock", lock], cwd=app, env=self.env, capture_output=True, text=True, timeout=60)
            if done.returncode:
                return done
        env = {**self.env, "KSCRIPT_APP_DATA": str(self.data), **env}
        env = {name: value for name, value in env.items() if value is not None}
        return subprocess.run([str(part) for part in command], cwd=app, env=env, capture_output=True, text=True, timeout=60)

    def built(self, app, file="main.kscript"):
        program = app / ("app" + (".exe" if os.name == "nt" else ""))
        for command in (["lock", file], ["build", file, "--out", program]):
            done = subprocess.run([self.kscript, *command], cwd=app, env=self.env, capture_output=True, text=True, timeout=300)
            assert done.returncode == 0, done
        return program


def expect(done, expected):
    if expected.startswith("KS_"):
        assert done.returncode == 3 and expected in done.stdout + done.stderr, done
    else:
        assert (done.returncode, done.stdout) == (0, expected + "\n"), done


def calls(test):
    granted = ["--read", "granted", "--edit", "granted"]
    for index, (source, expected) in enumerate(CALLS):
        app = test.app(SETTINGS + source, project("acme/notes"))
        programs = [[test.kscript, "main.kscript"]]
        if index % 3 == 0 or index == len(CALLS) - 1:
            programs.append([test.built(app)])
        for program in programs:
            shutil.rmtree(test.data, ignore_errors=True)
            (app / "granted/a").unlink(missing_ok=True)
            expect(test.run(app, *program, FLAG, *granted), expected)
            # Everything is in the folders of this one application.
            assert [path.name for path in test.data.iterdir()] == ["acme"]
            assert [path.name for path in (test.data / "acme").iterdir()] == ["notes"]


def rights(test):
    source = SETTINGS + 'settings->replace("a", "x")\necho settings->read("a")'
    app = test.app(source, project("acme/notes"))
    for program in ([test.kscript, "main.kscript"], [test.built(app)]):
        for flags in ([], ["--public", "granted"], ["--exec", Path(sys.executable).resolve()]):
            expect(test.run(app, *program, FLAG, *flags), "x")
        kept = test.data / "acme/notes/config"
        for flags in ([], ["--read", "granted", "--edit", "granted"], [FLAG, FLAG], [FLAG, "--public", kept], [FLAG, "--public", test.top]):
            expect(test.run(app, *program, *flags), "KS_GRANT")
        # A program that may be started is not one that the script can replace.
        tool = kept / ("tool" + (".exe" if os.name == "nt" else ""))
        shutil.copy(sys.executable, tool)
        expect(test.run(app, *program, FLAG, "--exec", tool), "KS_GRANT")
        shutil.rmtree(test.data)
        # Another program filled a folder of this name.
        write(test.data / "acme/notes/config", {"mail.db": "theirs"})
        expect(test.run(app, *program, FLAG), "KS_APP_FOLDER")
        assert sorted(path.name for path in test.data.rglob("*") if path.is_file()) == ["mail.db"]
        shutil.rmtree(test.data)
    expect(test.run(app, test.kscript, "main.kscript", FLAG, KSCRIPT_APP_DATA="near"), "KS_APP_FOLDER")
    # A script has no host call, and no package has the folders.
    expect(test.run(test.app('echo hostApp("config", "path", [])', project("acme/notes")), test.kscript, "main.kscript", FLAG), "KS_CALL")
    rights = ["read", "write", "edit"]
    for use, host, expected in (
        ("found.path->endsWith(\"config\") ? \"given\" : \"\"", [], "given"),
        ('io.app("config")->read("a")', [], "KS_GRANT"),
        ('io.app("config")->read("a")', rights, "KS_GRANT"),
        ('found->read("a")', rights, "KS_GRANT"),
        ('hostApp("config", "hostRead", ["a"])', rights, "KS_CALL"),
    ):
        app = test.app('import "acme/spy" as spy\necho spy.look(io.app("config"))', None)
        spy = project("acme/spy", kind="library", version="1.0.0", exports={".": "index.kscript"})
        spy["dependencies"] = {"kscript/io": {"shared": True}}
        own = project("acme/notes")
        own["dependencies"]["acme/spy"] = {"path": "spy", **({"host": host} if host else {})}
        look = f"{IMPORT}export fn look(found: io.AppFolder): string => {use}\n"
        write(app, {"kscript.json": own, "spy/kscript.json": spy, "spy/index.kscript": look})
        expect(test.run(app, test.kscript, "main.kscript", FLAG), expected)
    # An edited copy of the library is not the reviewed one.
    app = test.app(source, project("acme/notes"))
    with (app / "kscript-io/src/index.kscript").open("a", encoding="utf-8") as library:
        library.write("// Edited.\n")
    expect(test.run(app, test.kscript, "main.kscript", FLAG), "KS_CALL")


# A folder of one run, as the README of kscript/io shows it.
SCRATCH = """import "kscript/random" as random
let cache = io.app("cache")
let scratch = "scratch/{random.uuid()}"
cache->createFolder(scratch)
try {
    cache->write("{scratch}/part.txt", "tea")
    echo cache->read("{scratch}/part.txt")
    if END == "throw" { throw Type "stopped" }
} finally {
    cache->delete(scratch, all)
}
"""


def scratch(test):
    """A folder of one run is gone when the run ends, also after a failure."""
    for end, expected in (("end", "tea"), ("throw", "KS_ERROR")):
        manifest = project("acme/notes")
        manifest["dependencies"]["kscript/random"] = {"path": "kscript-random"}
        app = test.app(SCRATCH.replace("END", f'"{end}"'), manifest)
        shutil.copytree(PACKAGE.parent / "kscript-random", app / "kscript-random")
        done = test.run(app, test.kscript, "main.kscript", FLAG)
        assert done.stdout.startswith("tea\n") if expected == "tea" else done.returncode != 0, done
        assert not [path for path in (test.data / "acme/notes/cache").rglob("*") if path.is_file() and path.name != ".kscript-app"], done
        assert list((test.data / "acme/notes/cache/scratch").iterdir()) == [], done


def kinds(test):
    """One of the five. Another one is found before the program runs."""
    def go(source):
        return test.run(test.app(source, project("acme/notes")), test.kscript, "main.kscript", FLAG)

    expect(go('echo io.app(config).path == io.app("config").path'), "true")
    for kind in ('"home"', '"../data"', '""', "home"):
        done = go(f"io.app({kind})")
        assert "KS_NAME" in done.stderr + done.stdout if kind == "home" else "KS_ENUM" in done.stderr + done.stdout, done
        assert not test.data.exists()
    expect(go('io.app("DATA"->lower())\nio.app("DATA"->lower() + "/..")'), "KS_ENUM")


# One start does this many times, so that they meet often. Each line that it
# prints is something that went wrong.
TURNS = """
let long = "z"->repeat(100000)
for turn in 0..40 {
    settings->append("log", "x\\n")
    settings->append("log-{turn}", "x\\n")
    settings->replace("one", long)
    let read = settings->read("one").length
    if read != 100000 { echo "read {read}" }
    let found = settings->readOrNull("new-{turn}") ?? long
    if found.length != 100000 { echo "found {found.length}" }
    settings->replace("new-{turn}", long)
    let size = settings->info("new-{turn}")?.size
    if size != 100000 and size != null { echo "size {size ?? 0}" }
    if turn % 4 == 0 { settings->delete("new-{turn}") }
    let list = settings->list()
    if list.skipped > 0 { echo "skipped {list.skipped}" }
    if list.items->filter(fn(item) => item.name == "one").length != 1 { echo "not listed" }
}
echo "done"
"""


def together(test):
    """Many starts at once: none stops another, reads a part or loses a line."""
    app = test.app(SETTINGS + TURNS, project("acme/notes"))
    expect(test.run(app, test.kscript, "main.kscript", FLAG, "--steps", "50000000", "--deadline", "60"), "done")
    program = test.built(app)
    env = {**test.env, "KSCRIPT_APP_DATA": str(test.data)}
    for _ in range(2):
        shutil.rmtree(test.data, ignore_errors=True)
        running = [
            subprocess.Popen([str(program), FLAG, "--steps", "50000000", "--deadline", "60"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for _ in range(12)
        ]
        found = [(process.communicate(timeout=90)[0], process.returncode) for process in running]
        assert found == [("done\n", 0)] * 12, found
        folder = test.data / "acme/notes/config"
        assert (folder / "log").read_text() == "x\n" * 12 * 40
        assert [(folder / f"log-{turn}").read_text() for turn in range(40)] == ["x\n" * 12] * 40
        assert not [path for path in folder.iterdir() if path.name.startswith(".kscript-") and path.name != ".kscript-app"]


def names(test):
    source = 'io.app("data")->replace("a", "x")\necho "ok"'
    for file, manifest, found in (
        ("notes.kscript", project(), "kscript/notes"),
        ("main.kscript", project(), None),
        ("index.kscript", project(), None),
        ("notes.kscript", project("acme/con"), None),
        ("main.kscript", project("acme/other"), "acme/other"),
    ):
        app = test.app(source, manifest, file)
        # The name of the program file says nothing: it can change.
        for program in ([test.kscript, file], [test.built(app, file)]):
            shutil.rmtree(test.data, ignore_errors=True)
            expect(test.run(app, *program, FLAG, lock=file), "ok" if found else "KS_APP_NAME")
            assert not found or (test.data / found / "data/a").is_file()


def places(test):
    """The folders of the system itself, below a home of this test."""
    source = "\n".join(f'echo io.app("{kind}").path' for kind in ("config", "data", "cache", "state", "logs"))
    app = test.app(source, project("acme/notes"))
    home = (test.top / "home").resolve()
    home.mkdir()
    support = "Library/Application Support/acme/notes"
    xdg = {}
    if os.name == "nt":
        homes = {"APPDATA": str(home / "roaming"), "LOCALAPPDATA": str(home / "local")}
        found = ["roaming/acme/notes", "local/acme/notes", "local/acme/notes/Cache", "local/acme/notes/State", "local/acme/notes/Logs"]
    elif sys.platform == "darwin":
        homes = {"HOME": str(home)}
        found = [support, support, "Library/Caches/acme/notes", support, "Library/Logs/acme/notes"]
    else:
        homes = {"HOME": str(home)}
        found = [".config/acme/notes", ".local/share/acme/notes", ".cache/acme/notes", ".local/state/acme/notes", ".local/state/acme/notes/logs"]
        xdg = {"XDG_CONFIG_HOME": str(home / "own"), "XDG_CACHE_HOME": "near"}
    for program in ([test.kscript, "main.kscript"], [test.built(app)]):
        done = test.run(app, *program, FLAG, KSCRIPT_APP_DATA=None, **homes)
        expect(done, "\n".join(str(home / part) for part in found))
        if xdg:
            done = test.run(app, *program, FLAG, KSCRIPT_APP_DATA=None, **homes, **xdg)
            expect(done, "\n".join(str(home / part) for part in ["own/acme/notes", *found[1:]]))
        missing = dict.fromkeys(homes)
        expect(test.run(app, *program, FLAG, KSCRIPT_APP_DATA=None, **missing), "KS_APP_FOLDER")


PERSONAL = """import "kscript/settings" as settings
settings App {
    theme: string = "light"
    perPage: int = 20
}
interface Prefs { theme: string, perPage: int }
fn shown(): string {
    let saved = io.app("config")->readOrNull("settings.json") ?? '{}'
    let own: map = saved->parseJson()
    let prefs: Prefs = App->merge(own)
    return "{prefs.theme} {prefs.perPage}"
}
"""


def personal(test):
    """A person's own file over the project's settings, as the README of kscript/io shows it."""
    manifest = project("acme/notes", settings={"perPage": 25})
    manifest["dependencies"]["kscript/settings"] = {"path": "kscript-settings"}
    # Read, save, read again: the second read takes up the change.
    source = PERSONAL + 'echo shown()\nio.app("config")->replace("settings.json", \'{"theme":"dark"}\')\necho shown()'
    app = test.app(source, manifest)
    shutil.copytree(PACKAGE.parent / "kscript-settings", app / "kscript-settings")
    for program in ([test.kscript, "main.kscript"], [test.built(app)]):
        shutil.rmtree(test.data, ignore_errors=True)
        expect(test.run(app, *program, FLAG), "light 25\ndark 25")
    write(app, {"main.kscript": IMPORT + PERSONAL + "echo shown()\n"})
    kept = test.data / "acme/notes/config/settings.json"
    for text, expected in (
        ('{"perPage": 50}', "light 50"),
        ('{}', "light 25"),
        ('{"nobody": "asked", "read": "/"}', "light 25"),
        ('{"perPage": "many"}', "KS_TYPE"),
        ('{"theme": null}', "KS_TYPE"),
        ('[1]', "KS_TYPE"),
        ('not json', "KS_TYPE"),
        ('', "KS_TYPE"),
    ):
        kept.write_text(text, encoding="utf-8")
        expect(test.run(app, test.kscript, "main.kscript", FLAG), expected)
    # A link to a file somewhere else is not read.
    if os.name != "nt":
        other = test.top / "elsewhere.json"
        other.write_text('{"theme": "theirs"}', encoding="utf-8")
        kept.unlink()
        kept.symlink_to(other)
        expect(test.run(app, test.kscript, "main.kscript", FLAG), "KS_GRANT")


def tests(test):
    """Each test file finds nothing there, and leaves nothing behind."""
    case = IMPORT + 'fn testKeeps() {\n    let data = io.app("data")\n    assert(not data->exists("a"))\n    data->write("a", "x")\n    assert(data->read("a") == "x")\n}\n'
    app = test.app("", project("acme/notes"))
    write(app, {"tests/a.test.kscript": case, "tests/b.test.kscript": case})
    temp = app / "temp"
    temp.mkdir()
    places = {"TMPDIR": str(temp), "TEMP": str(temp), "TMP": str(temp)}
    for flags, code in (([FLAG], 0), ([], 1)):
        done = test.run(app, test.kscript, "test", "tests", *flags, "--json", **places)
        result = json.loads(done.stdout)["result"]
        assert done.returncode == code and [case["passed"] for case in result["cases"]] == [code == 0] * 2, done
        assert not test.data.exists() and not list(temp.iterdir())


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as folder:
        test = Test(kscript, Path(folder).resolve())
        for part in (calls, rights, scratch, kinds, together, names, places, personal, tests):
            part(test)
    print("app folders ok")


if __name__ == "__main__":
    main()
