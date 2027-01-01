"""Run with python3 -B tests/terminal.py /path/to/kscript."""

import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import time

PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-terminal"
IMPORT = 'import "kscript/terminal" as terminal\n'
TYPES = """type Age with [int] { min: 18, max: 120 }
struct Trip { days: int with { min: 1 }, to: string }
"""
KEPT = "\t\n"
CONTROLS = [chr(code) for code in (*range(0x20), *range(0x7F, 0xA0)) if chr(code) not in KEPT]
# Marks that turn the direction of text.
CONTROLS += [chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))]
SHOW = """
let data = "DATA"
let parts: list<terminal.Text> = [
    terminal.text(data),
    terminal.style(data, colour: "red", background: "blue", bold, dim, italic, underline),
    terminal.row([terminal.text("a"), terminal.text("b")], gap: data),
    terminal.lines([terminal.style(data, bold), terminal.text("b")]),
]
echo parts->map(fn(part) => {shown: part.shown, plain: part.plain})->toJson()
"""
FORGED = [
    'let raw: any = {shown: "x", plain: "x"}\nlet text: terminal.Text = raw\necho text.shown',
    'let text: terminal.Text = {shown: "x", plain: "x"}',
    'let text = terminal.Text(shown: "x", plain: "x")',
    'let text = terminal.text("a")->merge({shown: "x"})\nterminal.print(text)',
    'terminal.print("x")',
]


def project(app, source):
    shutil.copytree(PACKAGE, app / PACKAGE.name)
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/terminal": {"path": PACKAGE.name}}}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    (app / "main.kscript").write_text(IMPORT + source, encoding="utf-8")


def run(kscript, source):
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, source)
        for command in ("lock", "run"):
            done = subprocess.run([kscript, command, "main.kscript"], cwd=app, capture_output=True, text=True, timeout=30)
            if done.returncode:
                return None, json.loads(done.stdout)["diagnostics"][0]["code"]
        return json.loads(done.stdout)["result"]["output"], None


def commands(kscript, app):
    """The script on the VM and as a program of its own."""
    subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True, timeout=30)
    program = app / ("app" + (".exe" if os.name == "nt" else ""))
    subprocess.run([kscript, "build", "main.kscript", "--out", program], cwd=app, check=True, capture_output=True, timeout=300)
    return [[kscript, "main.kscript"], [str(program)]]


