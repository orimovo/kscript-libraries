#!/usr/bin/env python3
"""Build a packaged app, look into it with the tools of its own system, and open it.

    python3 -B tests/app_program.py KSCRIPT WINDOW_PROGRAM [--shell]

The window opens for about a second and closes itself. It needs a display. On
Linux run it under xvfb-run. With `--shell` the system opens the app, as a double
click does. Leave that out on a computer somebody uses: it makes the app known
to the system. Nothing is installed, and the home folder is a new one."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
MAC, WINDOWS = sys.platform == "darwin", sys.platform == "win32"
ID = "app.kscript.test-notes"
LIBRARIES = ("desktop", "io", "process")
# On Linux /bin is often a link, and no part of a granted path may be one.
ECHO = {"macos": "/bin/echo", "linux": "/usr/bin/echo"}

# What it leaves in its folder is the proof that it ran, wherever its output is.
SOURCE = '''import "kscript/desktop" as ui
import "kscript/io" as io
import "kscript/process" as process

fn view(count: int): ui.Element => ui.column([
    ui.menu("File", [ui.item("Add", fn() => count + 1, keys: "mod+n")]),
    ui.text("{count} {io.readText("start.txt")}"),
    ui.timer(60ms, fn() => count < 5 ? count + 1 : ui.close(count)),
])

fn main(words?: list<string>) {
    let files = words ?? []
    echo "said"
    // Its own output carries the calls to the window.
    process.run(["by a program"], show: true)
    let last = ui.window("Notes", 0, view, width: 220, height: 120)
    io.replaceText("start.txt", "{last} {files->join(",")}")
    io.writeText("ran-{last}.txt", "done")
    if files->contains("fail") => throw Broken "the reason"
}
'''


def run(command, **more):
    # An app that stops waits for the person to read why.
    try:
        done = subprocess.run([str(part) for part in command], capture_output=True, timeout=60, **more)
    except subprocess.TimeoutExpired as late:
        raise AssertionError(command, late.stdout, late.stderr) from None
    return done.returncode, done.stdout.decode(errors="replace"), done.stderr.decode(errors="replace")


def ok(command, **more):
    code, output, said = run(command, **more)
    assert code == 0, (command, code, output, said)
    return output


def project(folder, app):
    for name in LIBRARIES:
        shutil.copytree(ROOT / f"libraries/kscript-{name}", folder / f"kscript-{name}")
    dependencies = {f"kscript/{name}": {"path": f"kscript-{name}"} for name in LIBRARIES}
    (folder / "kscript.json").write_text(json.dumps(
        {"schemaVersion": 1, "main": "notes.kscript", "dependencies": dependencies, "app": app}))
    # Windows has no small program that only prints its words.
    lines = [line for line in SOURCE.splitlines(True) if not WINDOWS or "process" not in line]
    (folder / "notes.kscript").write_text("".join(lines))
    (folder / "start.txt").write_text("first")
    (folder / "more").mkdir()
    (folder / "more/ä b.txt").write_text("more", encoding="utf-8")


APP = {"name": "Test Notes", "version": "1.2.3", "id": ID, "files": ["start.txt", "more"],
       "rights": {"read": "data", "edit": "data"} | ({} if WINDOWS else {"exec": ECHO})}


def look(path):
    """What the system itself says about the app."""
    if MAC:
        ok(["/usr/bin/codesign", "--verify", "--deep", "--strict", path])
        info = json.loads(ok(["/usr/bin/plutil", "-convert", "json", "-o", "-", path / "Contents/Info.plist"]))
        assert info["CFBundleIdentifier"] == ID and info["CFBundleShortVersionString"] == "1.2.3", info
        icons = path.parent / "icons.iconset"
        ok(["/usr/bin/iconutil", "-c", "iconset", path / "Contents/Resources/AppIcon.icns", "-o", icons])
        assert len(list(icons.iterdir())) >= 6
    elif WINDOWS:
        exe = path / "Test Notes.exe"
        said = json.loads(ok(["powershell", "-NoProfile", "-Command",
                              # Without this an error leaves 0 for each colour.
                              "$ErrorActionPreference = 'Stop'; Add-Type -AssemblyName System.Drawing; $i = (Get-Item $env:APP).VersionInfo;"
                              "$c = [System.Drawing.Icon]::ExtractAssociatedIcon($env:APP).ToBitmap().GetPixel(16, 3);"
                              "@{n=$i.ProductName; v=$i.FileVersion; d=$i.FileDescription; b=[int]$c.B; r=[int]$c.R} | ConvertTo-Json -Compress"],
                             env=os.environ | {"APP": str(exe)}))
        # The icon of KScript is violet at its edge, and that of any program is not.
        assert (said["n"], said["v"], said["d"]) == ("Test Notes", "1.2.3", "Test Notes") and said["b"] > said["r"], said
        # No console opens beside it: the subsystem is that of windows.
        data = exe.read_bytes()
        head = int.from_bytes(data[0x3C:0x40], "little")
        assert int.from_bytes(data[head + 92:head + 94], "little") == 2
    else:
        entry = path / "Test Notes.desktop"
        ok(["desktop-file-validate", entry])
        assert os.access(path / "Test Notes", os.X_OK) and (path / "Test Notes.png").is_file()


def start_of(path):
    """The program a person opens, and the folder with its files."""
    if MAC:
        return path / "Contents/MacOS/Test Notes", path / "Contents/Resources", path / "Contents/MacOS/program"
    end = ".exe" if WINDOWS else ""
    return path / f"Test Notes{end}", path / "app", path / f"app/program{end}"


def drawable(path):
    """Where the test computer has no OpenGL 2: tools/test_windows.sh has it here."""
    if gl := os.environ.get("KSCRIPT_TEST_GL"):
        shutil.copy(Path(gl) / "opengl32.dll", path)


def home_of(folder):
    """A home of its own, and where the app keeps its files in it."""
    home = folder / "home"
    home.mkdir()
    env = os.environ | {"HOME": str(home), "USERPROFILE": str(home), "APPDATA": str(home / "roaming"),
                        "LOCALAPPDATA": str(home / "local"), "XDG_DATA_HOME": str(home / "share"),
                        "XDG_CACHE_HOME": str(home / "cache")}
    env.pop("KSCRIPT_STDIN", None)
    data = {"darwin": home / "Library/Application Support", "win32": home / "roaming"}.get(sys.platform, home / "share")
    return env, data / ID


def stops(command, env, wanted):
    """It says why and waits for the person, so it is ended here."""
    child = subprocess.Popen([str(part) for part in command], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        said = b""
        while not all(word in said for word in wanted):
            part = child.stderr.readline()
            assert part, said
            said += part
        time.sleep(0.5)
        assert child.poll() is None, "the window with the reason is gone"
    finally:
        child.kill()
        child.wait()
        child.stderr.close()


def main():
    shell = "--shell" in sys.argv
    kscript, window = (Path(arg).resolve() for arg in sys.argv[1:3])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = Path(folder).resolve()
        work = folder / "project"
        work.mkdir()
        project(work, APP)
        os.environ["PATH"] = os.pathsep.join(filter(None, (os.environ.get("KSCRIPT_TEST_GL"), os.environ["PATH"])))
        env, data = home_of(folder)
        kept = {"env": env | {"KSCRIPT_HOME": str(folder / "kscript")}, "cwd": work}
        build = [kscript, "build", "--app", "--service", f"desktop={window}"]
        ok([kscript, "lock", "notes.kscript"], **kept)
        made = json.loads(ok(build, **kept))["result"]["apps"][0]
        path = Path(made["path"])
        # It says what the app may do, and nothing needs a right it lacks.
        assert any(line.startswith("May: ") for line in made["notes"]), made
        look(path)
        drawable(path)
        exe, inside, program = start_of(path)
        print("ok: built and looked into")

        # Another folder than the one it was built in, with a space in its name.
        there = folder / "moved here"
        there.mkdir()
        path = Path(shutil.move(path, there / path.name))
        exe, inside, program = start_of(path)
        code, _, said = run([exe, "a b.txt", "--edit", "/"], env=env)
        assert code == 0 and "said" in said and (WINDOWS or "by a program" in said), (code, said)
        # What follows the name reaches the script as its words, also an option.
        assert (data / "start.txt").read_text() == "5 a b.txt,--edit,/", (data / "start.txt").read_text()
        assert (data / "more/ä b.txt").exists() and (data / "ran-5.txt").exists()
        assert not (folder / "home/start.txt").exists()
        print("ok: opened with the rights its maker gave")

        # A file somebody changed stays at the next start.
        (data / "ran-5.txt").unlink()
        (data / "start.txt").write_text("mine")
        if shell:
            opened(path, env, data)
        else:
            ok([exe], env=env)
        assert (data / "ran-5.txt").exists() and (data / "start.txt").read_text() == "5 "
        print("ok: opened again", "by the system" if shell else "")

        (data / "ran-5.txt").unlink()
        stops([exe, "fail"], env, [b"the reason"])
        # Another program in its place is not started.
        (data / "ran-5.txt").unlink()
        whole = program.read_bytes()
        program.write_bytes(whole + b"x")
        stops([exe], env, [b"\n"])
        assert not (data / "ran-5.txt").exists()
        program.write_bytes(whole)
        # An app that may change its own folder could give itself more rights.
        described = json.loads((inside / "app.json").read_text())
        described["rights"]["edit"] = described["rights"]["read"] = "documents"
        (inside / "app.json").write_text(json.dumps(described))
        documents = Path(env["HOME"]) / "Documents"
        documents.mkdir()
        own = Path(shutil.move(path, documents / path.name))
        stops([start_of(own)[0]], env, [b"\n"])
        path = Path(shutil.move(own, there / path.name))
        # Without the folder that belongs to it.
        shutil.move(inside, folder / "taken")
        stops([exe], env, [b"\n"])
        print("ok: says why it stops")
        refused(kept, build, work)
        print("ok: refuses wrong settings")
        other(kept, build, work, window)
        print("ok: builds for other systems")


def opened(path, env, data):
    """As a double click does it."""
    if MAC:
        ok(["/usr/bin/open", "-n", "-W", "--env", f"HOME={env['HOME']}", path])
        return
    if WINDOWS:
        # The shell starts it with the environment of this process.
        os.environ.update(env)
        os.startfile(start_of(path)[0])
    else:
        entry = Path(ok([start_of(path)[0], "--add-launcher"], env=env).strip())
        ok(["desktop-file-validate", entry])
        # From the menu of the desktop, and from the folder of the app.
        for file, folder in ((entry, path.parent), (path / "Test Notes.desktop", path)):
            (data / "ran-5.txt").unlink(missing_ok=True)
            ok(["gio", "launch", file], env=env, cwd=folder)
            ran(data)
        ok([start_of(path)[0], "--remove-launcher"], env=env)
        assert not entry.exists()
        return
    ran(data)


def ran(data):
    until = time.monotonic() + 60
    while not (data / "ran-5.txt").exists():
        assert time.monotonic() < until, "the app did not run"
        time.sleep(0.2)
    # The last thing it does is that file, and then it ends.
    time.sleep(2)


def refused(kept, build, work):
    manifest = json.loads((work / "kscript.json").read_text())
    small = (ROOT / "desktop/tests/icon.png").read_bytes()
    (work / "small.png").write_bytes(small)
    for change, about in (
        ({"nmae": "Notes"}, "nmae"), ({"name": "a/b"}, "a/b"), ({"name": "con"}, "con"), ({"version": "1.2"}, "1.2"),
        ({"id": "notes"}, "notes"), ({"icon": "small.png"}, "small.png"), ({"icon": "../x.png"}, "../x.png"),
        ({"files": ["none"]}, "none"), ({"files": "more"}, "files"), ({"rights": {"read": "disk"}}, "rights"),
        ({"rights": {"read": "data", "edit": "documents"}}, "edit"), ({"rights": {"exec": "tool"}}, "exec"),
        ({"rights": {"connect": "example.org"}}, "connect"), ({"rights": {"service": "none.json"}}, "none.json"),
        ({"rights": {"all": True}}, "all"),
    ):
        app = {name: value for name, value in (APP | change).items() if value is not None}
        (work / "kscript.json").write_text(json.dumps(manifest | {"app": app}))
        code, output, said = run([*build, "--out", work / "refused", "--service", kept["cwd"] / "small.png"], **kept)
        report = json.loads(output or said)["diagnostics"][0]
        assert code != 0 and report["code"] == "KS_APP" and about in report["message"], (change, report)
        assert not list((work / "refused").glob("*")), change
    # A folder that is no app of this project stays as it is.
    (work / "kscript.json").write_text(json.dumps(manifest))
    mine = work / "dist" / ("Test Notes.app" if MAC else "Test Notes")
    mine.mkdir(parents=True)
    (mine / "mine.txt").write_text("mine")
    assert run(build, **kept)[0] != 0 and (mine / "mine.txt").read_text() == "mine"
    shutil.rmtree(mine)
    # Its own app is replaced, and without a setting the script gives the name.
    for app in (APP, APP | {"version": "1.2.4"}, None):
        given = {name: value for name, value in (manifest | {"app": app}).items() if value is not None}
        (work / "kscript.json").write_text(json.dumps(given))
        made = json.loads(ok(build, **kept))["result"]["apps"][0]
    assert Path(made["path"]).stem == "Notes" and any('"edit"' in note for note in made["notes"]), made
    (work / "kscript.json").write_text(json.dumps(manifest))


def other(kept, build, work, window):
    """The runtime of this system stands in for the others: `--parts` has them."""
    parts = work / "parts"
    parts.mkdir()
    system = "macos" if MAC else "windows" if WINDOWS else "linux"
    names = [f"{system}-x64", f"{system}-arm64"]
    ok([build[0], "build", "none.kscript", "--app", "--runtime", parts / "runtime"], **kept)
    for name in names:
        shutil.copy(parts / "runtime", parts / f"kscript-runtime-{name}")
        shutil.copy(window, parts / f"kscript-desktop-{name}")
    for name in names:
        out = work / f"out-{name}"
        made = json.loads(ok([*build, "--parts", parts, "--target", name, "--out", out], **kept))["result"]["apps"]
        assert made[0]["target"] == name and start_of(Path(made[0]["path"]))[2].is_file(), made
    missing_runtime(kept, build, parts)


def missing_runtime(kept, build, parts):
    # The missing runtime is intentional. Do not wait for a release download
    # for this fictitious system or accept an unrelated failure as a pass.
    offline = kept | {"env": kept["env"] | {"KSCRIPT_NO_DOWNLOADS": "1"}}
    code, output, said = run([*build, "--parts", parts, "--target", "amiga"], **offline)
    report = json.loads(output or said)["diagnostics"][0]
    assert code != 0 and report["code"] == "KS_APP" and "no KScript runtime for amiga" in report["message"], report


if __name__ == "__main__":
    main()
