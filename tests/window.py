#!/usr/bin/env python3
"""Drive kscript/desktop windows with a scripted window program.

The stand-in speaks the frames of a library's own program and plays events a
person could cause, late ones included. It needs no display. Each case runs with
the command and as a built program.

    python3 -B tests/window.py KSCRIPT            windows, files and programs
    python3 -B tests/window.py KSCRIPT SERVICES   a real database and HTTP client"""
import atexit
from functools import cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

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
        marked, n = n >> 31, n & 0x7fffffff
        fields.append("bytes:%%d" %% n if marked else data[4:4 + n].decode()); data = data[4 + n:]
    return fields
def write(code, *fields):
    data = b"".join(struct.pack("<I", len(f.encode())) + f.encode() for f in (code, *fields))
    sys.stdout.buffer.write(struct.pack("<I", len(data)) + data); sys.stdout.buffer.flush()
# As desktop/src/desk.rs has them: for each window whether ui.close was called.
windows, drawing = [], 0
while True:
    op, *fields = read()
    log.write(json.dumps([op, *fields]) + "\\n"); log.flush()
    if op == "window.next":
        event = events.pop(0) if events else {"n": 0, "kind": "closed"}
        if event["kind"] == "closed": windows.pop()
        write("", json.dumps(event))
    elif op == "window.view":
        drawing += 1
        write("", *(["closing"] if windows and windows[-1] else []))
    elif op == "window.end":
        drawing -= 1; write("")
    elif op == "window.open":
        # A title such as "refused with same-mod_n" is answered with that code.
        code = json.loads(fields[0])["title"].partition("refused with ")[2]
        if drawing or code: write("view" if drawing else code)
        else: windows.append(False); write("")
    elif op == "window.leave":
        if windows: windows[-1] = True
        write("" if windows else "closed")
    elif op == "window.draw":
        drawing = 0; write("limit" if len(fields[0]) > 500000 else "")
    elif op == "window.error":
        drawing = 0; windows[-1] = False; write("")
    elif op == "window.close":
        windows.pop(); write("")
    else: sys.exit()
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
    ui.timer(1s, fn() => put(now, ticks: now.ticks + 1)),
])
echo ui.window("Form", Form(), view)->toJson()
'''
# Two choices of one label, told apart by their place.
TWINS = '''import "kscript/desktop" as ui
fn view(pick: int): ui.Element => ui.column([
    ui.select("Owl", [ui.choice("Tawny", 1), ui.choice("Tawny", 2)], pick, fn(value) => value),
])
echo ui.window("Owls", 0, view)->toJson()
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
    'ui.timer(1s, fn() => "ticked")',
)]

FAILING = '''import "kscript/desktop" as ui
fn go(now: int): int {
    if now == 0 => throw Broken "no"
    return now
}
fn view(now: int): ui.Element => ui.button("Go", fn() => go(now))
echo ui.window("First", 0, view)
'''

# The first drawing has nothing to fall back to, and a view opens no window.
UNSHOWN = '''import "kscript/desktop" as ui
fn broken(now: int): ui.Element {
    if now == 0 => throw Broken "no"
    return ui.text("{now}")
}
fn nested(now: int): ui.Element => ui.text("{ui.window("Inner", 1, broken)}")
let first = ui.window("First", 0, broken) catch Broken => 7
let second = ui.window("Second", 1, nested) catch Desktop => 8
echo "{first},{second},{ui.window("Third", 9, broken)}"
'''

STACKED = '''import "kscript/desktop" as ui
fn name(now: string): ui.Element => ui.column([
    ui.title("Name {now}"),
    ui.field("Name", now, onLeave: fn(text) => text),
    ui.button("Done", fn() => ui.close("{now}!")),
])
fn names(now: list<string>): ui.Element => ui.column([
    ui.text(now->join(",")),
    ui.button("Add", fn() => now->push(ui.window("New name", "", name))),
    ui.button("Clear", fn() => ui.confirm("Remove all?", yes: "Remove") ? now->slice(0, 0) : now),
    ui.button("Quit", fn() => ui.close(now)),
])
let start: list<string> = []
echo ui.window("Names", start, names)->join(",")
'''