# A call, what is typed or piped, and what the script gets.
ANSWERS = [
    ('ask("Q")', "  Joan  \n", "Joan"),
    ('ask("Q")', "\n", ""),
    ('ask("Q", default: "Ada")', "\n", "Ada"),
    ('ask("Q", default: "Ada")', "", "Ada"),
    ('ask("Q", min: 3)', "\nab\nabc\n", "abc"),
    ('ask("Q")', "", None),
    ('askInt("Q")', "x\n1.5\n99999999999999999999\n-\n1e3\n-42\n", -42),
    ('askInt("Q", min: 2, max: 5)', "1\n6\n5\n", 5),
    ('askInt("Q", default: 7)', "\n", 7),
    ('askInt("Q", min: 0)', "-1\n", None),
    ('askInt("Q")', "x\n" * 100 + "1\n", None),
    ('askNumber("Q", max: 3.0)', "9\ninf\n1e999\n99999999999999999999\n1.2.3\n.\n2.5\n", 2.5),
    ('askNumber("Q", default: 0.5)', "-3\n", -3.0),
    ('askEmail("Q")', "nobody\njoan@example.com\n", "joan@example.com"),
    ('confirm("Q")', "\nmaybe\nYes\n", True),
    ('confirm("Q")', "N\n", False),
    ('confirm("Q", default: true)', "\n", True),
    ('choose("Q", ["small", "large"])', "3\nmedium\n2\n", "large"),
    ('choose("Q", ["small", "large"])', "SMALL\n", "small"),
    ('choose("Q", ["small", "large"], default: "large")', "\n", "large"),
    ('choose("Q", [])', "1\n", None),
    ('chooseMany("Q", ["a", "b", "c"])', "4\n3, 1,3\n", ["a", "c"]),
    ('chooseMany("Q", ["a", "b", "c"])', "\n", []),
    ('chooseMany("Q", ["a", "b", "c"], min: 2)', "\n1\n1,b\n", ["a", "b"]),
    ('chooseMany("Q", ["a", "b", "c"], default: ["b"])', "\n", ["b"]),
    ('password("Q")->reveal()', "\n pw \n", " pw "),
    ('password("Q")', "", None),
    ('askAs("Q", fn(typed): Age => typed->toInt())', "ten\n12\n\n21\n", 21),
    ('askAs("Q", fn(typed): Age => typed->toInt(), default: 30)', "12\n\n", 30),
    ('askAs("Q", fn(typed): Age => typed->toInt(), default: 30)', "", 30),
    ('askAs("Q", fn(typed): Age => typed->toInt())', "12\n" * 100 + "21\n", None),
    ('askAs("Q", fn(typed): Age => typed->toInt())', "12\n", None),
    ('askAs("Q", fn(typed): email => typed, default: "me@example.com")', "nobody\njoan@example.com\n", "joan@example.com"),
    ('askAs("Q", fn(typed): Trip => {days: typed->before(" ")->toInt(), to: typed->after(" ")})', "x Rome\n0 Rome\n3 Rome\n", {"days": 3, "to": "Rome"}),
    ('askAs("Q", fn(typed): string => typed == "" ? throw Validation "Say more" : typed)', "\n  a \n", "a"),
    ('askInt("Q", min: 1, again: "AGAIN")', "0\n1\n", 1),
    ('askNumber("Q", again: "AGAIN")', "x\n1.5\n", 1.5),
    ('askEmail("Q", again: "AGAIN")', "x\na@example.com\n", "a@example.com"),
    ('confirm("Q", again: "AGAIN")', "x\ny\n", True),
    ('askAs("Q", fn(typed): Age => typed->toInt(), again: "AGAIN")', "SECRET\n12\n18\n", 18),
]


def piped(kscript):
    """What a pipe gets of a progress bar and of clear."""
    source = (
        'terminal.clear()\n'
        'for done in 0..=3 { terminal.progress(done: done, total: 3, label: "Importing") }\n'
        'terminal.progress(done: 2, total: 2)\n'
    )
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, source)
        for command in commands(kscript, app):
            done = subprocess.run(command, cwd=app, capture_output=True, text=True, timeout=30)
            assert done.returncode == 0, done
            assert done.stdout == "Importing (3) DONE\n(2) DONE\n", done


def answers(kscript):
    rows = "\n".join(
        f'    if number == {index} {{ return {{answer: terminal.{call}}} }}' for index, (call, _, _) in enumerate(ANSWERS)
    )
    source = (
        f"{TYPES}fn asked(number: int): any {{\n{rows}\n    return null\n}}\n"
        'let result = asked(terminal.askInt("Which?")) catch NoAnswer => {question: err.question}\n'
        "echo result->toJson()\n"
    )
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, source)
        for command in commands(kscript, app):
            for index, (call, typed, expected) in enumerate(ANSWERS):
                done = subprocess.run(command, cwd=app, input=f"{index}\n{typed}", capture_output=True, text=True, timeout=30)
                assert done.returncode == 0, (call, typed, done)
                wanted = {"question": "Q"} if expected is None else {"answer": expected}
                assert json.loads(done.stdout) == wanted, (call, typed, done)
                assert "pw" not in done.stderr and "SECRET" not in done.stderr, done
                # A question that is asked again says so, in the words of the script when it has some.
                if '"AGAIN"' in call:
                    assert done.stderr.count("AGAIN\n") == typed.count("\n") - 1, (call, done)


