"""Archives, Word files and invoices: their parts, read by a strict reader, and hostile text.

Run with python3 -B tests/office.py /path/to/kscript [--reader python], where
the second is a Python that has python-docx, for a reader of another maker.
"""

import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from document_files import jpeg, png
from documents import FIXTURES, FORMATS, HOSTILE, MARKS, MARKUP, Program, readmes
from local_packages import ROOT, application
from pdf_reader import Pdf
from static_files import fetch, listening
from word_reader import Docx, w

TESTS = Path(__file__).resolve().parent
ARCHIVE = '''import "kscript/io" as io
import "kscript/zip" as zip

let photo = io.readBytes("chart.png")
var files = [0, 1, 2, 3, 5999, 6000, 6001]->map(fn(size) => zip.file("a/{size}.txt", "x"->repeat(size)))
files->push(zip.file("Kůň.txt", "Příliš žluťoučký kůň"->repeat(700)))
files->push(zip.file("chart.png", photo))
files->push(zip.file("cut.png", photo->slice(0, photo.length - 1)))
io.replaceBytes("a.zip", zip.bytes(files, date: "2026-05-03"))
'''
# The words of the sums and their amounts have to stand on one line, whatever their length.
BILLS = '''import "kscript/invoice" as invoice
import "kscript/io" as io
import "kscript/pdf" as pdf

for locale in ["de-DE", "fr-FR", "en-GB"] {
    var bill = invoice.new(number: "7", date: "2026-05-03", from: "Ann", to: "Joe", tax: 19, locale: locale)
    bill = bill->item("Shelf " + "of old oak "->repeat(20), GBP1234567.89, quantity: 1234.5)->item("Book", GBP100, tax: 5.5)->paid(GBP1)
    io.replaceBytes("{locale}.pdf", pdf.bytes(bill->document()))
}
let one = invoice.new(number: "8", date: "2026-05-03", from: "Ann", to: "Joe", tax: 5)->item("Tea", GBP2)
io.replaceBytes("words.pdf", pdf.bytes(one->document(labels: invoice.Labels(subtotal: "Sum of all the lines above without the tax of the state"))))
'''
LOOKS = '''import "kscript/document" as document
import "kscript/io" as io
import "kscript/pdf" as pdf
import "kscript/word" as word

let doc = document.report(title: "Ships", author: "Ada", abstract: "Short.", keywords: "life")->heading("One")->heading("Below", level: 2)->text("a")->heading("Two")
io.replaceBytes("report.pdf", pdf.bytes(doc))
io.replaceBytes("report.docx", word.bytes(doc))
'''
OWN = '''import "kscript/document" as document
import "kscript/io" as io
import "kscript/word" as word

var doc = document.new(title: "List", numbered: true, accent: "#1a5fb4", language: "cs", date: "2026-05-03", landscape: true, header: ["a", "", 'page {page}'])
doc = doc->heading("One", id: "one")->heading("Two", level: 2)->heading("Free", level: 2, numbered: false)
doc = doc->list(["a", document.part()->text("b")->list(["c", "d"], style: letters, start: 3)->text("e"), "f"], style: numbers, start: 7)->list(["g"], style: numbers)
doc = doc->quote(document.part()->list(["h"])->text("i"), by: "j")
doc->text([document.ref("one"), " ", document.ref("tab"), " ", document.ref("sum"), " ", document.link("k", "https://example.org/a?b=1&c=2"), document.link("l", "https://example.org/a?b=1&c=2"), document.note(["m ", document.link("n", "https://example.org/m")])])
doc = doc->table(["o"], [["p\\nq"]], caption: "Caption", id: "tab")->formula('\\sum_{i=1}^{n} \\frac{i}{2} = \\begin{pmatrix} a & b \\\\\\\\ c & d \\end{pmatrix}', id: "sum")
doc->text(["r ", document.math('\\sin x < \\sqrt[3]{y} \\text{ </m:t> \\& }')])
let made = word.bytes(doc)
if made != word.bytes(doc) => throw Unstable "Two files of one document differ"
io.replaceBytes("own.docx", made)
'''


def both(program, root, files, names):
    """The same files from both runtimes."""
    made = []
    for name, start in (("vm", program.run), ("native", lambda *grants: program.standalone(root, *grants))):
        data = root / f"{program.entry}-{name}"
        data.mkdir()
        for file, content in files.items():
            (data / file).write_bytes(content)
        start("--read", str(data), "--edit", str(data))
        made.append([(data / file).read_bytes() for file in names])
    assert made[0] == made[1]
    return made[0]


