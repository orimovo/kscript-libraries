"""Writes the Unicode tables of src/index.kscript from the data of Python:
python3 -B libraries/kscript-url/tools/generate.py

It holds what a domain name needs: which code points are marks, their combining
classes, the pairs that NFC puts together, and the code points that are never
seen or that a browser would write another way."""

from pathlib import Path
import unicodedata

# Default_Ignorable_Code_Point of Unicode's DerivedCoreProperties, which Python
# does not have: these are never seen, so no name may hold them.
UNSEEN = [point for first, last in [
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
    (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
] for point in range(first, last + 1)]


def mapped(point):
    """Whether a browser writes this small letter or sign another way, as UTS 46
    does: `¹` as `1`, `ﬁ` as `fi`. `ß` and the final sigma stay."""
    letter = chr(point)
    if letter.lower() != letter or letter in "ßς":
        return False
    return unicodedata.normalize("NFKC", letter.casefold()) != letter


def ranges(points):
    """Code points as `first, last` pairs."""
    found = []
    for point in points:
        if found and found[-1][1] == point - 1:
            found[-1][1] = point
        else:
            found.append([point, point])
    return found


def classes(points):
    """`first, last, class` of each run with one combining class."""
    found = []
    for point in points:
        value = unicodedata.combining(chr(point))
        if not value:
            continue
        if found and found[-1][1] == point - 1 and found[-1][2] == value:
            found[-1][1] = point
        else:
            found.append([point, point, value])
    return found


def listed(rows, per):
    values = [str(value) for row in rows for value in row]
    return ",\n".join("        " + ", ".join(values[at:at + per]) for at in range(0, len(values), per))


def main():
    every = [point for point in range(0x110000) if not 0xD800 <= point < 0xE000]
    marks = [p for p in every if unicodedata.category(chr(p)) in ("Mn", "Mc") and p not in UNSEEN]
    # Names are made small first, so only small forms are listed.
    changed = sorted({*UNSEEN, *(p for p in every if mapped(p))})
    pairs = []
    for point in every:
        parts = unicodedata.decomposition(chr(point)).split()
        if len(parts) != 2 or parts[0].startswith("<"):
            continue
        first, second = (int(part, 16) for part in parts)
        if unicodedata.normalize("NFC", chr(first) + chr(second)) == chr(point):
            pairs.append((first, second, point))
    tables = f"""// Made by tools/generate.py from Unicode {unicodedata.unidata_version}. Do not edit.

// The marks of Unicode that a name may hold, as `first, last` pairs.
fn marks(): list<int> => [
{listed(ranges(marks), 12)}
    ]

// The combining class of each mark that has one, as `first, last, class`.
fn classes(): list<int> => [
{listed(classes(every), 12)}
    ]

// The code points that are never seen or that a browser writes another way, as
// `first, last` pairs.
fn mapped(): list<int> => [
{listed(ranges(changed), 12)}
    ]

// The pairs that NFC puts together, as `first, second, result`.
fn pairs(): list<int> => [
{listed(pairs, 12)}
    ]
"""
    path = Path(__file__).resolve().parents[1] / "src" / "index.kscript"
    # The catalogue takes no import of a file of its own, so the tables stand at
    # the end of the entry.
    code = path.read_text(encoding="utf-8").partition("// Made by tools/generate.py")[0]
    path.write_text(code.rstrip() + "\n\n" + tables, encoding="utf-8", newline="\n")
    print(len(ranges(marks)), len(classes(every)), len(ranges(changed)), len(pairs))


if __name__ == "__main__":
    main()
