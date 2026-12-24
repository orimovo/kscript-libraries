"""A strict reader of the PDF files that kscript/pdf writes, for the tests.

It refuses anything that kscript/pdf has no reason to write, so a text that
became an operator, an action or an object fails here.
"""

import re

SPACE = b" \n\r\t\f\0"
END = SPACE + b"()<>[]{}/%"
# Each operator with its number of operands.
OPERATORS = {b"Tz": 1, b"q": 0, b"Q": 0, b"cm": 6, b"re": 4, b"f": 0, b"g": 1, b"G": 1, b"rg": 3, b"RG": 3, b"w": 1,
             b"BT": 0, b"ET": 0, b"Tf": 2, b"Td": 2, b"Tm": 6, b"Tj": 1, b"TJ": 1, b"Tw": 1, b"Tr": 1, b"Ts": 1, b"Do": 1}
KEYS = set("""Type Pages Lang ViewerPreferences DisplayDocTitle Outlines PageMode Count Kids Producer CreationDate Author
Title Subject Keywords Font XObject Subtype BaseFont Encoding DescendantFonts ToUnicode CIDSystemInfo Registry Ordering
Supplement FontDescriptor CIDToGIDMap DW W FontName Flags FontBBox ItalicAngle Ascent Descent CapHeight StemV FontFile2
Length Length1 Width Height ColorSpace BitsPerComponent Filter DecodeParms Predictor Colors Columns Parent MediaBox
Resources Contents Annots Rect Border Dest A S URI First Last Prev Next Size Root Info""".split())
SYMBOL = {0x61: "α", 0x62: "β", 0xA3: "≤", 0xB3: "≥"}


class Name(str):
    pass


class Ref(int):
    pass


class Word(bytes):
    pass


class Reader:
    def __init__(self, data, at=0):
        self.data, self.at = data, at

    def peek(self):
        while self.at < len(self.data) and self.data[self.at] in SPACE:
            self.at += 1
        return self.data[self.at:self.at + 2]

    def value(self):
        two = self.peek()
        if two == b"<<":
            self.at += 2
            made = {}
            while self.peek() != b">>":
                key = self.value()
                assert isinstance(key, Name) and key not in made, (key, made)
                made[key] = self.value()
            self.at += 2
            return made
        if two[:1] == b"[":
            self.at += 1
            made = []
            while self.peek()[:1] != b"]":
                made.append(self.value())
            self.at += 1
            return made
        if two[:1] == b"(":
            return self.string()
        if two[:1] == b"<":
            end = self.data.index(b">", self.at)
            made = bytes.fromhex(self.data[self.at + 1:end].decode("ascii"))
            self.at = end + 1
            return made
        assert two[:1] not in (b")", b">", b"]", b"{", b"}", b"%"), (self.at, self.data[self.at - 60:self.at + 20])
        start = self.at
        self.at += 1
        while self.at < len(self.data) and self.data[self.at] not in END:
            self.at += 1
        word = self.data[start:self.at]
        if word[:1] == b"/":
            return Name(word[1:].decode("ascii"))
        if re.fullmatch(rb"-?\d+", word):
            ref = re.compile(rb" 0 R(?![A-Za-z])").match(self.data, self.at)
            if ref:
                self.at = ref.end()
                return Ref(int(word))
            return int(word)
        if re.fullmatch(rb"-?\d*\.\d+", word):
            return float(word)
        return {b"true": True, b"false": False, b"null": None}.get(word, Word(word))

    def string(self):
        made, depth = bytearray(), 0
        self.at += 1
        while True:
            byte = self.data[self.at]
            self.at += 1
            if byte == 0x5C:
                octal = re.compile(rb"[0-3][0-7][0-7]").match(self.data, self.at)
                if octal:
                    made.append(int(octal[0], 8))
                    self.at += 3
                else:
                    assert self.data[self.at] in b"()\\", self.data[self.at - 20:self.at + 5]
                    made.append(self.data[self.at])
                    self.at += 1
            elif byte == 0x28:
                raise AssertionError(("a bare (", self.data[self.at - 40:self.at + 5]))
            elif byte == 0x29:
                return bytes(made)
            else:
                made.append(byte)


def text_of(value):
    if value[:2] == b"\xfe\xff":
        return value[2:].decode("utf-16-be")
    assert value.isascii(), value
    return value.decode("ascii")


