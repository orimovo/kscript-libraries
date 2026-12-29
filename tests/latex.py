"""Run with python3 -B tests/latex.py /path/to/kscript. No TeX installation needed."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from locks import committed


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "libraries" / "kscript-latex"
EXAMPLE = ROOT / "examples" / "latex"
IMPORT = 'import "kscript/latex" as latex\n'
LITERAL = r"""\input{missing}
\begin {align*}
  {assert(false)} & \frac{π}{2} \\ % } \end{wrong}
  \{ & 50\% \quad \text{tea}
\end{align*}"""
INVALID = [
    r"\frac{x}{y", "}{", r"\{x}", r"\\{", r"\% }", "{% }", "% {\n}",
    "\\", "\\\n", r"\π", "\x00", "% \x01", r"\[x\)", r"\)", r"\({\)}",
    r"\begin", r"\begin{}", r"\begin{a}", r"\end{b}", r"\begin{a}\end{A}",
    r"\begin{a}\begin{b}\end{a}\end{b}", r"{\begin{a}}\end{a}",
    r"\begin{a2}\end{a2}", r"\begin{a**}\end{a**}",
    "{" * 65 + "}" * 65, "x" * 8193,
]


def check(kscript, root):
    app = shutil.copytree(EXAMPLE, root / "app")
    shutil.copytree(PACKAGE, app / PACKAGE.name)
    entry = app / "main.kscript"
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(root / "config"))

    def cli(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        proc = subprocess.run([kscript, command, entry.name, *args, *flags],
                              cwd=app, env=env, capture_output=True, timeout=120)
        assert (proc.returncode == 0) == (error is None), (command, proc)
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (entry.read_text(), doc)
        else:
            return doc["result"]

    committed(kscript, app, "lock", entry.name, env=env)

    def native(name, expected=None):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", exe)
        proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=10)
        if expected is None:
            assert proc.returncode and b"KS_THROW" in proc.stderr, proc
        else:
            assert proc.returncode == 0 and proc.stdout.decode() == expected + "\n", proc

    def probe(script):
        entry.write_text(IMPORT + script + "\n", encoding="utf-8", newline="\n")

    graph = cli("tree", "--why", "kscript/latex")
    assert graph["origin"] == "local" and graph["effectiveGrants"] == [], graph
    cli("check")
    expected = entry.read_text(encoding="utf-8").split("```latex\n", 1)[1].split("\n```", 1)[0]
    assert cli("run")["output"] == expected
    native("example", expected)

    entry = app / "formulas.test.kscript"
    shutil.copyfile(ROOT / "tests" / "latex.test.kscript", entry)
    cli("lock")
    assert cli("run")["output"].strip() == "latex"
    native("formulas", "latex")

    entry = app / "main.test.kscript"
    probe("")
    cli("lock")
    probe(r"""
let full = "π"->repeat(262144)
assert(latex.check(full, most: 262144) == full)
assert(latex.docblock("π"->repeat(8192)).length == 8192)
let nested = '{'->repeat(64) + '}'->repeat(64)
assert(latex.docblock(nested) == nested)
let comment = "% ignored \\\r\n" + '\}'
assert(latex.docblock(comment) == comment)
echo ```latex
""" + LITERAL + "\n```")
    assert cli("run")["output"] == LITERAL
    native("literal", LITERAL)

    for index, source in enumerate(INVALID):
        probe("echo ```latex\n" + source + "\n```")
        # A valid call can carry malformed LaTeX. Only execution runs the package.
        cli("check")
        cli("run", error="KS_THROW")
        if index == 0:
            native("unbalanced")

    # A larger `most` than the check has is refused, as is a source over it.
    for script in ("echo latex.check('x'->repeat(262145), most: 262144)", "echo latex.check('x', most: 262145)"):
        probe(script)
        cli("check")
        cli("run", error="KS_THROW")

    for script, code in (
        ("echo latex.docblock(42)", "KS_TYPE"),
        ("let number: int = ```latex\n42\n```", "KS_TYPE"),
        ('echo latex.wordEnd([], 0)', "KS_PRIVATE"),
        ('echo hostRead("secret")', "KS_CALL"),
    ):
        probe(script)
        cli("check", error=code)
    print("Locked LaTeX example and literal text passed on VM and standalone with no grants. "
          f"Rejected {len(INVALID)} malformed blocks on VM, one also on standalone.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
