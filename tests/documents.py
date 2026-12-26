"""Documents and their PDF files: the pages, what a program does with a file, and broken input.

Run with python3 -B tests/documents.py /path/to/kscript. Uses loopback only.
Add --update after a wanted change of the layout, look at the pages in a PDF
reader, and read the changes in tests/fixtures/documents/*.txt.
"""

import argparse
import base64
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from document_files import font, jpeg, png
from local_packages import LIBRARIES, application
from pdf_reader import Pdf
from static_files import fetch, listening

TESTS = Path(__file__).resolve().parent
FIXTURES = TESTS / "fixtures/documents"
MARKUP = r"""* # "><script>x</script> <!-- &amp; ]]> \write18{ls} $x$ %} `a` ~~b~~ [c](javascript:d) | e_f_ '^~g"""
MARKS = ") Tj ET /F1 \\\\ (( >> endobj << /OpenAction 1 0 R >> stream \\\\) %"
# The same mark wherever a caller can put a text.
HOSTILE = '''import "kscript/document" as document
import "kscript/io" as io
import "kscript/pdf" as pdf

let mark = "MARK"
let photo = io.readBytes("photo.jpg")
let part = document.part()->heading(mark)->text([mark, document.bold(mark), document.note(mark), document.link(mark, "https://example.org/)>>/JS(a)")])
    ->list([mark])->table([mark], [[mark]], caption: mark)->quote(mark, by: mark)->code(mark)
    ->picture(photo, alt: mark, caption: mark, path: mark)->markdown("\\{a\\}", {a: mark})
let doc = document.new(title: mark, author: mark, date: mark, subject: mark, keywords: mark, header: mark, footer: mark, subtitle: mark, abstract: mark)->contents(title: mark)->add(part)
io.replaceBytes("hostile.pdf", pdf.bytes(doc))
io.replaceBytes("columns.pdf", pdf.bytes(document.new(paper: a5)->table(["Zwischensummenberechnung", "b"], (0..3)->map(fn(i): list => ["x", "word "->repeat(28)]))))
io.replaceBytes("large.pdf", pdf.bytes(document.new()->heading("Many")->contents()->table(["a", "b", "c"], (0..1200)->map(fn(i) => ["Row {i}", i, document.bold("b")]))))
'''
# One document with a harmless word and with marks of every format in its place.
FORMATS = '''import "kscript/document" as document
import "kscript/io" as io

fn made(mark: string): document.Document {
    let photo = io.readBytes("photo.jpg")
    let part = document.part()->heading(mark, id: "a")->text([mark, " ", document.bold(mark), " ", document.mono(mark), document.note(mark), " ", document.link(mark, "https://example.org/a?b=c&d=%22(e)"), document.ref("a")])
        ->list([mark])->table([mark], [[mark]], caption: mark)->quote(mark, by: mark)->code(mark)
        ->picture(photo, alt: mark, caption: mark)->picture(photo, alt: mark, path: mark)->markdown("**\\{a\\}** and `\\{a\\}`", {a: mark})
    return document.new(title: mark, author: mark, date: mark, subject: mark, keywords: mark, header: '{title}', footer: 'Page {page}: {author}', subtitle: mark, abstract: mark)->contents(title: mark)->add(part)
}

for name, mark in {plain: "word", marked: MARK} {
    let doc = made(mark)
    io.replaceText(name + ".html", doc->toHtml())
    io.replaceText(name + ".md.html", document.new()->markdown(doc->toMarkdown())->toHtml())
    io.replaceText(name + ".tex", doc->toLatex())
    io.replaceText(name + ".txt", doc->toText())
}
'''
SITE = '''import "kscript/document" as document
import "kscript/pdf" as pdf
import "kscript/routes" as routes
import "kscript/web" as web

fn invoice(id: int): web.Response => routes.bytes(pdf.bytes(document.new(title: "Invoice {id}")), "Invoice {id}.pdf")
fn shown(id: int): web.Response => routes.bytes(pdf.bytes(document.new(title: "Invoice {id}")), "Invoice {id}.pdf", show: true)

routes {
    get("/invoices/:id", invoice)
    get("/shown/:id", shown)
}
'''
MAIL = '''import "kscript/document" as document
import "kscript/mail" as mail
import "kscript/pdf" as pdf

let made = pdf.bytes(document.new(title: "Invoice 7"))
let note = mail.compose(to: "ann@books.test", subject: "Your invoice", text: "Hi")->attach("Invoice 7.pdf", made)
let files = note.files
echo files.length == 1 and files[0].data == made ? made->toBase64() : ""
'''
SAVE = '''import "kscript/document" as document
import "kscript/io" as io
import "kscript/pdf" as pdf

let made = pdf.bytes(document.new(title: "New"))
'''
# What each broken file is refused for.
FILES = '''import "kscript/document" as document
import "kscript/io" as io
import "kscript/pdf" as pdf

fn told(name: string): string {
    let data = io.readBytes(name)
    try {
        if name->endsWith(".ttf") { return "{pdf.bytes(document.new(title: "Žluť 🦉"), font: pdf.font(data)).length > 0}" }
        return "{pdf.bytes(document.new()->picture(data, alt: "a")).length > 0}"
    } catch pdf.FontError as err { return err.reason
    } catch pdf.PictureError as err { return err.kind
    } catch pdf.MissingGlyph as err { return err.characters == "🦉" ? "missing" : ""
    } catch document.DocumentError { return "document" }
}
echo io.list().items->map(.name)->filter(fn(name) => name->contains("_"))->map(fn(name) => "{name} " + told(name))->join("\\n")
'''


