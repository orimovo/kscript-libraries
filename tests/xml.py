"""Run with python3 -B tests/xml.py /path/to/kscript."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-xml"
IMPORT = 'import "kscript/xml" as xml\n'
VALID = r"""
let doc = xml.read(" \t<root z = 'A&amp;B' a=\"&lt;&gt;&quot;&apos;\">Hi ☀ <_item-1.x/>!&amp;lt;</root >\n")
assert(doc.name == "root" and doc.attributes.z == "A&B")
assert(doc.attributes.a == "<>\"'")
assert(doc.children[0] == "Hi ☀ " and doc.children[2] == "!&lt;")
assert(doc.children[1] == {name: "_item-1.x", attributes: {}, children: []})
assert(xml.read(xml.write(doc)) == doc)
echo xml.write(doc)
let note = {name: "note", attributes: {length: "42"}, children: ['{name} <&>']}
assert(xml.read(xml.write(note)) == note)
echo xml.write(note)
let lines = xml.read("<a b='x\ty\r\nz'>\rtext\r\n</a>")
assert(lines.attributes.b == "x y z" and lines.children[0] == "\ntext\n")
assert(xml.write(xml.read("<a></a>")) == "<a/>")
let deep = "<a>"->repeat(16) + "</a>"->repeat(16)
assert(xml.read(xml.write(xml.read(deep))) == xml.read(deep))
let full = "<a>" + "x"->repeat(8185) + "</a>"
assert(xml.write(xml.read(full)) == full)
"""
EXPECTED = """<root a="&lt;&gt;&quot;&apos;" z="A&amp;B">Hi ☀ <_item-1.x/>!&amp;lt;</root>
<note length="42">{name} &lt;&amp;&gt;</note>"""
BAD_XML = [
    '<!DOCTYPE a [<!ENTITY e SYSTEM "file:///private">]><a>&e;</a>',
    '<?xml version="1.0"?><a/>', "<a><!--x--></a>", "<a><![CDATA[x]]></a>",
    "<a>&unknown;</a>", "<a>&#10;</a>", "<a>&#x26;</a>", "<a>&amp</a>",
    '<a x="&e;"/>', "<a>&</a>", "<a>]]></a>", "<a>\x00</a>", "<a>\ufffe</a>",
    "", " ", "<", "<a", "<a>", "<a></", "<a></A>", "<a/><b/>", "<a/>tail",
    "<a><b></a></b>", "<a/ >", "<1/>", "<x:y/>", '<a xmlns="x"/>',
    "<a x=1/>", "<a x='1' x='2'/>", "<a x='1'y='2'/>", "<a x='<'/>", "<a x='/>",
    "<a>" * 17 + "</a>" * 17, "<a>" + "<b/>" * 129 + "</a>",
    "<a" + "".join(f" a{i}=''" for i in range(33)) + "/>",
]
BAD_CALLS = [
    """xml.write({name: "a", attributes: {"x/><y": "1"}, children: []})""",
    'xml.write({name: "a/>", attributes: {}, children: []})',
    'xml.write({name: "a", attributes: {x: 1}, children: []})',
    'xml.write({name: "a", attributes: {}, children: ["x", "y"]})',
    'xml.write({name: "a", attributes: {}, children: ["&"->repeat(2000)]})',
    'xml.read("<a>" + "x"->repeat(8186) + "</a>")',
]


def check(kscript, root):
    app = root / "app"
    shutil.copytree(PACKAGE, app / PACKAGE.name)
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/xml": {"path": PACKAGE.name}}}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    entry = app / "main.test.kscript"
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def cli(command, *args, error=None):
        p = subprocess.run([kscript, command, entry.name, *args], cwd=app,
                           capture_output=True, timeout=120)
        assert (p.returncode == 0) == (error is None), (command, p.stdout, p.stderr)
        doc = json.loads(p.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (entry.read_text(), doc)
        else:
            return doc["result"]

    def native(name, error=False):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", exe, "--locked")
        p = subprocess.run([exe], cwd=root, capture_output=True, timeout=10)
        if error:
            assert p.returncode and b"KS_THROW" in p.stderr, p
        else:
            assert p.returncode == 0 and p.stdout.decode() == EXPECTED + "\n", p

    entry.write_text(IMPORT + VALID, encoding="utf-8")
    cli("lock")
    cli("check", "--locked")
    assert cli("run", "--locked")["output"] == EXPECTED
    native("valid")

    bad_reads = [f"xml.read({json.dumps(text)})" for text in BAD_XML]
    for name, group in (("badread", bad_reads), ("badwrite", BAD_CALLS)):
        for index, call in enumerate(group):
            entry.write_text(IMPORT + "echo " + call, encoding="utf-8")
            cli("run", "--locked", error="KS_THROW")
            if index == 0:
                native(name, error=True)

    entry.write_text(IMPORT + 'echo xml.escape("x")', encoding="utf-8")
    cli("check", "--locked", error="KS_PRIVATE")
    print(f"XML round trips passed on VM and standalone. Rejected {len(BAD_XML) + len(BAD_CALLS)} "
          "invalid cases on VM, including two also checked on standalone.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
