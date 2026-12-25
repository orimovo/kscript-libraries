#!/usr/bin/env python3
"""`app.files` of this repository and `build.files` of kscript-lang keep one rule
for what goes to other people. Both are asked about the same files here.

    python3 -B tests/app_files.py KSCRIPT WINDOW_PROGRAM COMPILER_SOURCE

No window opens. KSCRIPT is built from COMPILER_SOURCE."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"

# Each stands in a listed folder, and is also listed by itself.
NAMES = (
    # Settings, and copies of them.
    ".env", ".ENV", ".env.local", ".env~", ".env-live", ".env_live", ".envrc", ".#.env", "#.env#",
    "live.env", "live.ENV", "live.env~", "live.env.bak", "live.env2", "live.envrc-old", "live.env copy",
    # Hidden.
    ".env.example", ".env.example~", ".gitignore", ".npmrc", ".DS_Store", ".git/config",
    ".kscript/services/db.json", "in/.netrc", ".env.d/live",
    # For everybody.
    "#.env.example#", "env", "env.d.ts", "environment.md", "a.environment", "rates.csv",
)
# Windows cannot hold such a name. The last two could mean another file.
ENDS = () if WINDOWS else (".env ", "live.env.", ".env.example.", "note.", "note ")

# The rules that stand in both as the same text: where ours is, and theirs.
SAME = (
    ("private", "desktop/src/pack.rs", "src/built_files.rs"),
    ("local_path", "desktop/src/pack.rs", "src/modules.rs"),
)

# `kscript build --app` takes a script with a window.
WINDOW_SCRIPT = '''import "kscript/desktop" as ui
fn view(count: int): ui.Element => ui.text("{count}")
fn main() {
    ui.window("Both", 0, view)
}
'''


def code(text):
    return [line.strip() for line in text.splitlines() if not line.strip().startswith("//")]


def rule(path, name):
    """The text of one function."""
    text = path.read_text(encoding="utf-8")
    found = re.search(rf"^( *)(?:pub\(crate\) )?fn {name}\(.*?\{{\n(.*?)^\1\}}", text, re.M | re.S)
    assert found, f"{path} has no `fn {name}`"
    return code(found[2])


def calls(path):
    """What asks Windows about an open file, without the words above it."""
    text = path.read_text(encoding="utf-8")
    return code(text[text.index("use std::"):])


def same_text(compiler):
    for name, ours, theirs in SAME:
        assert rule(ROOT / ours, name) == rule(compiler / theirs, name), f"`{name}` in {ours} differs from the one of the compiler"
    ours, theirs = "desktop/src/pack/links.rs", "meter/src/links.rs"
    assert calls(ROOT / ours) == calls(compiler / theirs), f"{ours} differs from {theirs} of the compiler"


def run(command, folder, env):
    done = subprocess.run([str(part) for part in command], cwd=folder, env=env, capture_output=True, timeout=120)
    return done.returncode, json.loads(done.stdout or done.stderr)


class Both:
    def __init__(self, kscript, window, folder, env):
        self.kscript, self.window, self.folder, self.env = kscript, window, folder, env
        self.made = 0

    def project(self, files):
        """A new folder with these files in it."""
        self.made += 1
        work = self.folder / str(self.made)
        work.mkdir()
        (work / "main.kscript").write_text('echo "x"\n')
        (work / "window.kscript").write_text(WINDOW_SCRIPT)
        shutil.copytree(ROOT / "libraries/kscript-desktop", work / "kscript-desktop")
        for name in files:
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("made-up")
        return work

    def settings(self, work, settings):
        (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1} | settings))

    def build_files(self, work, given):
        """None when the build stops. Else what went in, and what was left out."""
        self.settings(work, {"build": {"files": [given]}})
        out = work / "built"
        out.unlink(missing_ok=True)
        code, said = run([self.kscript, "build", "main.kscript", "--out", out], work, self.env)
        if code != 0:
            assert said["diagnostics"][0]["code"] == "KS_BUILD", said
            return None
        result = said["result"]
        return {file["path"] for file in result.get("files", [])}, set(result.get("leftOut", []))

    def app_files(self, work, given, hidden):
        """The same of an app. It names what it left out, so `hidden` is looked for."""
        self.settings(work, {
            "main": "window.kscript",
            "dependencies": {"kscript/desktop": {"path": "kscript-desktop"}},
            "app": {"name": "Both", "id": "app.kscript.both", "files": [given]},
        })
        code, said = run([self.kscript, "lock", "window.kscript"], work, self.env)
        assert code == 0, said
        build = [self.kscript, "build", "--app", "--service", f"desktop={self.window}", "--out", work / "dist"]
        code, said = run(build, work, self.env)
        if code != 0:
            assert said["diagnostics"][0]["code"] == "KS_APP", said
            return None
        app = said["result"]["apps"][0]
        inside = Path(app["path"]) / ("Contents/Resources/files" if sys.platform == "darwin" else "app/files")
        went = {file.relative_to(inside).as_posix() for file in inside.rglob("*") if file.is_file()}
        notes = "\n".join(app["notes"])
        return went, {name for name in hidden if name in notes}

    def agree(self, work, given):
        built = self.build_files(work, given)
        packed = self.app_files(work, given, built[1] if built else ())
        assert built == packed, (given, "build.files:", built, "app.files:", packed)
        return built


def main():
    kscript, window, compiler = (Path(arg).resolve() for arg in sys.argv[1:4])
    same_text(compiler)
    print("ok: one text for the names and the questions to Windows")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = Path(folder).resolve()
        env = os.environ | {"KSCRIPT_HOME": str(folder / "kscript")}
        both = Both(kscript, window, folder, env)
        # Plain files go in, so a stop below is not for some other reason.
        assert both.agree(both.project(["d/kept"]), "d") == ({"d/kept"}, set())
        seen = set()
        for name in NAMES + ENDS:
            work = both.project(["d/kept", f"d/{name}"])
            inside = both.agree(work, "d")
            alone = both.agree(work, f"d/{name}")
            seen.add("stopped" if inside is None else "left out" if inside[1] else "in")
            # Nobody gets a hidden file by writing its name.
            assert alone is None or not any(part.startswith(".") for part in name.split("/")), name
        # Each kind of answer was given, so the two were asked real questions.
        assert seen >= {"stopped", "left out", "in"}, seen
        for given in (".own", ".own/note"):
            assert both.agree(both.project([".own/note"]), given) is None
        # Spelt as on the disk, and no name that could mean another.
        for given in ("D", "d/Kept", "d//kept"):
            assert both.agree(both.project(["d/kept"]), given) is None, given
        print(f"ok: {len(NAMES + ENDS)} names, listed and in a folder")
        second(both)
        if not WINDOWS:
            work = both.project(["away", "d/kept"])
            (work / "d/link").symlink_to(work / "away")
            assert both.agree(work, "d") is None and both.agree(work, "d/link") is None
            print("ok: a link stops both")


def second(both):
    """A second name of a file can be outside the project."""
    work = both.project(["away", "d/kept"])
    os.link(work / "away", work / "d/linked")
    for given in ("d", "d/linked"):
        assert both.agree(work, given) is None, given
    print("ok: a file with a second name stops both")


if __name__ == "__main__":
    main()