def broken():
    whole = font()
    # The owl of the title is only in the larger table of letters.
    return {
        "true_12.ttf": font(12), "missing_4.ttf": whole, "missing_true.ttf": font(kind=b"true"),
        "outlines_a.ttf": font(kind=b"OTTO"), "kind_a.ttf": font(kind=b"ttcf"), "kind_b.ttf": b"", "short_a.ttf": whole[:300],
        "licence_a.ttf": font(allowed=2), "table_a.ttf": font(without=("glyf",)), "letters_a.ttf": font().replace(b"\0\1\0\3\0\1", b"\0\1\0\1\0\0"),
        "missing_a.ttf": font(letters="Žluť ?" + "".join(map(chr, range(32, 127)))),
        "true_0.png": png(0), "true_2.png": png(2), "true_3.png": png(3), "true_1.jpg": jpeg(), "true_3.jpg": jpeg(3),
        "png_4.png": png(4), "png_6.png": png(6), "png_i.png": png(interlaced=1), "png_p.png": png(3, palette=bytes(900)), "png_s.png": png()[:45],
        "jpeg_4.jpg": jpeg(4), "document_a.jpg": jpeg()[:40], "document_b.png": b"GIF89a" + bytes(40), "document_c.png": b"",
    }


class Program:
    """One file of an application, on the VM and as a standalone program."""

    def __init__(self, kscript, app, entry):
        self.kscript, self.app, self.entry = kscript, app, entry

    def lock(self):
        # One lock belongs to one entry of the application.
        self.cli("lock", self.entry)

    def cli(self, *args, denied=None):
        done = subprocess.run([self.kscript, *args], cwd=self.app, capture_output=True, timeout=300)
        assert (done.returncode != 0) == (denied is not None), (args, done.stdout[:3000], done.stderr[:900])
        answer = json.loads(done.stdout)
        if denied:
            assert answer["diagnostics"][0]["code"] == denied, answer
        return answer.get("result")

    def run(self, *grants, denied=None):
        self.lock()
        answer = self.cli("run", self.entry, *grants, "--locked", denied=denied)
        return None if denied else answer["output"]

    def standalone(self, root, *grants):
        native = root / (self.entry.partition(".")[0] + (".exe" if os.name == "nt" else ""))
        self.lock()
        self.cli("build", self.entry, "--out", str(native), "--locked")
        done = subprocess.run([str(native), *grants], cwd=root, capture_output=True, timeout=300)
        assert done.returncode == 0, done
        return done.stdout.decode()


def pages(program, root, update):
    """The same file from both runtimes, and the pages as they are expected."""
    files = {"photo.jpg": jpeg(), "chart.png": png(3, size=(120, 80)), "font.ttf": font(), "bold.ttf": font(12, name="Thick")}
    made = []
    for name, start in (("vm", program.run), ("native", lambda *grants: program.standalone(root, *grants))):
        data = root / name
        data.mkdir()
        for file, content in files.items():
            (data / file).write_bytes(content)
        count = start("--read", str(data), "--edit", str(data))
        made.append([(data / file).read_bytes() for file in ("sample.pdf", "own-font.pdf")])
        assert int(count) == len(Pdf(made[-1][0]).pages)
    assert made[0] == made[1]
    for name, data in zip(("sample", "own-font"), made[0]):
        found, path = Pdf(data).outline_of(), FIXTURES / f"{name}.txt"
        if update:
            path.write_text(found, encoding="utf-8", newline="\n")
        expected = path.read_text(encoding="utf-8")
        differ = [pair for pair in zip(expected.split("\n"), found.split("\n")) if pair[0] != pair[1]]
        assert found == expected, (name, differ[:3])


