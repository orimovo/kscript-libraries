"""Component forms from kscript/component on the locked VM and standalone.

Run with python3 -B tests/component_form.py /path/to/kscript. It needs a
compiler with `action` in components. No grants, network or files are used.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from view_render import LIBS, run


SOURCE = '''import "kscript/component" as component
import "kscript/view" as view
type Title with [string] { min: 1, max: 12 }
component Card {
    title: Title
    note: string
    action rename(title: Title) => {title: title}
    fn clear() => {title: "none"}
    ```html
    <h1>{title}</h1>{note}<button on={rename}>Save</button>
    ```
}
let plain: Card = {title: "A <b>", note: "ok"}
echo component.form("/cards/7", {csrf: "a\\"b", revision: 12}, Card.view(plain))

fn refused(path: string, controls: map, content: view.Html): string {
    let made = component.form(path, controls, content) catch ComponentError => return "refused"
    return "made"
}
let body = Card.view(plain)
for path in ["https://elsewhere.test/x", "//elsewhere.test", "cards", "", "javascript:x"] {
    echo refused(path, {}, body)
}
echo refused("/x", {_action: "close"}, body)
echo refused("/x", {}, view.unsafeRaw("<FORM>"))
echo refused("/x", {}, view.unsafeRaw("</form>"))
// A form written as text is only text.
echo refused("/x", {}, Card.view({title: "<form>", note: "</form>"}))

fn post(values: map): string {
    let sent = component.submission(values, ["csrf"])
    if not sent.ok => return "incomplete"
    let action: Card.Action = sent.action catch Type => return "undeclared"
    let next = Card.apply({title: "A <b>", note: "ok"}, action, sent.input) catch Validation => return "invalid"
    return next.title
}
echo post({_action: "rename", csrf: "t", title: "Milk"})
echo post({_action: "clear", csrf: "t"})
echo post({_action: "rename", csrf: "t", title: ""})
echo post({_action: "rename", csrf: "t", title: "Milk", note: "x"})
echo post({_action: "rename", title: "Milk"})
echo post({csrf: "t", title: "Milk"})
echo post({_action: 7, csrf: "t"})
let clash = component.submission({}, ["_action"]).ok catch ComponentError => true
echo clash
'''
EXPECTED = (
    '<form method="post" action="/cards/7" accept-charset="UTF-8">\n'
    '<input type="hidden" name="csrf" value="a&quot;b">\n'
    '<input type="hidden" name="revision" value="12">\n'
    '<h1>A &lt;b&gt;</h1>ok<button name="_action" value="rename">Save</button>\n'
    "</form>\n"
    + "refused\n" * 8 + "made\n"
    "Milk\nundeclared\ninvalid\ninvalid\nincomplete\nincomplete\nincomplete\ntrue\n"
)


def main(cli):
    with tempfile.TemporaryDirectory() as root:
        work = Path(root, "app")
        work.mkdir()
        deps = {}
        for name in ("component", "html", "http", "query", "router", "view", "web"):
            shutil.copytree(LIBS / f"kscript-{name}", work / f"kscript-{name}")
            deps[f"kscript/{name}"] = {"path": f"kscript-{name}"}
        (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
        entry = work / "main.test.kscript"
        entry.write_text(SOURCE, encoding="utf-8")
        for args in (("lock", entry.name), ("check", entry.name, "--locked")):
            done = run(cli, work, *args)
            assert done.returncode == 0, (args, done.stdout, done.stderr)
        done = run(cli, work, "run", entry.name, "--locked")
        assert done.returncode == 0, (done.stdout, done.stderr)
        assert json.loads(done.stdout)["result"]["output"] + "\n" == EXPECTED, done.stdout
        exe = Path(root, "component" + (".exe" if os.name == "nt" else ""))
        done = run(cli, work, "build", entry.name, "--out", str(exe), "--locked")
        assert done.returncode == 0, (done.stdout, done.stderr)
        standalone = subprocess.run([exe], cwd=root, capture_output=True, timeout=30)
        assert standalone.returncode == 0 and standalone.stdout.decode() == EXPECTED, standalone

        # A helper is not callable from the page.
        entry.write_text(SOURCE.replace("on={rename}", "on={clear}"), encoding="utf-8")
        done = run(cli, work, "check", entry.name)
        assert done.returncode and b"KS_VIEW" in done.stdout, done


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    main(str(Path(sys.argv[1]).resolve(strict=True)))
    print("Component forms passed: declared actions only, on the VM and standalone")
