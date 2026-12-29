#!/usr/bin/env python3
"""Play the samples of examples/desktop, and what `kscript make` writes for windows.

    python3 -B tests/desktop_samples.py KSCRIPT                  with a stand-in for the window program
    python3 -B tests/desktop_samples.py KSCRIPT WINDOW_PROGRAM   with real windows, for some seconds"""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from window import drawn, opening, ops, program, step
from window_program import SOURCE

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import programs

ROOT = Path(__file__).resolve().parents[1]


def stage(folder):
    """The samples with their packages beside them, as their README says."""
    app = shutil.copytree(ROOT / "examples/desktop", folder / "app")
    for entry in json.loads((app / "kscript.json").read_text())["dependencies"].values():
        shutil.copytree(ROOT / "libraries" / entry["path"], app / entry["path"])
    return app


def run(kscript, cwd, *args):
    done = subprocess.run([kscript, *args], cwd=cwd, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, (args, done.stdout, done.stderr)
    return done.stdout


def play(kscript, app, name, events):
    """What the stand-in was asked, in a run with these events."""
    fake = program()
    log = fake.with_name("calls")
    log.unlink(missing_ok=True)
    fake.with_name("events").write_text(json.dumps(events))
    output = run(kscript, app, name, "--service", f"desktop={fake}")
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert "error" not in ops(calls), calls
    return output, calls


def find(tree, kind, label, at=0):
    """The way to an element in a drawing, as an event names it."""
    own = step(at, 1, tree["kind"], tree.get("text", ""), tree.get("key"))
    if tree["kind"] == kind and label in (tree.get("text"), tree.get("key")):
        return [own]
    children = tree.get("children") or []
    for place, child in enumerate(children):
        way = find(child, kind, label, place)
        if way:
            way[0]["of"] = len(children)
            return [own, *way]
    return None


def texts(tree):
    own = [tree["text"]] if tree["kind"] == "text" else []
    return own + [text for child in tree.get("children") or [] for text in texts(child)]


def session(kscript, app, name):
    """Plays (kind, element, label, more) in the window of a sample."""
    root = opening(play(kscript, app, name, [])[1])["root"]

    def act(*actions):
        events = []
        for n, (kind, element, label, *more) in enumerate(actions, 1):
            way = find(root, element, label)
            assert way, (element, label)
            events.append({"n": n, "kind": kind, "path": way, **(more[0] if more else {})})
        output, calls = play(kscript, app, name, events)
        # Each of them was meant for what is there, so each draws.
        assert len([call for call in calls if call[0] == "window.draw"]) == len(events), calls
        return output, drawn(calls) if events else root
    return act


def samples(kscript, app):
    for name in ("counter", "recipes", "life"):
        run(kscript, app, "lock", f"{name}.kscript")
        run(kscript, app, "check", f"{name}.kscript", "--locked")
    act = session(kscript, app, "counter.kscript")
    # The menu and the button do the same. The label of the button stays.
    output, last = act(("click", "button", "Click me"), ("click", "item", "Add one"))
    assert output.strip() == "2" and any("2" in text for text in texts(last)), (output, last)

    act = session(kscript, app, "recipes.kscript")
    before = texts(act()[1])
    after = texts(act(("click", "button", "Method"))[1])
    # The steps of the first card, and nothing of the second.
    assert len(after) == len(before) + 3 and after[-2:] == before[-2:], (before, after)

    act = session(kscript, app, "life.kscript")

    def figures(tree):
        shown = texts(tree)[-10:]
        return dict(zip(shown[::2], shown[1::2]))

    first = figures(act()[1])
    alive = lambda numbers: int(numbers["ALIVE"].split()[0])
    assert first["GENERATION"] == "0" and alive(first) == 36, first
    # A gun fires a glider of five cells in 30 generations.
    fifty = ("click", "button", "+50")
    pattern = lambda name: ("choose", "select", "Pattern", {"value": name})
    ten = ("click", "button", "+10")
    assert alive(figures(act(ten, ten, ten)[1])) == 41
    pulsar = figures(act(pattern("Pulsar"), ten)[1])
    assert alive(pulsar) == 56 and "3" in pulsar["STATUS"] and pulsar["GENERATION"] == "10", pulsar
    glider = figures(act(pattern("Glider"), fifty)[1])
    assert alive(glider) == 5 and glider["BORN"] == glider["DIED"] == "100", glider
    blinker = figures(act(pattern("Blinker"), ("click", "button", "Step"))[1])
    assert (blinker["BORN"], blinker["DIED"], alive(blinker)) == ("2", "2", 3), blinker
    # A click draws a cell. With walls and nothing alive, nothing goes on.
    cell = ("click", "box", "0")
    clear = ("click", "button", "Clear")
    drawing = figures(act(clear, cell)[1])
    assert alive(drawing) == 1, drawing
    gone = figures(act(clear, cell, fifty)[1])
    assert alive(gone) == 0 and gone["GENERATION"] == "1", gone
    soup = figures(act(("slide", "slider", "Soup", {"number": 80.0}), ("click", "button", "Random soup"))[1])
    assert 670 < alive(soup) < 860, soup
    # The keys of the menu play it, and its clock ticks.
    output, last = act(("click", "item", "play"), ("tick", "timer", ""), ("tick", "timer", ""))
    assert figures(last)["GENERATION"] == "2", last


def made(kscript, folder, window):
    """`kscript make`, with the packages of this checkout as its catalogue."""
    def catalogued(*args, cwd):
        # KSCRIPT_CATALOG names them.
        return json.loads(run(kscript, cwd, *args, "--json"))["result"]

    catalogued("make", "app", "my-notes", "--desktop", cwd=folder)
    app = folder / "my-notes"
    flags = ["--service", f"desktop={program()}"]
    run(kscript, app, "check", "main.kscript", "--locked")
    act = session(kscript, app, "main.kscript")
    assert any("1" in text for text in texts(act(("click", "button", "Click me"))[1]))
    if window:
        built = catalogued("build", "--app", "--service", f"desktop={window}", cwd=app)
        assert Path(built["apps"][0]["path"]).stem == "My notes", built
    for name in ("component", "html", "http", "query", "router", "view", "web"):
        shutil.copytree(ROOT / f"libraries/kscript-{name}", app / f"libraries/kscript-{name}")
    manifest = json.loads((app / "kscript.json").read_text())
    for name in ("component", "html", "http", "query", "router", "view", "web"):
        manifest["dependencies"][f"kscript/{name}"] = {"path": f"libraries/kscript-{name}"}
    (app / "kscript.json").write_text(json.dumps(manifest))
    assert "missing" not in catalogued("make", "window", "Notes", cwd=app)
    run(kscript, app, "lock", "windows/notes.kscript")
    run(kscript, app, "windows/notes.kscript", *flags)
    catalogued("make", "component", "NoteCard", "--for", "window", cwd=app)
    (app / "card.kscript").write_text('''import "kscript/desktop" as ui
import "./_components/note-card.kscript" as cards
let card: cards.NoteCard = {title: "Tea", open: false}
echo ui.window("Card", card, cards.NoteCard.ui).open
''')
    run(kscript, app, "lock", "card.kscript")
    output, _ = session(kscript, app, "card.kscript")(("click", "button", "Show more"))
    assert output.strip() == "true", output


def released(kscript, folder, app, window):
    """A rehearsal of a release: the command finds the window program by itself.
    Its download is the one step left out, so the file is put where it would go."""
    catalogue, native = folder / "release", folder / "native"
    catalogue.mkdir()
    native.mkdir()
    data = Path(os.environ["KSCRIPT_CATALOG"]).read_bytes()
    (catalogue / programs.CATALOG).write_bytes(data)
    (catalogue / "SHA256SUMS").write_text(f"{sha256(data).hexdigest()}  {programs.CATALOG}\n")
    here = f"{'macos' if sys.platform == 'darwin' else 'linux'}-{'arm64' if os.uname().machine in ('arm64', 'aarch64') else 'x64'}"
    for name in programs.NAMES:
        for system in programs.SYSTEMS:
            file = native / (f"kscript-{name}-{system}" + (".exe" if "windows" in system else ""))
            file.write_bytes(programs.HEAD[system.split("-")[0]] + b"stands in")
    shutil.copy(window, native / f"kscript-desktop-{here}")
    programs.add(catalogue, native, "catalog/1.1")
    home = folder / "home"
    entry = json.loads((catalogue / programs.CATALOG).read_bytes())["programs"]["desktop"][here]
    place = home / "programs" / entry["sha256"]
    place.mkdir(parents=True)
    for part in (home, home / "programs", place):
        part.chmod(0o700)
    shutil.copy(window, place / "KScript")
    (place / "KScript").chmod(0o700)
    env = os.environ | {"KSCRIPT_CATALOG": str(catalogue / programs.CATALOG), "KSCRIPT_HOME": str(home)}
    (app / "real.kscript").write_text(SOURCE)
    for args in (["lock", "real.kscript"], ["real.kscript"], ["build", "real.kscript", "--app"]):
        done = subprocess.run([kscript, *args], cwd=app, env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, (args, done)
        if args == ["real.kscript"]:
            assert done.stdout.split() == ["7,30", "30"], done


def real(kscript, app, window):
    """Each sample opens and stays open until somebody closes it."""
    for name in ("counter", "recipes", "life"):
        run(kscript, app, "lock", f"{name}.kscript")
        child = subprocess.Popen([kscript, f"{name}.kscript", "--service", f"desktop={window}"], cwd=app,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(4)
            assert child.poll() is None, (name, child.communicate())
        finally:
            child.kill()
            said = child.communicate()
        assert not said[1], (name, said)


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    window = str(Path(sys.argv[2]).resolve()) if len(sys.argv) > 2 else None
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder).resolve()
        app = stage(folder)
        if window:
            real(kscript, app, window)
            print("desktop samples open")
        if os.name != "posix":
            print("::warning title=Skipped test::the rest skipped: the stand-in is a script with a #! line")
            return
        samples(kscript, app)
        print("desktop samples ok")
        if "KSCRIPT_CATALOG" in os.environ:
            made(kscript, folder, window)
            print("kscript make for windows ok")
            if window:
                released(kscript, folder, app, window)
                print("a release with the window program ok")


if __name__ == "__main__":
    main()