PERSON = """
terminal.print(terminal.style("Hi", colour: "green"))
terminal.printError(terminal.style("Oh", colour: "red"))
let name = terminal.ask("Name\\u{1b}[31m?")
let secret = terminal.password("Password?")
echo "{name} {secret->reveal().length} {terminal.interactive()} {terminal.width()}"
echo secret
"""


def person(kscript):
    """What somebody at a terminal sees. A password is not part of it."""
    import fcntl
    import pty
    import struct
    import termios

    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, PERSON)
        for command in commands(kscript, app):
            for quiet in (False, True):
                main, side = pty.openpty()
                fcntl.ioctl(side, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 61, 0, 0))
                env = {**os.environ, "TERM": "xterm", "NO_COLOR": "1" if quiet else ""}
                child = subprocess.Popen(command, cwd=app, env=env, stdin=side, stdout=side, stderr=side)
                shown, end = "", time.monotonic() + 30
                steps = [("Name[31m? ", "Joan\n"), ("Password? ", "pw-1\n")]
                try:
                    while child.poll() is None or select.select([main], [], [], 0.1)[0]:
                        assert time.monotonic() < end, shown
                        if select.select([main], [], [], 0.05)[0]:
                            shown += os.read(main, 65536).decode()
                        if steps and steps[0][0] in shown:
                            typing = bool(termios.tcgetattr(side)[3] & termios.ECHO)
                            assert typing == (len(steps) == 2), shown
                            os.write(main, steps.pop(0)[1].encode())
                    assert termios.tcgetattr(side)[3] & termios.ECHO, "typing stays hidden"
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
                    os.close(main)
                    os.close(side)
                assert child.returncode == 0, shown
                assert ("\x1b[32mHi\x1b[0m" in shown, "\x1b[31mOh\x1b[0m" in shown) == (not quiet, not quiet), shown
                assert "Joan 4 true 61\r\n<hidden>" in shown and "pw-1" not in shown, shown


def packages(kscript):
    """A package may print. It asks only when the application lets it, also
    when the question is in a function that the application gives it."""
    ask = "fn(text: string): string => terminal.ask(text)"
    for given, host, wanted in [(ask, None, "KS_GRANT"), (ask, ["ask"], None), ("fn(text: string): string => text", None, None)]:
        locked(kscript, "terminal.print(terminal.text(give(name)))", host, wanted, given)
    for call, host, wanted in [
        ("terminal.print(terminal.text(name))", None, None),
        ("terminal.print(terminal.text(terminal.ask(name)))", None, "KS_GRANT"),
        ("terminal.print(terminal.text(terminal.password(name)->reveal()))", ["read", "exec"], "KS_GRANT"),
        ("terminal.print(terminal.text(terminal.ask(name)))", ["ask"], None),
    ]:
        locked(kscript, call, host, wanted)


    # Whoever asks answers for the function that reads the answer, not this library.
    asks = "terminal.print(terminal.text(terminal.askAs(name, give)))"
    reads = 'fn(text: string): string => files.readText(text)'
    locked(kscript, asks, ["ask"], "KS_GRANT", reads)
    locked(kscript, asks, ["ask"], None, "fn(text: string): string => text")
    locked(kscript, asks, None, "KS_GRANT", "fn(text: string): string => text")
    locked(kscript, "terminal.print(terminal.text(name))", None, None, main=f"let read = {reads}\n"
           "echo [read].length\necho terminal.askAs(\"File?\", read)")


def paths(kscript):
    """The recipe of the README: ask until a file or a folder is there."""
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    recipe = readme.split("### A file or a folder", 1)[1].split("```text\n", 1)[1].split("```", 1)[0]
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, "")
        shutil.copytree(PACKAGE.parent / "kscript-io", app / "kscript-io")
        manifest = json.loads((app / "kscript.json").read_text(encoding="utf-8"))
        manifest["dependencies"]["kscript/io"] = {"path": "kscript-io"}
        (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        (app / "main.kscript").write_text(recipe + 'echo "{file} {reports}"\n', encoding="utf-8")
        (app / "may.txt").write_text("x", encoding="utf-8")
        (app / "out").mkdir()
        subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True, timeout=30)
        # A name that is not there, a folder for a file and the other way round.
        typed = "june.txt\nout\nmay.txt\nmay.txt\nout\n"
        done = subprocess.run([kscript, "main.kscript", "--read", "."], cwd=app, input=typed, capture_output=True, text=True, timeout=30)
        assert done.returncode == 0 and done.stdout.endswith("may.txt out\n"), done