SAID = '''import "kscript/desktop" as ui
ui.alert("Saved")
echo ui.confirm("Sure?")
'''

MORE = '''import "kscript/desktop" as ui
struct More { size: float = 5, whole: int = 2, pick: int = 1, text: string = "", hits: int = 0 }
fn view(now: More): ui.Element => ui.column([
    ui.number("Size", now.size, fn(n) => now->set("size", n), min: 0, max: 10, step: 0.5),
    ui.number("Whole", now.whole, fn(n: int) => now->set("whole", n), min: 0, max: 10),
    ui.select("Pick", [ui.choice("One", 1), ui.choice("Two", 2)], now.pick, fn(n) => now->set("pick", n)),
    ui.area("Text", now.text, onLeave: fn(text) => now->set("text", text)),
    ui.box(ui.text("Card"), onClick: fn() => now->set("hits", now.hits + 1)),
    ui.tip(ui.text("Hover"), "More"),
], align: "stretch", scroll)
echo ui.window("More", More(), view)->toJson()
'''

# Lists in the rows of a list, which gets a new key now and then.
LISTS = '''import "kscript/desktop" as ui
fn deep(name: string): ui.Element => ui.column([ui.list(1000, fn(at) => ui.text("{at}"))], key: name)
fn view(n: int): ui.Element => ui.column([
    ui.button("Next", fn() => n + 1),
    ui.column([ui.list(2, fn(at) => deep(["a", "b"][at]), key: "n{n}")], scroll),
    ui.button("Back", fn() => 0),
])
echo ui.window("Lists", 0, view)
'''

LIST = '''import "kscript/desktop" as ui
fn view(now: int): ui.Element => ui.column([
    ui.text("{now}"),
    ui.column([ui.nest(ui.list(100000, fn(at) => ui.button("Row {at}", fn() => at)), fn(at) => at)], scroll),
])
echo ui.window("Long", -1, view)
'''

LARGE = '''import "kscript/desktop" as ui
fn view(now: int): ui.Element => ui.column([ui.text("x"->repeat(now)), ui.button("More", fn() => now + 600000)])
echo ui.window("Large", 1, view)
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

MENUS = '''import "kscript/desktop" as ui
fn part(now: int): ui.Element => ui.column([
    ui.menu("Edit", [ui.item("Clear", fn() => 0, keys: "mod+backspace", disabled: now == 0)]),
])
fn view(now: int): ui.Element => ui.column([
    ui.menu("Counter", [
        ui.item("Add one", fn() => now + 1, keys: "mod+n"),
        ui.line(),
        ui.menu("More", [ui.item("Add ten", fn() => now + 10), ui.item("Close", fn() => ui.close(now))]),
    ], app),
    ui.nest(part(now), fn(next) => next * 100),
    ui.text("{now}"),
])
echo ui.window("Menus", 1, view)
'''

REFUSED = '''import "kscript/desktop" as ui
fn said(code: string): string {
    try { ui.window("refused with {code}", 0, fn(now) => ui.text("")) } catch Desktop as error { return error.message }
    return ""
}
for code in ["same-mod_n", "keys-mod_shift_q", "edits-mod_c", "colour-red-ish"] { echo said(code) }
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
echo ui.window("Notes", 0, view, height: 200, frame: {minWidth: 300, scheme: "dark", system: "gnome", titlebar: "border", taskbar: false, resizable: false, icon: "abc"->toBytes()})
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


