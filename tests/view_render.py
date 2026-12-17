"""Declare `view` blocks and render them with kscript/view on the VM and standalone.

Run with python3 -B tests/view_render.py /path/to/kscript. It needs a compiler
with F24 view declarations. No grants, network or files are used.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


LIBS = Path(__file__).resolve().parents[1] / "libraries"
SOURCE = '''import "kscript/view" as view
interface Book { id: int, title: string }
view BookPage(book: Book, note: string) {
    ```html
    <h1 class="b-{book.id}" title="{note}">{book.title}</h1>
    ```
}
view Plain() {
    ```html
    <p>é\\{ok}</p>
    ```
}
let page = BookPage({id: 7, title: "A <b> & \\"q\\"", note: "it's"}, "it's")
echo view.render(page)
echo view.render(Plain())
echo page.refs.length
echo view.render(view.declare("<p>\\{x}</p>", [{name: "x", path: [], start: 3, end: 6, kind: "text", attribute: ""}], {x: "\\{\\{a}}"}))
let sinks = view.declare("<a href=\\"\\{x}\\">y</a>", [{name: "x", path: [], start: 9, end: 12, kind: "attribute", attribute: "href"}], {x: "javascript:alert(1)"})
let refused = view.render(sinks) catch => "refused"
echo refused
'''
EXPECTED = (
    '<h1 class="b-7" title="it&#39;s">A &lt;b&gt; &amp; &quot;q&quot;</h1>\n'
    "<p>é{ok}</p>\n"
    "3\n"
    "<p>&#123;&#123;a}}</p>\n"
    "refused\n"
)


def run(cli, work, *args):
    done = subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=120)
    return done


def main(cli):
    with tempfile.TemporaryDirectory() as root:
        work = Path(root, "app")
        work.mkdir()
        deps = {}
        for name in ("html", "view"):
            shutil.copytree(LIBS / f"kscript-{name}", work / f"kscript-{name}")
            deps[f"kscript/{name}"] = {"path": f"kscript-{name}"}
        (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
        (work / "main.test.kscript").write_text(SOURCE, encoding="utf-8")
        for args in (("lock", "main.test.kscript"), ("check", "main.test.kscript", "--locked")):
            done = run(cli, work, *args)
            assert done.returncode == 0, (args, done.stdout, done.stderr)
        done = run(cli, work, "run", "main.test.kscript", "--locked")
        assert done.returncode == 0, (done.stdout, done.stderr)
        assert json.loads(done.stdout)["result"]["output"] + "\n" == EXPECTED, done.stdout
        exe = Path(root, "views" + (".exe" if os.name == "nt" else ""))
        done = run(cli, work, "build", "main.test.kscript", "--out", str(exe), "--locked")
        assert done.returncode == 0, (done.stdout, done.stderr)
        standalone = subprocess.run([exe], cwd=root, capture_output=True, timeout=30)
        assert standalone.returncode == 0 and standalone.stdout.decode() == EXPECTED, standalone

        # A slot nobody declared is a compile error at the markup, never silent text.
        bad = SOURCE.replace("{book.title}", "{book.titel}")
        (work / "main.test.kscript").write_text(bad, encoding="utf-8")
        done = run(cli, work, "lock", "main.test.kscript")
        assert done.returncode != 0 and json.loads(done.stdout)["diagnostics"][0]["code"] == "KS_FIELD", done.stdout
    print("Views rendered with escaping on the locked VM and standalone, and a bad field is KS_FIELD")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
