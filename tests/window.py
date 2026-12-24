#!/usr/bin/env python3
"""Drive kscript/desktop windows with a scripted window program.

python3 -B tests/window.py /path/to/kscript

The stand-in speaks the provider frames and plays events a person could cause,
late ones included. It needs no display."""
import atexit
from functools import cache
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]

FAKE = '''#!%s -I
import json, os, struct, sys
os.chdir(os.path.dirname(__file__))
events = json.load(open("events"))
log = open("calls", "a")
def read():
    size = sys.stdin.buffer.read(4)
    if len(size) < 4: sys.exit()
    data = sys.stdin.buffer.read(struct.unpack("<I", size)[0])
    fields = []
    while data:
        n = struct.unpack("<I", data[:4])[0]
        fields.append(data[4:4 + n].decode()); data = data[4 + n:]
    return fields
def write(*fields):
    data = b"".join(struct.pack("<I", len(f.encode())) + f.encode() for f in ("", *fields))
    sys.stdout.buffer.write(struct.pack("<I", len(data)) + data); sys.stdout.buffer.flush()
while True:
    fields = read()
    log.write(json.dumps(fields) + "\\n"); log.flush()
    if fields[0] == "window.next":
        event = events.pop(0) if events else {"n": 0, "kind": "closed"}
        write(*([json.dumps(event)] if event else []))
    else:
        write()
'''

ROWS = '''import "kscript/desktop" as ui
fn rows(names: list<string>): ui.Element => ui.column(names->map(fn(name) => ui.button("Delete", fn() => names->filter(fn(other) => other != name)KEY)))
let start: list<string> = ["milk", "tea", "oats"]
echo ui.window("Rows", start, rows)->join(",")
'''

FORM = '''import "kscript/desktop" as ui
struct Form { name: string = "", on: bool = false, size: float = 1, pick: string = "a", ticks: int = 0, sent: string = "" }
fn put(now: Form, name?: string, on?: bool, size?: float, pick?: string, ticks?: int, sent?: string): Form {
    return Form(name: name ?? now.name, on: on ?? now.on, size: size ?? now.size, pick: pick ?? now.pick, ticks: ticks ?? now.ticks, sent: sent ?? now.sent)
}
fn view(now: Form): ui.Element => ui.column([
    ui.field("Name", now.name, fn(value) => put(now, name: value), onEnter: fn() => put(now, name: "", sent: now.name)),
    ui.checkbox("On", now.on, fn(value) => put(now, on: value)),
    ui.slider("Size", now.size, fn(value) => put(now, size: value), min: 0, max: 10),
    ui.select("Pick", ["a", "b"], now.pick, fn(value) => put(now, pick: value)),
    ui.timer(1000, fn() => put(now, ticks: now.ticks + 1)),
])
echo ui.window("Form", Form(), view)->toJson()
'''


# The first press on Pay changes what is in its place, and the second one came
# before the person saw that: switched off, another label, or another kind.
LATE = [('''import "kscript/desktop" as ui
fn view(now: string): ui.Element => ui.column([now == "" ? ui.button("Pay", fn() => "paid") : AFTER])
echo ui.window("Pay", "", view)
'''.replace("AFTER", after), "paid") for after in (
    'ui.button("Pay", fn() => "paid twice", disabled: true)',
    'ui.button("Erase disk", fn() => "erased")',
    'ui.button("Pay", fn() => "paid twice", key: "again")',
    'ui.timer(1000, fn() => "ticked")',
)]

FAILING = '''import "kscript/desktop" as ui
fn go(now: int): int {
    if now == 0 => throw Broken "no"
    return now
}
fn view(now: int): ui.Element => ui.button("Go", fn() => go(now))
let first = ui.window("First", 0, view) catch Broken => err.type
let second = ui.window("Second", 5, view)
echo "{first},{second}"
'''

NESTED = '''import "kscript/desktop" as ui
struct Counter { count: int = 0, name: string = "" }
fn counter(now: Counter): ui.Element => ui.row([
    ui.button("+", fn() => Counter(count: now.count + 1, name: now.name)),
    ui.field("Name", now.name, fn(value) => Counter(count: now.count, name: value), onEnter: fn() => Counter(count: 0, name: now.name)),
])
struct Pair { left: Counter, right: Counter }
fn both(now: Pair): ui.Element => ui.column([
    ui.nest(counter(now.left), fn(next: Counter) => Pair(left: next, right: now.right)),
    ui.nest(ui.box(counter(now.right)), fn(next: Counter) => Pair(left: now.left, right: next)),
])
echo ui.window("Pair", Pair(left: Counter(), right: Counter()), both)->toJson()
'''

