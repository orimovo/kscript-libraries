"""Small pictures and a font for the tests of documents, made here so that no licence is needed."""

import struct
import zlib

LETTERS = "".join(map(chr, range(32, 127))) + "\xa0•–—áéíóúýčďěňřšťůžÁŽαβ≤🦉"


def _tables(kind, tables):
    head = kind + struct.pack(">HHHH", len(tables), 0, 0, 0)
    at, body = 12 + 16 * len(tables), b""
    for name, data in sorted(tables.items()):
        head += name + struct.pack(">III", 0, at + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    return head + body


def _letters(form, points):
    if form == 12:
        groups = b"".join(struct.pack(">III", point, point, i) for i, point in enumerate(points, 1))
        return struct.pack(">HHIII", 12, 0, 16 + len(groups), 0, len(points)) + groups
    ends = [point for point in points if point < 0xFFFF] + [0xFFFF]
    deltas = [(i - point) % 65536 for i, point in enumerate(ends, 1)][:-1] + [1]
    count = len(ends)
    row = lambda values: struct.pack(f">{count}H", *values)
    body = struct.pack(">HHHH", count * 2, 0, 0, 0) + row(ends) + b"\0\0" + row(ends) + row(deltas) + row([0] * count)
    return struct.pack(">HHH", 4, 6 + len(body), 0) + body


def font(form=4, letters=LETTERS, kind=b"\0\1\0\0", allowed=0, without=(), name="Boxes"):
    """A TrueType font whose letters are boxes, with a width of 500 or, for capitals, 700."""
    points = sorted(map(ord, letters))
    count = len(points) + 1
    box = struct.pack(">hhhhh", 1, 50, 0, 400, 700) + struct.pack(">HH", 3, 0) + b"\1" * 4 + struct.pack(">8h", 50, 350, 0, -350, 0, 0, 700, 0) + b"\0\0"
    form_ = _letters(form, points)
    label = name.encode("utf-16-be")
    tables = {
        b"head": struct.pack(">IIIIHH16x4hHHhhh", 65536, 0, 0, 0x5F0F3CF5, 0, 1000, 50, 0, 400, 700, 0, 8, 2, 1, 0),
        b"hhea": struct.pack(">Ihhh22xhH", 65536, 800, -200, 0, 0, count),
        b"maxp": struct.pack(">IH26x", 65536, count),
        b"OS/2": struct.pack(">HhHHH", 4, 500, 400, 5, allowed) + b"\0" * 86,
        b"hmtx": struct.pack(">Hh", 500, 50) + b"".join(struct.pack(">Hh", 700 if chr(p).isupper() else 500, 50) for p in points),
        b"cmap": struct.pack(">HHHHI", 0, 1, 3, 10 if form == 12 else 1, 12) + form_,
        b"glyf": box * count,
        b"loca": struct.pack(f">{count + 1}I", *(i * len(box) for i in range(count + 1))),
        b"name": struct.pack(">HHHHHHHHH", 0, 1, 18, 3, 1, 1033, 6, len(label), 0) + label,
        b"post": struct.pack(">Ii24x", 0x30000, 0),
    }
    return _tables(kind, {key: value for key, value in tables.items() if key.decode() not in without})


def png(kind=2, interlaced=0, palette=b"", size=(4, 3)):
    """`kind` is 0 for grey, 2 for colour, 3 for a palette, 4 and 6 with transparency."""
    width, height = size
    depth = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[kind]
    rows = b"".join(b"\0" + bytes((x * 40 + y * 20 + c) % (4 if kind == 3 else 256) for x in range(width) for c in range(depth)) for y in range(height))

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    colours = chunk(b"PLTE", palette or bytes(range(12))) if kind == 3 else b""
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, kind, 0, 0, interlaced))
            + colours + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def jpeg(colours=1):
    """Eight grey points a side, or the head of a picture with more colours."""
    parts = b"".join(bytes((i, 0x11, 0)) for i in range(1, colours + 1))
    table = lambda kind, sizes, values: struct.pack(">BHB", 0xC4, 2 + 17 + len(values), kind) + bytes(sizes + [0] * (16 - len(sizes))) + values
    scan = b"".join(bytes((i, 0)) for i in range(1, colours + 1))
    return (b"\xff\xd8\xff\xdb" + struct.pack(">HB", 67, 0) + b"\1" * 64
            + b"\xff\xc0" + struct.pack(">HBHHB", 8 + len(parts), 8, 8, 8, colours) + parts
            + b"\xff" + table(0, [0, 1], b"\0") + b"\xff" + table(16, [0, 1], b"\0")
            + b"\xff\xda" + struct.pack(">HB", 6 + len(scan), colours) + scan + b"\0\x3f\0" + b"\x0f\xff\xd9")