def archive(data, chart):
    pack = zipfile.ZipFile(io.BytesIO(data))
    assert pack.testzip() is None and len(pack.infolist()) == 10
    assert {info.date_time for info in pack.infolist()} == {(2026, 5, 3, 0, 0, 0)}
    assert all(pack.read(f"a/{size}.txt") == b"x" * size for size in (0, 1, 2, 3, 5999, 6000, 6001))
    assert pack.read("Kůň.txt").decode() == "Příliš žluťoučký kůň" * 700
    assert pack.read("chart.png") == chart and pack.read("cut.png") == chart[:-1]


def own(data):
    made = Docx(data)
    assert made.dates == {(1980, 1, 1, 0, 0, 0)} and made.property("title") == "List" and made.property("created") == "2026-05-03T00:00:00Z"
    styles = [one.get(w("val")) for one in made.body.iter(w("pStyle"))]
    assert [styles.count(name) for name in ("Title", "Heading1", "Heading2", "Caption", "ListParagraph")] == [1, 1, 2, 1, 8], styles
    lists = [(one.find(w("ilvl")).get(w("val")), one.find(w("numId")).get(w("val"))) for one in made.body.iter(w("numPr"))]
    # The heading without a number, then the lists: each starts at its own number.
    assert lists == [("0", "0"), ("0", "3"), ("0", "3"), ("1", "4"), ("1", "4"), ("0", "3"), ("0", "5"), ("0", "1")], lists
    numbers = made.parts["word/numbering.xml"]
    starts = {num.get(w("numId")): [one.get(w("val")) for one in num.iter(w("startOverride"))] for num in numbers.iter(w("num"))}
    assert starts == {"1": [], "2": [], "3": ["7"], "4": ["3"], "5": ["1"]}, starts
    fields = [one.text.split()[0] for one in made.body.iter(w("instrText"))]
    assert fields == ["REF", "REF", "REF", "SEQ", "SEQ"], fields
    # One address is one relation, and a note has its own.
    assert [target for kind, target in made.links["word/_rels/document.xml.rels"].values() if kind == "hyperlink"] == ["https://example.org/a?b=1&c=2"]
    assert len(made.links["word/_rels/footnotes.xml.rels"]) == 1 and len(made.notes) == 1
    shape = made.shape()
    assert [shape.count(name) for name in ("nary", "limLoc", "f", "m", "d", "func", "rad")] == [1, 1, 1, 1, 1, 1, 1], shape
    assert "</m:t> & " in made.words() and made.words("header") == "a\t\tpage 1", (made.words(), made.words("header"))
    size = next(made.body.iter(w("pgSz")))
    assert size.get(w("orient")) == "landscape" and int(size.get(w("w"))) > int(size.get(w("h")))


def hostile(made, plain, marked):
    whole = Docx(made)
    mark = MARKS.replace("\\\\", "\\")
    said = "\n".join(whole.words(part) for part in ("document", "footnotes", "header", "footer"))
    assert said.count(mark) == 24, said.count(mark)
    assert all(whole.property(name) == mark for name in ("title", "creator", "subject", "keywords"))
    first, second = Docx(plain), Docx(marked)
    for part in ("document", "footnotes", "header", "footer"):
        assert first.shape(part) == second.shape(part), part
        assert MARKUP in second.words(part) or part == "document" and MARKUP in second.words(), part


def example(kscript, root):
    """The PDF that the route of examples/invoice sends, and the Word file that its script saves."""
    sources = {path.name: path.read_text(encoding="utf-8") for path in (ROOT / "examples/invoice").glob("*.kscript")}
    names = [name.partition("/")[2] for name in json.loads((ROOT / "examples/invoice/kscript.json").read_text(encoding="utf-8"))["dependencies"]]
    app = application(root / "example", names, sources)
    # The packages of the manifest are all that the example needs, and no more.
    assert {f"kscript-{name}" for name in names} == {path.name for path in app.glob("kscript-*")}
    script = Program(kscript, app, "save.kscript")
    data = root / "invoices"
    data.mkdir()
    script.run("--edit", str(data))
    saved = Docx((data / "Invoice-42.docx").read_bytes())
    Program(kscript, app, "main.kscript").lock()
    with listening([kscript, "serve", "main.kscript", "--port", "0", "--locked"], app) as address:
        status, fields, body = fetch(address, "/invoices/42")
        assert (status, fields["content-type"], fields["content-disposition"]) == (200, "application/pdf", 'attachment; filename="Invoice-42.pdf"')
        sent = Pdf(body)
        assert fetch(address, "/invoices/44")[0] == 404
    assert sent.title == saved.property("title")
    for amount in ("£900.00", "£1,062.50", "£64.20", "£2,026.70", "£405.34", "£2,432.04", "£500.00", "£1,932.04"):
        assert sent.words().count(amount) == saved.words().count(amount) == (2 if amount == "£64.20" else 1), amount