STYLED = '''import "kscript/desktop" as ui
let theme = ```ui
RULES
```
fn view(now: int): ui.Element => ui.box(ui.text("Hi", variant: "title"), variant: "card")
echo ui.window("Styled", 1, view, styles: theme)
'''


FRAMED = '''import "kscript/desktop" as ui
fn view(now: int): ui.Element => ui.text("Notes", style: {size: 22, weight: "bold"})
echo ui.window("Notes", 0, view, height: 200, frame: {minWidth: 300, scheme: "dark", system: "gnome", titlebar: "none", resizable: false})
'''


def step(at, of, kind, text="", key=None):
    """One step to an element, as the person saw it. A key stands for its label."""
    return {"at": at, "of": of, "kind": kind} | ({"key": key} if key else {"text": text})


TOP = step(0, 1, "column")


def click(n, *path):
    return {"n": n, "kind": "click", "path": list(path)}


class Failed(Exception):
    """The application stopped, with or without calling the window program."""


@cache
def program():
    """The stand-in, one file for every run. macOS can hold a new program for
    seconds before its first start, which is more than the host waits for."""
    folder = Path(tempfile.mkdtemp()).resolve()
    atexit.register(shutil.rmtree, folder)
    fake = folder / "window-program"
    fake.write_text(FAKE % sys.executable)
    fake.chmod(0o700)
    (folder / "events").write_text("[]")
    # It ends without any input.
    subprocess.run([fake], stdin=subprocess.DEVNULL, check=True, timeout=60)
    return fake


def play(kscript, source, events):
    """Run an application against the stand-in. Returns its output and the calls."""
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder).resolve()
        for name in ("service", "desktop"):
            shutil.copytree(ROOT / f"libraries/kscript-{name}", folder / f"kscript-{name}")
        (folder / "kscript.json").write_text(json.dumps({
            "schemaVersion": 1,
            "main": "main.kscript",
            "dependencies": {
                "kscript/service": {"path": "kscript-service"},
                "kscript/desktop": {"path": "kscript-desktop", "service": True},
            },
        }))
        (folder / "main.kscript").write_text(source)
        fake = program()
        log = fake.with_name("calls")
        log.unlink(missing_ok=True)
        fake.with_name("events").write_text(json.dumps(events))
        for command in (["lock", "main.kscript"], ["run", "main.kscript", "--service", str(fake)]):
            done = subprocess.run([kscript, *command], cwd=folder, capture_output=True, text=True, timeout=30)
            if done.returncode:
                raise Failed(done.stdout + done.stderr, log.exists())
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        return json.loads(done.stdout)["result"]["output"], calls


