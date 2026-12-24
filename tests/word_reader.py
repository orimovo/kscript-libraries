"""A strict reader of Word files: it raises on anything that Word would repair or that a text could have put there."""

import io
from pathlib import Path
import re
import sys
import zipfile

# tests/xml.py stands in front of the module of Python here.
_paths, sys.path = sys.path, [path for path in sys.path if Path(path).resolve() != Path(__file__).resolve().parent]
from xml.etree import ElementTree
sys.path = _paths

MAIN = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MATH = "http://schemas.openxmlformats.org/officeDocument/2006/math"
LINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/"
TYPES = "application/vnd.openxmlformats-officedocument.wordprocessingml."
# The children of some elements have one order in the schema.
ORDER = {name: words.split() for name, words in {
    "pPr": "pStyle keepNext keepLines pageBreakBefore widowControl numPr pBdr shd tabs spacing ind contextualSpacing jc outlineLvl rPr sectPr",
    "rPr": "rStyle rFonts b bCs i iCs strike noProof color sz szCs u vertAlign lang",
    "tblPr": "tblStyle tblW jc tblInd tblBorders tblLayout tblCellMar tblLook",
    "tcPr": "tcW gridSpan tcBorders shd tcMar vAlign",
    "trPr": "cantSplit tblHeader",
    "sectPr": "footerReference headerReference pgSz pgMar titlePg",
    "style": "name basedOn next semiHidden qFormat pPr rPr tblPr tblStylePr",
    "lvl": "start numFmt pStyle suff lvlText lvlJc pPr rPr",
}.items()}
FIELDS = r'PAGE|NUMPAGES|SEQ (Table|Figure|Equation) \\\* ARABIC|(PAGEREF|REF) \w+( \\r)? \\h|TOC \\o "1-[1-6]" \\h \\z \\u'


def w(name):
    return f"{{{MAIN}}}{name}"


