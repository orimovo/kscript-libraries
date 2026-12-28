"""Context-aware escaping in kscript/view: text, attribute, URL and path slots.

Run with python3 -B tests/view_contexts.py /path/to/kscript. It needs a compiler
with URL-attribute slots (F24 follow-up). No grants, network or files are used.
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
view Links(target: string, id: string, note: string) {
    ```html
    <a href="{target}" title="{note}">x</a><a href="/b/{id}?n={note}">y</a><img src="{target}">
    ```
}
view Script(note: string) {
    ```html
    <script>var a = {ok: 1};</script><p>{note}</p><style>p { color: red }</style>
    ```
}
view Joined(a: string, b: string) {
    ```html
    <form action="/{a}/{b}"></form><img src="{a}/{b}">
    ```
}
fn join(a: string, b: string): string => Joined(a, b) catch => "refused"
fn show3(target: string, id: string, note: string): string => Links(target, id, note) catch => "refused"
fn show(target: string): string => show3(target, "1", "n")
echo show3("https://ex.com/a?b=1&c=2", "a b/é", "<\\"'>")
echo show("mailto:a@b.c")
echo show("tel:+1555")
echo show("/rooted/x")
echo show("relative/x")
echo show("?q=1")
echo show("#top")
echo show("javascript:alert(1)")
echo show(" javascript:alert(1)")
echo show("JaVaScRiPt:alert(1)")
echo show("java\\tscript:alert(1)")
echo show("data:text/html,x")
echo show("vbscript:x")
echo show("//evil.example")
echo show("/\\\\evil.example")
echo show("a:b")
echo show("http://a b")
echo show("x\\u{0}y")
echo show3("/ok", "../../x%2f", "n")
echo Script("</script><b>")
echo join("x", "y")
echo join("", "y")
echo join("x", "")
echo join("/", "y")
echo join("x", "..")
'''
LINK = '<a href="{t}" title="n">x</a><a href="/b/1?n=n">y</a><img src="{t}">'
EXPECTED = "\n".join(
    [
        '<a href="https://ex.com/a?b=1&amp;c=2" title="&lt;&quot;&#39;&gt;">x</a><a href="/b/a%20b%2F%C3%A9?n=%3C%22%27%3E">y</a><img src="https://ex.com/a?b=1&amp;c=2">',
        "refused",  # mailto is allowed for href but not for img src
        "refused",
        LINK.format(t="/rooted/x"),
        LINK.format(t="relative/x"),
        LINK.format(t="?q=1"),
        LINK.format(t="#top"),
    ]
    + ["refused"] * 11
    + [
        '<a href="/ok" title="n">x</a><a href="/b/..%2F..%2Fx%252f?n=n">y</a><img src="/ok">',
        '<script>var a = {ok: 1};</script><p>&lt;/script&gt;&lt;b&gt;</p><style>p { color: red }</style>',
        '<form action="/x/y"></form><img src="x/y">',
        "refused",  # empty first path part would give `//y`
        "refused",
        "refused",  # `/` then `/y` would be protocol-relative
        '<form action="/x/%2E%2E"></form><img src="x/%2E%2E">',
    ]
) + "\n"

# A compiler that calls openUrl leaves a refused address out of the page: a name
# with no effect stands where the attribute was.
LEFT = '<a data-refused="" title="n">x</a><a href="/b/1?n=n">y</a><img data-refused="">'
ONE = '<a href="{t}" title="n">x</a><a href="/b/1?n=n">y</a><img data-refused="">'
DROPPED = EXPECTED.split("\n")
DROPPED[1] = ONE.format(t="mailto:a@b.c")
DROPPED[2] = ONE.format(t="tel:+1555")
DROPPED[7:18] = [LEFT] * 11
DROPPED[23] = '<form action="/%2F/y"></form><img data-refused="/y">'
DROPPED = "\n".join(DROPPED)


def run(cli, work, *args):
    return subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=120)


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
        actual = json.loads(done.stdout)["result"]["output"] + "\n"
        expected = DROPPED if "data-refused" in actual else EXPECTED
        assert actual == expected, "\n".join(f"{a!r}\n{b!r}" for a, b in zip(actual.split("\n"), expected.split("\n")) if a != b)
        exe = Path(root, "contexts" + (".exe" if os.name == "nt" else ""))
        done = run(cli, work, "build", "main.test.kscript", "--out", str(exe), "--locked")
        assert done.returncode == 0, (done.stdout, done.stderr)
        standalone = subprocess.run([exe], cwd=root, capture_output=True, timeout=30)
        assert standalone.returncode == 0 and standalone.stdout.decode() == expected, standalone

        # A slot in a script or style body, or a URL slot behind a scheme-capable prefix, is refused at the markup.
        for bad in (
            SOURCE.replace("<p>{note}</p>", "<script>var t = {note}</script>"),
            SOURCE.replace('href="{target}" title', 'href="x{target}" title'),
        ):
            (work / "main.test.kscript").write_text(bad, encoding="utf-8")
            done = run(cli, work, "lock", "main.test.kscript")
            assert done.returncode != 0 and json.loads(done.stdout)["diagnostics"][0]["code"] == "KS_VIEW", done.stdout
    print("URL, path, text and attribute slots escaped for their context on the locked VM and standalone")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
