"""Run with python3 -B tests/terminal.py /path/to/kscript."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-terminal"
IMPORT = 'import "kscript/terminal" as terminal\n'
KEPT = "\t\n"
CONTROLS = [chr(code) for code in (*range(0x20), *range(0x7F, 0xA0)) if chr(code) not in KEPT]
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


def run(kscript, source):
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder)
        shutil.copytree(PACKAGE, app / PACKAGE.name)
        manifest = {"schemaVersion": 1, "dependencies": {"kscript/terminal": {"path": PACKAGE.name}}}
        (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        (app / "main.kscript").write_text(IMPORT + source, encoding="utf-8")
        for command in ("lock", "run"):
            done = subprocess.run([kscript, command, "main.kscript"], cwd=app, capture_output=True, text=True, timeout=30)
            if done.returncode:
                return None, json.loads(done.stdout)["diagnostics"][0]["code"]
        return json.loads(done.stdout)["result"]["output"], None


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
    assert printed == "\x1b[32mHi\x1b[0m", repr(printed)
    for source in FORGED:
        output, code = run(kscript, source + "\n")
        assert output is None and code in ("KS_PRIVATE", "KS_TYPE", "KS_FIELD"), (source, output, code)
    print("terminal ok")


if __name__ == "__main__":
    main()