def locked(kscript, call, host, wanted, given=None, main=""):
    """Whether a package with this call may be locked."""
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, "")
        (app / "acme").mkdir()
        (app / "acme/kscript.json").write_text(json.dumps({
            "schemaVersion": 1, "name": "acme/hello", "kind": "library", "version": "1.0.0",
            "exports": {".": "index.kscript"}, "dependencies": {"kscript/terminal": {"shared": True}},
        }), encoding="utf-8")
        also = ", give: fn(string): string" if given else ""
        (app / "acme/index.kscript").write_text(
            f"{IMPORT}export fn hello(name: string{also}) {{ {call} }}\n", encoding="utf-8")
        dependency = {"path": "acme", **({"host": host} if host else {})}
        shutil.copytree(PACKAGE.parent / "kscript-io", app / "kscript-io")
        (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
            "acme/hello": dependency, "kscript/terminal": {"path": PACKAGE.name},
            "kscript/io": {"path": "kscript-io"}}}), encoding="utf-8")
        argument = f", {given}" if given else ""
        (app / "main.kscript").write_text(
            f'{IMPORT}import "acme/hello" as hello\nimport "kscript/io" as files\nhello.hello("Name?"{argument})\n{main}\n', encoding="utf-8")
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True, timeout=30)
        code = json.loads(done.stdout)["diagnostics"][0]["code"] if done.returncode else None
        assert code == wanted, (call, given, host, done)


def altered(kscript):
    """An edited copy is not the reviewed package, so it cannot ask."""
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        project(app, 'echo terminal.ask("Name?")\n')
        with (app / PACKAGE.name / "src/index.kscript").open("a", encoding="utf-8") as source:
            source.write("// Edited.\n")
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True, timeout=30)
        assert done.returncode and json.loads(done.stdout)["diagnostics"][0]["code"] == "KS_CALL", done


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    hostile = "A" + "".join(CONTROLS) + "\tB\nC"
    escaped = "".join(f"\\u{{{ord(c):x}}}" if ord(c) < 0x20 or 0x7F <= ord(c) < 0xA0 else c for c in hostile)
    output, code = run(kscript, SHOW.replace("DATA", escaped))
    assert code is None, code
    text, style, row, lines = json.loads(output)
    clean = "A\tB\nC"
    codes = "\x1b[1;2;3;4;31;44m"
    assert text == {"shown": clean, "plain": clean}, text
    # Only this library's own codes are left, closed on each line.
    assert style == {"shown": f"{codes}A\tB\x1b[0m\n{codes}C\x1b[0m", "plain": clean}, style
    assert row == {"shown": f"a{clean}b", "plain": f"a{clean}b"}, row
    assert lines == {"shown": "\x1b[1mA\tB\x1b[0m\n\x1b[1mC\x1b[0m\nb", "plain": f"{clean}\nb"}, lines

    printed, _ = run(kscript, 'terminal.print(terminal.style("Hi", colour: "green"))\n')
    # Nobody is watching a result that is one document.
    assert printed == "Hi", repr(printed)
    for source in FORGED:
        output, code = run(kscript, source + "\n")
        assert output is None and code in ("KS_PRIVATE", "KS_TYPE", "KS_FIELD"), (source, output, code)
    answers(kscript)
    piped(kscript)
    packages(kscript)
    paths(kscript)
    altered(kscript)
    if os.name != "nt":
        person(kscript)
    print("terminal ok")


if __name__ == "__main__":
    main()
