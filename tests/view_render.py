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
let page = BookPage({id: 7, title: "A <b> & \\"q\\""}, "it's")
echo page
echo Plain()
echo view.render(view.declare("<p>\\{x}</p>", [{name: "x", path: [], start: 3, end: 6, kind: "text", attribute: ""}], {x: "\\{\\{a}}"}))
let sinks = view.declare("<a href=\\"\\{x}\\">y</a>", [{name: "x", path: [], start: 9, end: 12, kind: "attribute", attribute: "href"}], {x: "javascript:alert(1)"})
let refused = view.render(sinks) catch => "refused"
echo refused
echo view.inline("<b>a</b> <i>b</i><br><a href=x>c</a> <img src=x onerror=y> <b class=z>d</b> &lt;script&gt; <script>e</script>")
echo view.format("<em>\\{who}</em> \\{<i>} \\{gone}", {who: "<b>\\{who}</b>"})
echo view.unsafeRaw("<hr>")
fn css(value: any): string => view.escapeCss(value) catch => "refused"
for value in ["#8A50FF", "#fff", "red", "currentColor", "1.5em", "-2px", "50%", 7, -1.5] { echo css(value) }
for value in ["", "#", "##fff", "#a-b", "red;x:y", "url(//x)", "url(", "a b", "\\"", "'", "/**/", "\\\\72", "&#59;", "<", "\\}", "\\{", "!important", "a:b", "a,b", "a\\nb", "é", null, [1]] { echo css(value) }
echo css("a"->repeat(65))
let layers = "radial-gradient(90% 130% at 100% 100%, rgba(8, 247, 206, 0.6), transparent 60%), linear-gradient(90deg, #3D8BFF, #8A5CF6 35%), #052136"
echo css(layers) == layers
for value in ["x) linear-gradient(red, blue)", ") linear-gradient(red)", "red), linear-gradient(red", "red), linear-gradient(red)", "linear-gradient(red)), linear-gradient(red", "linear-gradient(red", "linear-gradient(red))", "linear-gradient()", "linear-gradient(red,)", "linear-gradient(red);x:y", "linear-gradient(url(//x), red)", "linear-gradient(red), url(//x)", "url(//x), linear-gradient(red)", "linear-gradient(var(--x))", "linear-gradient(linear-gradient(red))", "linear-gradient(rgb(rgb(1)))", "linear-gradient (red)", "x-gradient(red)", "image-set(linear-gradient(red))", "linear-gradient(red)(blue)", "linear-gradient(#a-b)", "linear-gradient(red/**/)", "linear-gradient(r\\\\65 d)", "linear-gradient('a')", "linear-gradient(red)\\"", "linear-gradient(red)\\n", "linear-gradient(" + "a"->repeat(1024) + ")"] { echo css(value) }
fn asset(value: any): string => view.escapeAsset(value) catch => "refused"
for value in ["app", "site-1.2_a", 7] { echo asset(value) }
for value in ["", ".", "..", ".env", "a..b", "a/b", "../a", "..%2Fa", "%2e%2e", "\\\\a", "a?b", "a#b", "a:b", "a b", "\\"", "<", "é", null, "a"->repeat(129)] { echo asset(value) }
'''
EXPECTED = (
    '<h1 class="b-7" title="it&#39;s">A &lt;b&gt; &amp; &quot;q&quot;</h1>\n'
    "<p>é{ok}</p>\n"
    "<p>&#123;&#123;a}}</p>\n"
    "refused\n"
    "<b>a</b> <i>b</i><br>&lt;a href=x&gt;c&lt;/a&gt; &lt;img src=x onerror=y&gt; &lt;b class=z&gt;d</b> &amp;lt;script&amp;gt; &lt;script&gt;e&lt;/script&gt;\n"
    "<em>&lt;b&gt;&#123;who}&lt;/b&gt;</em> &#123;<i>} &#123;gone}\n"
    "<hr>\n"
    "#8A50FF\n#fff\nred\ncurrentColor\n1.5em\n-2px\n50%\n7\n-1.5\n"
    + "refused\n" * 24
    + "true\n"
    + "refused\n" * 27
    + "app\nsite-1.2_a\n7\n"
    + "refused\n" * 19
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
