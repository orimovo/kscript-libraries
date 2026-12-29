"""Writes the Unicode tables of src/index.kscript from the data of Python:
python3 -B libraries/kscript-unicode/tools/generate.py
"""

from pathlib import Path
import unicodedata

# Kept short, so that a line of the file stays readable.
PER_LINE = 120


def text(name, comment, rows):
    """A function that gives `rows` joined with `;`, written over many lines."""
    joined = ";".join(rows)
    pieces = [joined[at:at + PER_LINE] for at in range(0, len(joined), PER_LINE)] or [""]
    # A list: a chain of `+` this long is too deep to parse.
    body = ",\n".join(f'    "{piece}"' for piece in pieces)
    return f"// {comment}\nfn {name}(): string => [\n{body}\n    ]->join(\"\")\n"


def main():
    every = [point for point in range(0x110000) if not 0xD800 <= point < 0xE000]
    canonical, compatibility, excluded, classes = [], [], [], []
    for point in every:
        value = unicodedata.combining(chr(point))
        if value:
            if classes and classes[-1][1] == point - 1 and classes[-1][2] == value:
                classes[-1][1] = point
            else:
                classes.append([point, point, value])
        parts = unicodedata.decomposition(chr(point)).split()
        if not parts:
            continue
        compatible = parts[0].startswith("<")
        numbers = [str(int(part, 16)) for part in parts[compatible:]]
        (compatibility if compatible else canonical).append(f"{point}={' '.join(numbers)}")
        # A pair that NFC does not put together again.
        if not compatible and len(numbers) == 2:
            first, second = (chr(int(number)) for number in numbers)
            if unicodedata.normalize("NFC", first + second) != chr(point):
                excluded.append(str(point))
    tables = "\n".join([
        f"// Made by tools/generate.py from Unicode {unicodedata.unidata_version}. Do not edit.\n",
        text("canonical", "`point=parts` of each canonical decomposition.", canonical),
        text("compatibility", "`point=parts` of each compatibility decomposition.", compatibility),
        text("excludedPoints", "Pairs that are not put together again.", excluded),
        text("classes", "`first;last;class` of each run with one combining class.",
             [";".join(map(str, row)) for row in classes]),
    ])
    path = Path(__file__).resolve().parents[1] / "src" / "index.kscript"
    code = path.read_text(encoding="utf-8").partition("// Made by tools/generate.py")[0]
    path.write_text(code.rstrip() + "\n\n" + tables, encoding="utf-8", newline="\n")
    print(len(canonical), len(compatibility), len(excluded), len(classes))


if __name__ == "__main__":
    main()