def main():
    if os.name != "posix":
        print("windows skipped: the stand-in is a script with a #! line")
        return
    kscript = str(Path(sys.argv[1]).resolve())
    keyed = ROWS.replace("KEY", ", key: name")

    # Two quick presses on the first row. The second one was made before the
    # person saw the list without "milk", so it must not delete "tea".
    first = [click(n, TOP, step(0, 3, "button", "Delete")) for n in (1, 2)]
    output, calls = play(kscript, ROWS.replace("KEY", ""), first)
    assert output == "tea,oats", output
    # Every event is answered, a dropped one included, or typing would stay held.
    assert [call[2] for call in calls if call[0] == "window.draw"] == ["1", "2"]

    # The same number of rows, and another one in the place that was pressed.
    late = [click(1, TOP, step(1, 3, "button", key="bread"))]
    assert play(kscript, keyed, late)[0] == "milk,tea,oats"
    hit = [click(1, TOP, step(1, 3, "button", key="tea"))]
    assert play(kscript, keyed, hit)[0] == "milk,oats"

    # What the first press changed, the second one was not meant for.
    for source, kept in LATE:
        assert play(kscript, source, [click(n, TOP, step(0, 1, "button", "Pay")) for n in (1, 2)])[0] == kept, source

    name, pick = step(0, 5, "field", "Name"), step(3, 5, "select", "Pick")
    size = step(2, 5, "slider", "Size")
    output, calls = play(kscript, FORM, [
        {"n": 1, "kind": "change", "path": [TOP, name], "value": "Ann"},
        {"n": 2, "kind": "enter", "path": [TOP, name]},
        {"n": 3, "kind": "toggle", "path": [TOP, step(1, 5, "check", "On")], "on": True},
        None,
        {"n": 4, "kind": "slide", "path": [TOP, size], "number": 7.0},
        {"n": 5, "kind": "choose", "path": [TOP, pick], "value": "b"},
        {"n": 6, "kind": "tick", "path": [TOP, step(4, 5, "timer")]},
        # From an older drawing: another range, an option that is gone, another
        # field in the same place, and a list where the field is now.
        {"n": 7, "kind": "slide", "path": [TOP, size], "number": 70.0},
        {"n": 8, "kind": "choose", "path": [TOP, pick], "value": "c"},
        {"n": 9, "kind": "change", "path": [TOP, step(0, 5, "field", "Password")], "value": "hunter2"},
        {"n": 10, "kind": "change", "path": [TOP, step(0, 5, "area", "Name")], "value": "hunter2"},
    ])
    assert json.loads(output) == {"name": "", "on": True, "size": 7.0, "pick": "b", "ticks": 1, "sent": "Ann"}, output
    opened = json.loads(calls[0][1])
    assert calls[0][0] == "window.open" and opened["title"] == "Form" and "system" not in opened
    # An event deep inside a nested element changes only the state it belongs to.
    right = [TOP, step(1, 2, "box"), step(0, 1, "row")]
    add, name = step(0, 2, "button", "+"), step(1, 2, "field", "Name")
    output, _ = play(kscript, NESTED, [
        click(1, TOP, step(0, 2, "row"), add),
        click(2, *right, add),
        {"n": 3, "kind": "enter", "path": [*right, name]},
        {"n": 4, "kind": "change", "path": [*right, name], "value": "R"},
    ])
    assert json.loads(output) == {"left": {"count": 1, "name": ""}, "right": {"count": 0, "name": "R"}}, output

    # A failure closes the window it came from, so the next one can open.
    output, calls = play(kscript, FAILING, [click(1, step(0, 1, "button", "Go"))])
    assert output == "Broken,5", output
    assert [call[0] for call in calls] == ["window.open", "window.next", "window.close", "window.open", "window.next"]

    _, calls = play(kscript, FRAMED, [])
    opened = json.loads(calls[0][1])
    style = {k: v for k, v in opened.pop("root")["style"].items() if v is not None}
    assert style == {"size": 22.0, "weight": "bold"}, style
    assert opened == {"title": "Notes", "width": 480, "height": 200, "styles": {}, "minWidth": 300, "scheme": "dark",
                      "system": "gnome", "titlebar": "none", "resizable": False}, opened

    rules = "text.title { font-size: 22px; font-weight: bold; }\n" \
        "box.card, box.note { background: accent/10; }\nbox.card:hover { background: #b3261e; }"
    _, calls = play(kscript, STYLED.replace("RULES", rules), [])
    opened = json.loads(calls[0][1])
    given = {name: {k: v for k, v in style.items() if v is not None} for name, style in opened["styles"].items()}
    assert given == {
        "text.title": {"size": 22.0, "weight": "bold"},
        "box.card": {"background": "accent/10", "hover": {"background": "#b3261e"}},
        "box.note": {"background": "accent/10"},
    }, given
    assert opened["root"]["variant"] == "card" and opened["root"]["children"][0]["variant"] == "title"
    for rules in ("text { colr: red; }", "text { color: rde; }", "text { border-radius: big; }",
                  "text:hoover { color: red; }", "text { color: red;", "text { background: url(x); }",
                  "text { opacity: -; }", "color: red;", "button:hover:focus { color: red; }"):
        try:
            play(kscript, STYLED.replace("RULES", rules), [])
        except Failed as failed:
            assert failed.args[1] is False, "a window opened with a broken style"
        else:
            raise AssertionError(f"accepted {rules}")
    print("windows ok")


if __name__ == "__main__":
    main()