def play(kscript, source, events, packages=None, prepare=lambda folder: ()):
    """Run an application against the stand-in. Returns its output and the calls.

    `packages` has what the application imports beside its window, with what it
    grants them. `prepare` makes the files for one run and gives its arguments."""
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder).resolve()
        dependencies = {}
        for name, grants in {"desktop": {}, **(packages or {})}.items():
            shutil.copytree(ROOT / f"libraries/kscript-{name}", folder / f"kscript-{name}")
            dependencies[f"kscript/{name}"] = {"path": f"kscript-{name}", **grants}
        (folder / "kscript.json").write_text(json.dumps({
            "schemaVersion": 1, "main": "main.kscript", "dependencies": dependencies}))
        (folder / "main.kscript").write_text(source)
        fake, app = program(), folder / "app"
        log, seen = fake.with_name("calls"), []
        for command in (["lock", "main.kscript"], ["build", "main.kscript", "--out", str(app), "--fast"]):
            done = subprocess.run([kscript, *command], cwd=folder, capture_output=True, text=True, timeout=60)
            if done.returncode:
                raise Failed(done.stdout + done.stderr, False)
        for start in ([kscript, "main.kscript"], [app]):
            log.unlink(missing_ok=True)
            fake.with_name("events").write_text(json.dumps(events))
            args = ["--service", f"desktop={fake}", *prepare(folder)]
            done = subprocess.run([*start, *args], cwd=folder, capture_output=True, text=True, timeout=30)
            if done.returncode:
                raise Failed(done.stdout + done.stderr, log.exists())
            seen.append((done.stdout.removesuffix("\n"), [json.loads(line) for line in log.read_text().splitlines()], done.stderr))
        # A built program has the code of a failure, and not the help for it.
        same = [(each[0], [call for call in each[1] if call[0] != "window.error"], ops(each[1])) for each in seen]
        assert same[0] == same[1], seen
        return seen[0]


def opening(calls):
    """The first window that was opened."""
    return next(json.loads(call[1]) for call in calls if call[0] == "window.open")


def drawn(calls, at=-1):
    """What one of the drawings held, the opening ones not counted."""
    return json.loads([call for call in calls if call[0] == "window.draw"][at][1])


def ops(calls):
    """What was asked for, without the marks around each drawing."""
    return [call[0].removeprefix("window.") for call in calls if call[0] not in ("window.view", "window.end")]


SAVES = '''import "kscript/desktop" as ui
import "kscript/io" as io
import "kscript/process" as process
struct Note { text: string = "", said: string = "" }
fn save(now: Note): Note {
    io.replaceText("note.txt", now.text)
    return now->set("said", "Saved {io.readText("note.txt").length}")
}
fn view(now: Note): ui.Element => ui.column([
    ui.area("Note", now.text, onLeave: fn(text) => now->set("text", text)),
    ui.button("Save", fn() => save(now)),
    ui.button("Report", fn() => now->set("said", process.run(args: ["a b"]).output)),
    ui.text(now.said),
])
echo ui.window("Note", Note(text: io.readText("note.txt")), view).said
'''


def saves(kscript):
    """A button saves a file and runs a program, with the rights of the run."""
    def on(n, kind, at, name, label, **more):
        return {"n": n, "kind": kind, "path": [step(0, 1, "column"), step(at, 4, name, label)], **more}
    write = [on(1, "leave", 0, "area", "Note", value="Hello"), on(2, "click", 1, "button", "Save")]
    report = on(3, "click", 2, "button", "Report")
    packages = {"io": {}, "process": {}}

    def prepare(folder, edit=True, run=True):
        notes = folder / "notes"
        notes.mkdir(exist_ok=True)
        (notes / "note.txt").write_text("old")
        tool = folder / "tool"
        tool.write_text(f"#!{sys.executable}\nimport sys\nprint('got', *sys.argv[1:], end='')\n")
        tool.chmod(0o700)
        # macOS looks at a new program before it lets it start.
        subprocess.run([tool], check=True, capture_output=True, timeout=60)
        return ["--read", "notes", *(["--edit", "notes"] if edit else []), *(["--exec", str(tool)] if run else [])]

    output, calls, _ = play(kscript, SAVES, [*write, report], packages, prepare)
    assert output == "got a b", output
    assert drawn(calls, 1)["children"][3]["text"] == "Saved 5"
    # Without the right the window says so, and goes on.
    output, calls, _ = play(kscript, SAVES, [*write, report], packages, lambda folder: prepare(folder, edit=False))
    assert output == "got a b" and ops(calls).count("error") == 1, calls
    output, calls, _ = play(kscript, SAVES, [*write, report], packages, lambda folder: prepare(folder, run=False))
    assert output == "Saved 5" and ops(calls).count("error") == 1, calls