def hostile(program, data):
    program.run("--read", str(data), "--edit", str(data))
    made = Pdf((data / "hostile.pdf").read_bytes())
    mark = MARKS.replace("\\\\", "\\")
    # As it was written, everywhere, and as nothing else. Lines may break in it.
    assert re.sub(r"\s", "", made.words()).count(re.sub(r"\s", "", mark)) == 22 + 2 * len(made.pages), made.words()
    assert made.title == mark and made.outline[0][0] == mark
    goals = {link[-1] for page in made.pages for link in page["links"]}
    assert "https://example.org/%29%3E%3E/JS%28a%29" in goals and not any("OpenAction" in goal for goal in goals), goals
    # A column is as wide as its longest word when the others have room.
    columns = Pdf((data / "columns.pdf").read_bytes())
    assert "Zwischensummenberechnung" in [run[1] for page in columns.pages for line in page["texts"] for run in line[2]]
    large = Pdf((data / "large.pdf").read_bytes())
    assert len(large.pages) > 9 and all(large.words(page).count("Row") > 9 for page in range(2, len(large.pages))), len(large.pages)
    # The head of a table is on each of its pages.
    assert all(len([line for line in page["texts"] if line[2][0][1] == "a"]) == 1 for page in large.pages[1:])


class Tags(HTMLParser):
    """The tags of a page with their attributes, and what is between them."""

    def __init__(self, page):
        super().__init__()
        self.tags, self.words, self.values = [], [], []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, [name for name, _ in attrs]))
        self.values += [value for _, value in attrs]

    def handle_endtag(self, tag):
        self.tags.append(tag)

    def handle_data(self, data):
        self.words.append(data)

    def handle_comment(self, data):
        raise AssertionError(data)


def formats(program, data):
    """Marks of a format in a text change no tag and no command of the file."""
    program.run("--read", str(data), "--edit", str(data))
    page = lambda name: Tags((data / name).read_text(encoding="utf-8"))
    for end in (".html", ".md.html"):
        plain, marked = page("plain" + end), page("marked" + end)
        # The Markdown reader takes no link to a heading that starts with a sign.
        shape = [[tag for tag in made.tags if end == ".html" or tag[0] != "a"] for made in (plain, marked)]
        assert shape[0] == shape[1], [pair for pair in zip(*shape) if pair[0] != pair[1]][:3]
        assert not any((value or "").startswith("javascript:") for value in marked.values), marked.values
    # The first words of a list or line would be marks there.
    assert MARKUP in "".join(page("marked.html").words) and MARKUP in page("marked.html").values
    commands = lambda name: re.findall(r"\\(?:[A-Za-z]+|.)|(?<!\\)[{}$%&#^_~]", (data / name).read_text(encoding="utf-8"))
    escapes = {"\\textbackslash", "\\textasciicircum", "\\textasciitilde", "\\textless", "\\textgreater", "\\textbar", "\\textquotedbl", "\\textasteriskcentered"}
    added = set(commands("marked.tex")) - set(commands("plain.tex"))
    assert added <= escapes | {"\\" + mark for mark in "{}$%&#_ "}, added


def saved(app, kscript, data):
    """A new file, and the old one again, each with its own permission."""
    fresh = Program(kscript, app, "fresh.kscript")
    over = Program(kscript, app, "over.kscript")
    path = data / "a.pdf"
    fresh.run(denied="KS_GRANT")
    assert not path.exists()
    fresh.run("--write", str(data))
    first = path.read_bytes()
    assert Pdf(first).title == "New"
    path.write_bytes(b"old")
    fresh.run("--write", str(data), denied="KS_EXISTS")
    over.run("--write", str(data), denied="KS_EDIT")
    assert path.read_bytes() == b"old"
    over.run("--edit", str(data))
    assert path.read_bytes() == first and [file.name for file in data.iterdir()] == ["a.pdf"]