class Docx:
    def __init__(self, data):
        pack = zipfile.ZipFile(io.BytesIO(data))
        assert pack.testzip() is None
        self.files = {info.filename: pack.read(info) for info in pack.infolist()}
        assert len(self.files) == len(pack.infolist()) and list(self.files)[0] == "[Content_Types].xml"
        self.dates = {info.date_time for info in pack.infolist()}
        self.parts = {name: self.parsed(name) for name in self.files if name.endswith((".xml", ".rels"))}
        self.kinds()
        self.links = {name: self.relations(name) for name in self.files if name.endswith(".rels")}
        assert list(self.links["_rels/.rels"].values())[0][1] == "word/document.xml"
        self.reached()
        self.body = self.parts["word/document.xml"].find(w("body"))
        self.styles = self.known("styles", "style", "styleId")
        self.lists = self.known("numbering", "num", "numId")
        assert self.lists and all(num.find(w("abstractNumId")).get(w("val")) in self.known("numbering", "abstractNum", "abstractNumId") for num in self.parts["word/numbering.xml"].iter(w("num")))
        self.notes = [note for note in self.parts["word/footnotes.xml"].iter(w("footnote")) if note.get(w("type")) is None] if "word/footnotes.xml" in self.parts else []
        for name in self.parts:
            if name.startswith("word/") and name.endswith(".xml"):
                self.checked(name)
        self.marks()

    def parsed(self, name):
        text = self.files[name].decode("utf-8")
        assert text.startswith("<?xml ") and "<!" not in text and text.count("<?") == 1, name
        return ElementTree.fromstring(text)

    def kinds(self):
        kinds = self.parts["[Content_Types].xml"]
        usual = {one.get("Extension"): one.get("ContentType") for one in kinds.iter(f"{{{PACKAGE}content-types}}Default")}
        own = {one.get("PartName"): one.get("ContentType") for one in kinds.iter(f"{{{PACKAGE}content-types}}Override")}
        assert own["/word/document.xml"] == TYPES + "document.main+xml" and all(name[1:] in self.files for name in own), own
        for name in self.files:
            kind = own.get("/" + name, usual.get(name.rpartition(".")[2]))
            assert kind and "macro" not in kind.lower() and "vba" not in name.lower(), name
            assert not name.startswith("word/") or name.endswith(".rels") or "media" in name or "/" + name in own, name

    def relations(self, name):
        folder = name.partition("_rels/")[0]
        found = {}
        for one in self.parts[name].iter(f"{{{PACKAGE}relationships}}Relationship"):
            kind, target, outside = one.get("Type").rpartition("/")[2], one.get("Target"), one.get("TargetMode") == "External"
            assert one.get("Id") not in found
            if outside:
                assert kind == "hyperlink" and re.match(r"(https?://|mailto:)", target) and not re.search(r"[\s<>\"]", target), target
            else:
                assert folder + target in self.files, target
            found[one.get("Id")] = (kind, target)
        return found

    def reached(self):
        aims = {name.partition("_rels/")[0] + target for name, links in self.links.items() for _, target in links.values()}
        assert all(name in aims or name.endswith(".rels") or name == "[Content_Types].xml" for name in self.files), aims

    def known(self, part, name, key):
        found = [one.get(w(key)) for one in self.parts[f"word/{part}.xml"].findall(w(name))]
        assert len(set(found)) == len(found), found
        return set(found)

    def checked(self, name):
        links = self.links.get(f"word/_rels/{name.partition('/')[2]}.rels", {})
        open_fields = 0
        for one in self.parts[name].iter():
            space, _, tag = one.tag[1:].partition("}")
            if space == MAIN and tag in ORDER:
                places = [ORDER[tag].index(child.tag.partition("}")[2]) for child in one]
                assert places == sorted(places), (tag, [child.tag for child in one])
                assert len(set(places)) == len(places) or tag == "style", places
            if tag in ("pStyle", "rStyle", "tblStyle", "basedOn", "next"):
                assert one.get(w("val")) in self.styles, one.attrib
            if tag == "numPr" and one.find(w("numId")) is not None:
                assert one.find(w("numId")).get(w("val")) in self.lists | {"0"}
            if tag == "tc":
                assert one[-1].tag == w("p")
            if tag == "tr":
                table = next(table for table in self.parts[name].iter(w("tbl")) if one in table)
                assert len(one.findall(w("tc"))) == len(table.find(w("tblGrid")))
            if tag == "footnoteReference":
                assert 1 <= int(one.get(w("id"))) <= len(self.notes)
            if tag == "instrText":
                assert re.fullmatch(FIELDS, one.text.strip()), one.text
            if tag == "fldSimple":
                assert re.fullmatch(FIELDS, one.get(w("instr")).strip()), one.attrib
            if tag == "fldChar":
                open_fields += {"begin": 1, "separate": 0, "end": -1}[one.get(w("fldCharType"))]
                assert open_fields >= 0
            for key, value in one.attrib.items():
                if key.startswith("{" + LINK):
                    assert value in links, value
        assert open_fields == 0

    def marks(self):
        main = self.parts["word/document.xml"]
        starts = {one.get(w("id")): one.get(w("name")) for one in main.iter(w("bookmarkStart"))}
        ends = [one.get(w("id")) for one in main.iter(w("bookmarkEnd"))]
        assert sorted(starts) == sorted(ends) and len(set(starts.values())) == len(starts) == len(ends)
        assert all(re.fullmatch(r"[A-Za-z_]\w{0,39}", name) for name in starts.values()), starts
        aims = {one.get(w("anchor")) for part in self.parts.values() for one in part.iter(w("hyperlink"))} - {None}
        aims |= {word for part in self.parts.values() for one in part.iter(w("instrText")) for word in re.findall(r"REF (\w+)", one.text)}
        aims |= {one.get(w("instr")).split()[1] for part in self.parts.values() for one in part.iter(w("fldSimple"))}
        assert aims <= set(starts.values()), aims - set(starts.values())
        ids = [one.get("id") for one in main.iter() if one.tag.endswith("}docPr")]
        assert len(set(ids)) == len(ids)

    def words(self, part="document"):
        """What a part says, a line for each paragraph."""
        def said(paragraph):
            return "".join({w("t"): one.text or "", w("br"): "\n", w("tab"): "" if one.attrib else "\t", f"{{{MATH}}}t": one.text or ""}.get(one.tag, "") for one in paragraph.iter())
        return "\n".join(said(paragraph) for paragraph in self.parts[f"word/{part}.xml"].iter(w("p")))

    def shape(self, part="document"):
        """The elements of a part, without its words."""
        return [one.tag.partition("}")[2] for one in self.parts[f"word/{part}.xml"].iter()]

    def property(self, name):
        found = [one.text for one in self.parts["docProps/core.xml"] if one.tag.endswith("}" + name)]
        return found[0] if found else None