def main():
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("--reader", help="a Python that has python-docx")
    args = parser.parse_args()
    kscript = str(args.kscript.resolve(strict=True))
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        os.environ.update(KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
        add = lambda text: text.replace('import "kscript/io" as io\n', 'import "kscript/io" as io\nimport "kscript/word" as word\n', 1)
        sample = (FIXTURES / "sample.kscript").read_text(encoding="utf-8").partition("let doc = sample(")[0]
        app = application(root / "app", ("invoice", "io", "pdf", "word"), {
            "archive.kscript": ARCHIVE, "own.kscript": OWN, "bills.kscript": BILLS, "looks.kscript": LOOKS,
            "sample.kscript": add(sample) + 'io.replaceBytes("sample.docx", word.bytes(sample(io.readBytes("photo.jpg"), io.readBytes("chart.png"))))\n',
            "hostile.kscript": add(HOSTILE.replace("MARK", MARKS)).partition('io.replaceBytes("hostile')[0] + 'io.replaceBytes("hostile.docx", word.bytes(doc))\n',
            "formats.kscript": add(FORMATS.replace("MARK", json.dumps(MARKUP).replace("{", "\\{")).partition("    io.replaceText(")[0]) + '    io.replaceBytes(name + ".docx", word.bytes(doc))\n}\n',
            **{f"{name}.test.kscript": (TESTS / f"{name}.test.kscript").read_text(encoding="utf-8") for name in ("invoice", "word", "zip")},
        })
        for name in ("zip", "word", "invoice"):
            test = Program(kscript, app, f"{name}.test.kscript")
            assert test.run().strip() == test.standalone(root).strip() == name
        files = {"photo.jpg": jpeg(), "chart.png": png(3, size=(120, 80))}
        start = lambda name, *names: both(Program(kscript, app, f"{name}.kscript"), root, files, names)
        archive(*start("archive", "a.zip"), files["chart.png"])
        made = {name: start(name, f"{name}.docx")[0] for name in ("own", "sample", "hostile")}
        own(made["own"])
        sample = Docx(made["sample"])
        assert sample.files["word/media/picture1.jpeg"] == files["photo.jpg"] and sum("media" in name for name in sample.files) == 2
        hostile(made["hostile"], *start("formats", "plain.docx", "marked.docx"))
        bills = [Pdf(data).words().split("\n") for data in start("bills", "de-DE.pdf", "fr-FR.pdf", "en-GB.pdf", "words.pdf")]
        for name, lines in zip(("Zwischensumme", "Sous-total", "Subtotal"), bills):
            assert name in lines and sum(line.count("\u20ac") + line.count("\xa3") == 1 for line in lines) == 10, lines
        report, editable = start("looks", "report.pdf", "report.docx")
        pages = [Pdf(report).words(page + 1).split("\n") for page in range(4)]
        # The title page has no header and footer, and each chapter a page of its own.
        assert [("2 / 4" in page, page.count("Ada")) for page in pages[:2]] == [(False, 1), (True, 1)] and "Short." in pages[0], pages
        assert [any(name in page for page in pages[number]) for number, name in ((2, "Below"), (3, "Two"))] == [True, True]
        assert Docx(editable).files["word/document.xml"].count(b"<w:titlePg/>") == 1 and Docx(editable).files["word/document.xml"].count(b'w:type="page"') == 3
        # Long words of your own go over some lines, and leave room for the description.
        assert "Description" in bills[3]
        example(kscript, root)
        opened = lambda data: zipfile.ZipFile(io.BytesIO(data)).testzip() is None
        readmes(kscript, root, ("invoice", "word", "zip"), {"docx": lambda data: Docx(data).notes is not None, "zip": opened})
        if args.reader:
            path = root / "sample.docx"
            path.write_bytes(made["sample"])
            code = "import docx, sys; made = docx.Document(sys.argv[1]); print(len(made.tables), len(made.inline_shapes), made.core_properties.title)"
            said = subprocess.run([args.reader, "-c", code, str(path)], capture_output=True, text=True, check=True).stdout.split(None, 2)
            assert [int(said[0]) > 3, said[1], said[2].strip()] == [True, "3", "Birds of May"], said
    print("Checked archives, Word files, invoices and hostile text")


if __name__ == "__main__":
    main()