def answered(kscript, app, root):
    Program(kscript, app, "site.kscript").lock()
    native = root / ("site.exe" if os.name == "nt" else "site")
    subprocess.run([kscript, "build", "site.kscript", "--out", str(native), "--locked"], cwd=app, check=True, capture_output=True)
    for command in ([kscript, "serve", "site.kscript", "--port", "0", "--locked"], [str(native), "--serve", "--listen", "127.0.0.1:0"]):
        with listening(command, app) as address:
            status, fields, body = fetch(address, "/invoices/7")
            assert (status, fields["content-type"]) == (200, "application/pdf") and Pdf(body).title == "Invoice 7"
            assert fields["content-disposition"] == 'attachment; filename="Invoice-7.pdf"', fields
            assert fetch(address, "/shown/8")[1]["content-disposition"].startswith("inline;")


def readmes(kscript, root, packages=("document", "pdf"), readers=None):
    """The examples of these READMEs, which wait for a later release in tests/readme_examples.py."""
    readers = {"pdf": lambda data: Pdf(data).pages} | (readers or {})
    for package in packages:
        text = (LIBRARIES / f"kscript-{package}/README.md").read_text(encoding="utf-8")
        for number, (_, code) in enumerate(re.findall(r"^(`{3,})kscript\n(.*?)^\1$", text, re.M | re.S), 1):
            names = re.findall(r'^import "kscript/([^"]+)"', code, re.M)
            app = application(root / f"{package}-{number}", names, {"main.kscript": code})
            data = app / "data"
            (data / "fonts").mkdir(parents=True)
            for name in ("Regular", "Bold"):
                (data / f"fonts/{name}.ttf").write_bytes(font(name=name))
            program = Program(kscript, app, "main.kscript")
            if "routes {" in code:
                program.lock()
                with listening([kscript, "serve", "main.kscript", "--port", "0", "--locked"], app) as address:
                    path = re.search(r'get\("(/\w+/)', code)[1]
                    status, fields, body = fetch(address, path + "7")
                    assert status == 200 and readers[fields["content-disposition"].strip('"').rpartition(".")[2]](body)
            else:
                writes = code.count("io.replaceBytes(")
                program.run(*(["--read", str(data), "--edit", str(data)] if writes else []))
                made = [path for path in data.iterdir() if path.is_file()]
                assert len(made) == writes and all(readers[path.suffix[1:]](path.read_bytes()) for path in made), code


def main():
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("--update", action="store_true")
    args = parser.parse_args()
    kscript = str(args.kscript.resolve(strict=True))
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        os.environ.update(KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")
        app = application(root / "app", ("component", "io", "mail", "pdf", "routes", "word"), {
            "sample.kscript": (FIXTURES / "sample.kscript").read_text(encoding="utf-8"),
            "hostile.kscript": HOSTILE.replace("MARK", MARKS), "formats.kscript": FORMATS.replace("MARK", json.dumps(MARKUP).replace("{", "\\{")), "files.kscript": FILES, "site.kscript": SITE, "mail.kscript": MAIL,
            "fresh.kscript": SAVE + 'io.writeBytes("a.pdf", made)\n', "over.kscript": SAVE + 'io.replaceBytes("a.pdf", made)\n',
            **{f"{name}.test.kscript": (TESTS / f"{name}.test.kscript").read_text(encoding="utf-8") for name in ("documents", "documents-citations", "documents-extras", "documents-tables", "documents-latex", "documents-latex-limits", "documents-limits", "documents-visitor", "pdf")},
        })
        for name in ("documents", "documents-citations", "documents-extras", "documents-tables", "documents-latex", "documents-latex-limits", "documents-limits", "documents-visitor", "pdf"):
            test = Program(kscript, app, f"{name}.test.kscript")
            assert test.run().strip() == test.standalone(root).strip() == name
        pages(Program(kscript, app, "sample.kscript"), root, args.update)
        data = root / "data"
        data.mkdir()
        (data / "photo.jpg").write_bytes(jpeg())
        hostile(Program(kscript, app, "hostile.kscript"), data)
        formats(Program(kscript, app, "formats.kscript"), data)
        for name, content in broken().items():
            (data / name).write_bytes(content)
        told = dict(line.split(" ") for line in Program(kscript, app, "files.kscript").run("--read", str(data)).split("\n") if line)
        assert told == {name: name.partition("_")[0] for name in broken()}, told
        sent = Program(kscript, app, "mail.kscript").run()
        assert Pdf(base64.b64decode(sent, validate=False)).title == "Invoice 7"
        (root / "files").mkdir()
        saved(app, kscript, root / "files")
        answered(kscript, app, root)
        readmes(kscript, root)
    print("Checked the pages of documents, their files, answers and mails, and broken input")


if __name__ == "__main__":
    main()
