#!/usr/bin/env python3
"""Open real windows with the window program, for about two seconds.

Nothing has to be clicked: the timers of the windows do what a person would.
It needs a display. On Linux run it under xvfb-run."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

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
            assert done.returncode == 0 and done.stdout.split() == ["7,30", "30"], done
            print("ok:", Path(start[0]).name)


if __name__ == "__main__":
    main()
