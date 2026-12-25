#!/usr/bin/env python3
"""Open real windows with the window program, for about two seconds.

Nothing has to be clicked: the timers of the windows do what a person would.
It needs a display. On Linux run it under xvfb-run: with xdotool and xclip there,
it also copies and pastes, which presses keys on that private display only."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]

# The second window opens from a handler, stands on the first and answers it.
# The first one rests meanwhile, goes on after a failure and closes itself.
SOURCE = '''import "kscript/desktop" as ui
struct State { count: int = 0, told: int = 0, failed: bool = false }

fn inner(count: int): ui.Element => ui.column([
    ui.title("Inner {count}"), ui.text("{count}"),
    ui.timer(60ms, fn() => count < 3 ? count + 1 : ui.close(count * 10)),
])
fn step(now: State): State {
    if now.count == 2 and now.told == 0 { return now->set("told", ui.window("Inner", 0, inner, width: 200, height: 120)) }
    let next = now->set("count", now.count + 1)
    return now.count < 6 ? next : ui.close(next)
}
fn view(now: State): ui.Element => ui.column([
    ui.title("Outer {now.count}"),
    ui.text("{now.count}", size: 32, align: "center"),
    ui.row([ui.button("One", fn() => now), ui.button("Two", fn() => now)], wrap),
    ui.timer(60ms, fn() => step(now)),
    ui.column([ui.list(10000, fn(at) => ui.text("Row {at}"))], scroll),
])
let last = ui.window("Outer", State(), view, width: 320, height: 240, frame: {titlebar: "border"})
echo "{last.count},{last.told}"
echo ui.window("Next", 0, inner, width: 200, height: 120)
'''

# It closes itself once the text from the other program is in the field.
CLIPBOARD = '''import "kscript/desktop" as ui
fn view(name: string): ui.Element => ui.column([
    ui.field("Name", name, onChange: fn(text) => text),
    ui.timer(50ms, fn() => name == "Zoe" ? ui.close(name) : name),
])
echo ui.window("Clipboard", "Ann", view, width: 240, height: 120)
'''


def until(find):
    """What `find` gives once it is something, or an error after a while."""
    end = time.monotonic() + 20
    while time.monotonic() < end:
        if found := find():
            return found
        time.sleep(0.1)
    raise TimeoutError(find)


def clipboard(command, folder):
    """Another program reads what the window copied, and the other way round."""
    def tool(*args, text=None):
        # xclip stays to answer for the text, so its output must not be waited for.
        out = subprocess.DEVNULL if text else subprocess.PIPE
        return subprocess.run(args, input=text, stdout=out, stderr=subprocess.DEVNULL, text=True, timeout=10).stdout
    (folder / "main.kscript").write_text(CLIPBOARD)
    subprocess.run([command[0], "lock", "main.kscript"], cwd=folder, check=True, capture_output=True, timeout=60)
    script = subprocess.Popen(command, cwd=folder, stdout=subprocess.PIPE, text=True)
    try:
        window = until(lambda: tool("xdotool", "search", "--onlyvisible", "--name", "^Clipboard$")).split()[0]
        def copied():
            tool("xdotool", "windowfocus", window)
            tool("xdotool", "key", "Tab", "ctrl+a", "ctrl+c")
            return tool("xclip", "-selection", "clipboard", "-o") == "Ann"
        until(copied)
        tool("xclip", "-selection", "clipboard", "-i", text="Zoe")
        tool("xdotool", "key", "ctrl+a", "ctrl+v")
        assert script.communicate(timeout=20)[0].split() == ["Zoe"]
    finally:
        script.kill()


def why(program):
    """What the window program itself says. `kscript` does not show that, so a
    program that ends on its own leaves only KS_SERVICE."""
    def frame(*fields):
        body = b"".join(len(text.encode()).to_bytes(4, "little") + text.encode() for text in fields)
        return len(body).to_bytes(4, "little") + body
    # As in src/own.rs of kscript-lang.
    few = ("systemroot", "windir", "userprofile", "appdata", "localappdata", "programdata", "temp", "tmp",
           "display", "xauthority", "home")
    given = {name: value for name, value in os.environ.items() if name.lower() in few}
    for title, environment, more in (("as kscript starts it", given, {}),
                                     ("with a border", given, {"titlebar": "border"}),
                                     ("with the whole environment", dict(os.environ), {})):
        window = {"title": "Why", "width": 240, "height": 120, "root": {"kind": "text", "text": "Why"}} | more
        with tempfile.TemporaryFile() as said, tempfile.TemporaryFile() as answers:
            started = subprocess.Popen([program], cwd=Path(program).parent, stdin=subprocess.PIPE,
                                       stdout=answers, stderr=said,
                                       env=environment | {"KSCRIPT_STDIN": "frames", "RUST_BACKTRACE": "1"})
            try:
                started.stdin.write(frame("window.open", json.dumps(window)) + frame("window.next"))
                started.stdin.flush()
                ended = started.wait(timeout=5)
                ended = f"ended with {ended} ({ended & 0xffffffff:#x})"
            except subprocess.TimeoutExpired:
                ended = "still open after 5 seconds"
            except OSError as error:
                ended = f"took no question: {error}"
            finally:
                started.kill()
                started.wait()
            said.seek(0)
            answers.seek(0)
            print(f"window program, {title}: {ended}\n  answers {answers.read(400)!r}\n"
                  + said.read(8000).decode(errors="replace"), file=sys.stderr)


def main():
    kscript, program = (str(Path(arg).resolve()) for arg in sys.argv[1:3])
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder).resolve()
        shutil.copytree(ROOT / "libraries/kscript-desktop", folder / "kscript-desktop")
        (folder / "kscript.json").write_text(json.dumps({
            "schemaVersion": 1, "main": "main.kscript",
            "dependencies": {"kscript/desktop": {"path": "kscript-desktop"}}}))
        (folder / "main.kscript").write_text(SOURCE)
        app = str(folder / "app") + (".exe" if sys.platform == "win32" else "")
        for command in (["lock", "main.kscript"], ["build", "main.kscript", "--out", app, "--fast"]):
            subprocess.run([kscript, *command], cwd=folder, check=True, capture_output=True, timeout=120)
        for start in ([kscript, "main.kscript"], [app]):
            done = subprocess.run([*start, "--service", "desktop=" + program], cwd=folder,
                                  capture_output=True, text=True, timeout=60)
            if done.returncode or done.stdout.split() != ["7,30", "30"]:
                why(program)
                raise AssertionError(done)
            print("ok:", Path(start[0]).name)
        if sys.platform != "linux":
            return
        dark = {name: value for name, value in os.environ.items() if name not in ("DISPLAY", "WAYLAND_DISPLAY")}
        done = subprocess.run([app, "--service", "desktop=" + program], cwd=folder, env=dark,
                              capture_output=True, text=True, timeout=30)
        assert done.returncode and "KS_THROW" in done.stdout + done.stderr, done
        print("ok: no display")
        if shutil.which("xdotool") and shutil.which("xclip"):
            clipboard([kscript, "main.kscript", "--service", "desktop=" + program], folder)
            print("ok: clipboard")


if __name__ == "__main__":
    main()