class Pdf:
    """`pages` has for each page its size, texts, boxes, pictures and links."""

    def __init__(self, data):
        self.data = data
        assert data.startswith(b"%PDF-1.7\n") and min(data[10:14]) > 127 and data.endswith(b"\n%%EOF\n")
        table = int(re.search(rb"startxref\n(\d+)\n%%EOF\n$", data)[1])
        head = re.compile(rb"xref\n0 (\d+)\n0000000000 65535 f \n").match(data, table)
        count, at = int(head[1]), head.end()
        self.objects, self.streams = {}, {}
        expected = 15
        for number in range(1, count):
            place = re.fullmatch(rb"(\d{10}) 00000 n \n", data[at:at + 20])
            # The objects follow one another, so nothing can hide between them.
            assert place and int(place[1]) == expected, (number, expected, place)
            expected = self.object(number, expected)
            at += 20
        assert expected == table and data[at:at + 8] == b"trailer\n"
        trailer = Reader(data, at + 8).value()
        assert trailer["Size"] == count and set(trailer) == {"Size", "Root", "Info"}
        self.root, self.info = self.objects[trailer["Root"]], self.objects[trailer["Info"]]
        self.reach(trailer)
        assert self.root["Type"] == "Catalog"
        tree = self.objects[self.root["Pages"]]
        assert tree["Count"] == len(tree["Kids"]) == len(set(tree["Kids"]))
        self.kids = tree["Kids"]
        self.fonts = {}
        self.pages = [self.page(number) for number in self.kids]
        self.outline = self.bookmarks(self.objects[self.root["Outlines"]], self.root["Outlines"]) if "Outlines" in self.root else []
        self.title = text_of(self.info.get("Title", b""))

    def object(self, number, at):
        head = b"%d 0 obj\n" % number
        assert self.data.startswith(head, at), self.data[at:at + 40]
        reader = Reader(self.data, at + len(head))
        value = reader.value()
        self.objects[number] = value
        at = reader.at
        if self.data.startswith(b"\nstream\n", at):
            at += 8
            self.streams[number] = self.data[at:at + value["Length"]]
            at += value["Length"]
            self.data.startswith(b"endstream", at) or self.data.startswith(b"\nendstream", at) or self.fail(number, at)
            at = self.data.index(b"endstream", at) + 9
        assert self.data.startswith(b"\nendobj\n", at), (number, self.data[at:at + 40])
        return at + 8

    def fail(self, number, at):
        raise AssertionError((number, self.data[at - 20:at + 20]))

    def reach(self, trailer):
        """Every key is a known one, every reference exists and every object is used."""
        found, waiting = set(), [trailer]
        while waiting:
            value = waiting.pop()
            if isinstance(value, Ref):
                assert value in self.objects, value
                if value not in found:
                    found.add(value)
                    waiting.append(self.objects[value])
            elif isinstance(value, dict):
                names = "Font" in value and set(value) <= {"Font", "XObject"}
                assert names or set(value) <= KEYS or all(re.fullmatch("[FI][0-9]+", key) for key in value), value
                assert "S" not in value or value["S"] == "URI", value
                waiting += value.values()
            elif isinstance(value, list):
                waiting += value
        assert found == set(self.objects), set(self.objects) - found

    def font(self, ref):
        if ref not in self.fonts:
            font = self.objects[ref]
            if font["Subtype"] == "Type0":
                assert font["Encoding"] == "Identity-H" and len(font["DescendantFonts"]) == 1
                map_ = self.streams[font["ToUnicode"]]
                map_ = b"".join(re.findall(rb"beginbfchar\n(.*?)endbfchar", map_, re.S))
                named = re.findall(rb"^<([0-9A-F]{4})> <([0-9A-F]+)>$", map_, re.M)
                made = {bytes.fromhex(a.decode()): bytes.fromhex(b.decode()).decode("utf-16-be") for a, b in named}
                # A shape of two characters, such as a space, says one of them.
                assert len(made) == len(named), named
                self.fonts[ref] = made
            else:
                assert font["Subtype"] == "Type1", font
                self.fonts[ref] = "Symbol" if font["BaseFont"] == "Symbol" else "cp1252"
        return self.fonts[ref]

    def decoded(self, code, font):
        if isinstance(font, dict):
            assert len(code) % 2 == 0
            return "".join(font[code[i:i + 2]] for i in range(0, len(code), 2))
        if font == "Symbol":
            return "".join(SYMBOL.get(byte, chr(byte)) for byte in code)
        return code.decode(font)

    def page(self, number):
        page = self.objects[number]
        assert page["Type"] == "Page" and page["Parent"] == self.root["Pages"]
        width, height = page["MediaBox"][2:]
        resources = self.objects[page["Resources"]]
        made = dict(size=(width, height), texts=[], boxes=[], pictures=[], links=[])
        inside = lambda x, y: -0.01 <= x <= width + 0.01 and -0.01 <= y <= height + 0.01
        reader = Reader(self.streams[page["Contents"]])
        operands, saved, text, font, x, y, words = [], 0, False, None, 0, 0, None
        # How letters are raised and stretched, which every line leaves as it was.
        shape = {b"Ts": 0, b"Tz": 100}
        while reader.peek():
            value = reader.value()
            if not isinstance(value, Word):
                operands.append(value)
                continue
            assert OPERATORS.get(value) == len(operands), (value, operands)
            if value in shape:
                shape[value] = operands[0]
            if value in (b"Td", b"ET"):
                assert shape == {b"Ts": 0, b"Tz": 100}, shape
            if value in (b"BT", b"ET"):
                assert text == (value == b"ET")
                text, x, y, words = not text, 0, 0, None
            elif value in (b"q", b"Q"):
                saved += 1 if value == b"q" else -1
                assert saved in (0, 1) and not text
            elif value == b"Tf":
                font = operands
            elif value in (b"Td", b"Tm"):
                assert text
                x, y = (x + operands[0], y + operands[1]) if value == b"Td" else operands[4:]
                assert value == b"Td" or operands[:4] == [1, 0, 0, 1], operands
                words = None
            elif value in (b"Tj", b"TJ"):
                assert text and inside(x, y), (x, y)
                pieces = operands[0] if value == b"TJ" else operands
                code = b"".join(piece for piece in pieces if isinstance(piece, bytes))
                said = self.decoded(code, self.font(resources["Font"][font[0]]))
                look = f"{self.objects[resources['Font'][font[0]]]['BaseFont']} {font[1]:g}"
                if words is None or words[0] != look:
                    # A new look in one line goes on in the same entry.
                    if words is None:
                        made["texts"].append((round(x, 1), round(y, 1), []))
                    words = [look, ""]
                    made["texts"][-1][2].append(words)
                words[1] += said
            elif value == b"re":
                assert inside(operands[0], operands[1]) and inside(operands[0] + operands[2], operands[1] + operands[3]), operands
                made["boxes"].append(tuple(round(n, 1) for n in operands))
            elif value == b"cm":
                assert saved == 1 and operands[1:3] == [0, 0]
                assert inside(*operands[4:]) and inside(operands[4] + operands[0], operands[5] + operands[3]), operands
                place = tuple(round(operands[i], 1) for i in (4, 5, 0, 3))
            elif value == b"Do":
                picture = self.objects[resources["XObject"][operands[0]]]
                assert picture["Subtype"] == "Image"
                made["pictures"].append((*place, f"{picture['Width']}x{picture['Height']}"))
            operands = []
        assert not operands and not saved and not text
        for ref in page.get("Annots", []):
            link = self.objects[ref]
            assert link["Subtype"] == "Link" and inside(*link["Rect"][:2]) and inside(*link["Rect"][2:]) and ("A" in link) != ("Dest" in link), link
            if "A" in link:
                goal = link["A"]["URI"].decode("ascii")
                assert re.match(r"(https?://|mailto:)", goal) and not re.search(r"[\s<>()\\]", goal.replace("\\", "")), goal
            else:
                goal = self.goal(link["Dest"])
            made["links"].append((*(round(n, 1) for n in link["Rect"]), goal))
        return made

    def goal(self, dest):
        assert dest[0] in self.kids and dest[1] == "XYZ", dest
        return f"page {self.kids.index(dest[0]) + 1} at {dest[3]:.1f}"

    def bookmarks(self, parent, number):
        made, ref, before = [], parent.get("First"), None
        while ref is not None:
            item = self.objects[ref]
            assert item["Parent"] == number and item.get("Prev") == before
            made.append((text_of(item["Title"]), self.goal(item["Dest"]), self.bookmarks(item, ref) if "First" in item else []))
            before, ref = ref, item.get("Next")
        assert before == parent.get("Last")
        return made

    def words(self, page=None):
        """What the pages say, line by line, in the order of the file."""
        pages = self.pages if page is None else [self.pages[page - 1]]
        return "\n".join("".join(words for _, words in line[2]) for made in pages for line in made["texts"])

    def outline_of(self):
        """The whole file as lines of text, to compare with an expected one."""
        lines = [f"title {self.title}"]

        def marks(items, depth):
            for title, goal, below in items:
                lines.append("  " * depth + f"bookmark {title} -> {goal}")
                marks(below, depth + 1)
        marks(self.outline, 0)
        for number, page in enumerate(self.pages, 1):
            lines.append(f"page {number} {page['size'][0]:g} x {page['size'][1]:g}")
            for x, y, w, h in page["boxes"]:
                lines.append(f"  box {x:g} {y:g} {w:g} {h:g}")
            for x, y, w, h, size in page["pictures"]:
                lines.append(f"  picture {x:g} {y:g} {w:g} {h:g} of {size}")
            for x, y, pieces in page["texts"]:
                lines.append(f"  {x:g} {y:g} " + " ".join(f"[{look}] {words}|" for look, words in pieces))
            for *box, goal in page["links"]:
                lines.append("  link " + " ".join(f"{n:g}" for n in box) + f" {goal}")
        return "\n".join(line.replace("\xa0", "\\u00a0") for line in lines) + "\n"