DATA = '''import "kscript/desktop" as ui
import "kscript/orm" as model
import "kscript/sql" as sql
import "kscript/client" as client

model Book { id: int, title: string }

fn add(titles: list<string>): list<string> {
    Book->create({id: titles.length + 1, title: ORIGIN})
    return Book->rows(20)->map(fn(book) => book.title)
}
fn view(titles: list<string>): ui.Element => ui.column([
    ui.text(titles->join(",")),
    ui.button("Add", fn() => add(titles)),
    ui.button("Fetch", fn() => titles->push(client.get("ORIGIN/news").body)),
])
let books = "CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT NOT NULL)"
sql.migrate([sql.migration(1, [books], ["DROP TABLE books"])])
let none: list<string> = []
echo ui.window("Books", none, view)->join(",")
'''


def data(kscript, service):
    """A database and an HTTP client beside the window program."""
    class News(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "4")
            self.end_headers()
            self.wfile.write(b"news")

        def log_message(self, *_):
            pass

    def on(n, at, label):
        return {"n": n, "kind": "click", "path": [step(0, 1, "column"), step(at, 3, "button", label)]}
    with ThreadingHTTPServer(("127.0.0.1", 0), News) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"

        def prepare(folder):
            here = folder / "provider"
            here.mkdir(exist_ok=True)
            config = here / "kscript-services.json"
            books = folder / "books.db"
            books.unlink(missing_ok=True)
            config.write_text(json.dumps({"database": str(books), "origins": [origin]}))
            config.chmod(0o600)
            provider = here / service.name
            if not provider.exists():
                shutil.copy2(service, provider)
                # As with the stand-in: the first start can take long.
                subprocess.run([provider], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            return ["--service", str(provider)]
        granted = {"service": True}
        packages = {"service": {}, "http": {}, "sql": granted, "orm": granted, "client": granted}
        source = DATA.replace("title: ORIGIN", 'title: "Emma"').replace("ORIGIN", origin)
        output, calls, _ = play(kscript, source, [on(1, 1, "Add"), on(2, 1, "Add"), on(3, 2, "Fetch")], packages, prepare)
        server.shutdown()
    assert output == "Emma,Emma,news" and "error" not in ops(calls), (output, calls)


def main():
    if os.name != "posix":
        print("::warning title=Skipped test::windows skipped: the stand-in is a script with a #! line")
        return
    kscript = str(Path(sys.argv[1]).resolve())
    if len(sys.argv) > 2:
        data(kscript, Path(sys.argv[2]).resolve())
        print("windows with a database and an HTTP client ok")
        return
    saves(kscript)
    keyed = ROWS.replace("KEY", ", key: name")

    # Two quick presses on the first row. The second one was made before the
    # person saw the list without "milk", so it must not delete "tea".
    first = [click(n, TOP, step(0, 3, "button", "Delete")) for n in (1, 2)]
    output, calls, _ = play(kscript, ROWS.replace("KEY", ""), first)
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
    output, calls, _ = play(kscript, FORM, [
        {"n": 1, "kind": "change", "path": [TOP, name], "value": "Ann"},
        {"n": 2, "kind": "enter", "path": [TOP, name]},
        {"n": 3, "kind": "toggle", "path": [TOP, step(1, 5, "check", "On")], "on": True},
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
    opened = opening(calls)
    assert opened["title"] == "Form" and "system" not in opened
    owl = [TOP, step(0, 1, "select", "Owl")]
    for more, chosen in (({"at": 1}, "2"), ({"at": 0}, "1"), ({}, "1"), ({"at": 7}, "1"), ({"at": -1}, "1")):
        output = play(kscript, TWINS, [{"n": 1, "kind": "choose", "path": owl, "value": "Tawny", **more}])[0]
        assert output == chosen, (more, output)
    # An event deep inside a nested element changes only the state it belongs to.
    right = [TOP, step(1, 2, "box"), step(0, 1, "row")]
    add, name = step(0, 2, "button", "+"), step(1, 2, "field", "Name")
    output, _, _ = play(kscript, NESTED, [
        click(1, TOP, step(0, 2, "row"), add),
        click(2, *right, add),
        {"n": 3, "kind": "enter", "path": [*right, name]},
        {"n": 4, "kind": "change", "path": [*right, name], "value": "R"},
    ])
    assert json.loads(output) == {"left": {"count": 1, "name": ""}, "right": {"count": 0, "name": "R"}}, output

    # A failure is shown in the window, which keeps its state and goes on.
    go = step(0, 1, "button", "Go")
    output, calls, said = play(kscript, FAILING, [click(1, go), click(2, go)])
    assert output == "0" and ops(calls) == ["open", "next", "error", "next", "error", "next"], calls
    shown = [call for call in calls if call[0] == "window.error"][0]
    assert shown[1:] == ["no", "1"] and "main.kscript:3" in said, (shown, said)
    output, calls, _ = play(kscript, UNSHOWN, [])
    assert output == "7,8,9" and ops(calls) == ["open", "open", "next"], calls

    # A second window over the first one, a question, and ways to close.
    def on(n, label, at, of=4, kind="click", **more):
        return {"n": n, "kind": kind, "path": [TOP, step(at, of, "field" if kind == "leave" else "button", label)], **more}
    output, calls, _ = play(kscript, STACKED, [
        on(1, "Add", 1), on(1, "Name", 1, 3, "leave", value="  Ann "), on(2, "Done", 2, 3),
        on(2, "Add", 1), on(1, "Name", 1, 3, "leave", value="Bo"), {"n": 0, "kind": "closed"},
        on(3, "Clear", 2), {"n": 0, "kind": "closed"},
        on(4, "Quit", 3),
    ])
    assert output == "Ann!,Bo", output
    assert ops(calls) == ["open", "next"] + ["open", "next", "draw", "next", "leave", "close", "draw", "next"] \
        + ["open", "next", "draw", "next", "draw", "next"] + ["open", "next", "draw", "next"] + ["leave", "close"], ops(calls)
    title = next(node for node in drawn(calls, 0)["children"] if node["kind"] == "title")
    assert title["text"] == "Name Ann"
    remove = {"n": 1, "kind": "click", "path": [TOP, step(1, 2, "row"), step(1, 2, "button", "Remove")]}
    output, _, _ = play(kscript, STACKED, [on(1, "Add", 1), {"n": 0, "kind": "closed"}, on(2, "Clear", 2), remove])
    assert output == "", output
    yes = {"n": 1, "kind": "click", "path": [TOP, step(1, 2, "row"), step(1, 2, "button", "Yes")]}
    output, calls, _ = play(kscript, SAID, [{"n": 0, "kind": "closed"}, yes])
    assert output == "true" and ops(calls) == ["open", "next", "open", "next", "leave", "close"], calls

    # An item answers like a button, also inside another menu or component.
    menu = [TOP, step(0, 3, "menu", "Counter")]
    more = [*menu, step(2, 3, "menu", "More")]
    clear = [TOP, step(1, 3, "column"), step(0, 1, "menu", "Edit"), step(0, 1, "item", "Clear")]
    output, calls, _ = play(kscript, MENUS, [
        click(1, *menu, step(0, 3, "item", "Add one")), click(2, *more, step(0, 2, "item", "Add ten")),
        click(3, *clear), click(4, *clear), click(5, *menu, step(0, 3, "item", "Add one")),
        click(6, *more, step(1, 2, "item", "Close")),
    ])
    assert output == "1" and ops(calls)[-1] == "close", (output, calls)
    first = opening(calls)["root"]["children"][0]
    assert first["app"] and [each["kind"] for each in first["children"]] == ["item", "line", "menu"], first
    assert first["children"][0]["keys"] == "mod+n"
    # What a refusal is about reaches the person.
    said = play(kscript, REFUSED, [])[0].splitlines()
    assert len(said) == 4, said
    for text, about in zip(said, ("mod+n", "mod+shift+q", "mod+c", "red-ish")):
        assert about in text and "Desktop" not in text, said

    # Values that are checked on the way in.
    def of(at, kind, label=""):
        return [TOP, step(at, 6, kind, label)]
    size, whole = of(0, "number", "Size"), of(1, "number", "Whole")
    output, calls, _ = play(kscript, MORE, [
        {"n": 1, "kind": "number", "path": size, "number": 7.5}, {"n": 2, "kind": "number", "path": size, "number": 11.0},
        {"n": 3, "kind": "number", "path": whole, "number": 4.0}, {"n": 4, "kind": "number", "path": whole, "number": 4.5},
        {"n": 5, "kind": "choose", "path": of(2, "select", "Pick"), "value": "Two"},
        {"n": 6, "kind": "leave", "path": of(3, "area", "Text"), "value": " a b\n"},
        {"n": 7, "kind": "click", "path": of(4, "box")},
    ])
    assert json.loads(output) == {"size": 7.5, "whole": 4, "pick": 2, "text": "a b", "hits": 1}, output
    root = opening(calls)["root"]
    assert root["align"] == "stretch" and root["scroll"] and root["children"][5]["tooltip"] == "More"
    assert [node.get("live") for node in root["children"]][3] is False and root["children"][4]["clicks"]

    # Only the rows near the screen are made, and a press finds its own row.
    lines = [TOP, step(1, 2, "column"), step(0, 1, "list")]
    row = lambda at: [*lines, step(at, 100000, "button", f"Row {at}")]
    output, calls, _ = play(kscript, LIST, [
        {"n": 1, "kind": "seen", "path": lines, "first": 500, "last": 509},
        {"n": 2, "kind": "click", "path": row(507)},
        {"n": 3, "kind": "seen", "path": lines, "first": 99995, "last": 99999},
        # From before the list moved on.
        {"n": 4, "kind": "click", "path": row(508)},
    ])
    assert output == "507", output
    rows = [drawn(calls, at)["children"][1]["children"][0] for at in range(4)]
    assert [(each["from"], len(each["children"])) for each in rows] == [(490, 30), (490, 30), (99990, 10), (99990, 10)]

    # A list inside a row with a key follows the person too.
    inner = [TOP, step(1, 3, "column"), step(0, 1, "list", key="n0"), step(1, 2, "column", key="b"), step(0, 1, "list")]
    outer = lambda key: [TOP, step(1, 3, "column"), step(0, 1, "list", key=key)]
    other = lambda n, at, label: {"n": n, "kind": "click", "path": [TOP, step(at, 3, "button", label)]}
    _, calls, _ = play(kscript, LISTS, [
        {"n": 1, "kind": "seen", "path": inner, "first": 500, "last": 509},
        # Another list takes its place. What was seen of the first one is not
        # kept for ever, so that one starts at its top when it is back.
        other(2, 0, "Next"), {"n": 3, "kind": "seen", "path": outer("n1"), "first": 0, "last": 1}, other(4, 2, "Back"),
    ])
    rows = lambda at: drawn(calls, at)["children"][1]["children"][0]["children"][1]["children"][0]["from"]
    assert [rows(at) for at in range(4)] == [490, 0, 0, 0], calls

    # Too much for one window ends neither the window nor the script.
    more = {"kind": "click", "path": [TOP, step(1, 2, "button", "More")]}
    output, calls, _ = play(kscript, LARGE, [more | {"n": 1}, more | {"n": 2}])
    assert output == "1" and ops(calls)[-2:] == ["error", "next"], calls

    _, calls, _ = play(kscript, FRAMED, [])
    opened = opening(calls)
    style = {k: v for k, v in opened.pop("root")["style"].items() if v is not None}
    assert style == {"size": 22.0, "weight": "bold"}, style
    assert opened == {"title": "Notes", "width": 480, "height": 200, "styles": {}, "minWidth": 300, "scheme": "dark",
                      "system": "gnome", "titlebar": "border", "taskbar": False, "resizable": False}, opened
    assert next(call for call in calls if call[0] == "window.open")[2] == "bytes:3"

    rules = "text.title { font-size: 22px; font-weight: bold; }\n" \
        "box.card, box.note { background: accent/10; }\nbox.card:hover { background: #b3261e; }"
    _, calls, _ = play(kscript, STYLED.replace("RULES", rules), [])
    opened = opening(calls)
    given = {name: {k: v for k, v in style.items() if v is not None} for name, style in opened["styles"].items()}
    assert given == {
        "text.title": {"size": 22.0, "weight": "bold"},
        "box.card": {"background": "accent/10", "hover": {"background": "#b3261e"}},
        "box.note": {"background": "accent/10"},
    }, given
    assert opened["root"]["variant"] == "card" and opened["root"]["children"][0]["variant"] == "title"
    for rules in ("text { colr: red; }", "text { color: RED; }", "text { text-align: middle; }", "text { border-radius: big; }",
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
