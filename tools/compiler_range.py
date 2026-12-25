"""Check a library's optional "kscript" compiler range.

A port of `Version::satisfies` in kscript-lang src/version.rs. The CLI
enforces the same range with KS_PACKAGE_VERSION. Keep both in step.
"""
import re

IDENT = re.compile(r"[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*")


I64_MAX = 2**63 - 1


def _number(part):
    # The compiler parses an i64, so larger numbers are invalid there too.
    if not part.isascii() or not part.isdigit() or (len(part) > 1 and part[0] == "0") \
            or int(part) > I64_MAX:
        raise ValueError(f"Invalid version number {part!r}")
    return int(part)


def parse(text):
    text = text[1:] if text[:1] in ("v", "V") else text
    core, _, build = text.partition("+")
    if "+" in text and not IDENT.fullmatch(build):
        raise ValueError(f"Invalid version {text!r}")
    core, dash, pre = core.partition("-")
    if dash and (not IDENT.fullmatch(pre) or any(
            len(s) > 1 and s[0] == "0" and s.isdigit() for s in pre.split("."))):
        raise ValueError(f"Invalid version {text!r}")
    parts = core.split(".")
    if len(parts) != 3:
        raise ValueError(f"Invalid version {text!r}")
    return tuple(_number(p) for p in parts), pre


def _compare_pre(a, b):
    if not a or not b:
        return (not a) - (not b)
    xs, ys = a.split("."), b.split(".")
    for x, y in zip(xs, ys):
        if x.isdigit() and y.isdigit():
            x, y = x.lstrip("0"), y.lstrip("0")
            order = (len(x) > len(y)) - (len(x) < len(y)) or (x > y) - (x < y)
        elif x.isdigit() != y.isdigit():
            order = -1 if x.isdigit() else 1
        else:
            order = (x > y) - (x < y)
        if order:
            return order
    return (len(xs) > len(ys)) - (len(xs) < len(ys))


def compare(a, b):
    if a[0] != b[0]:
        return (a[0] > b[0]) - (a[0] < b[0])
    return _compare_pre(a[1], b[1])


def _matches(version, filt):
    rest = filt.lstrip("^~><=")
    op = filt[:len(filt) - len(rest)]
    rest = rest[1:] if rest[:1] in ("v", "V") else rest
    if "-" in rest or "+" in rest:
        low, given = parse(rest), 3
    else:
        parts, given, wild = [0, 0, 0], 0, False
        for i, part in enumerate(rest.split(".")):
            if i >= 3:
                raise ValueError(f"Invalid range {filt!r}")
            if part in ("x", "X", "*"):
                wild = True
                continue
            if wild:
                raise ValueError(f"Invalid range {filt!r}")
            parts[i] = _number(part)
            given += 1
        low = (tuple(parts), "")
    cmp = compare(version, low)

    def prefix(n):
        return version[0][:n] == low[0][:n]
    if op in ("", "="):
        return prefix(given) if given < 3 else cmp == 0
    if op == ">":
        return cmp > 0
    if op == ">=":
        return cmp >= 0
    if op == "<":
        return cmp < 0
    if op == "<=":
        return cmp <= 0
    if op == "~":
        return cmp >= 0 and prefix(min(given, 2))
    if op == "^":
        stable = next((i + 1 for i, p in enumerate(low[0]) if p), 3)
        return cmp >= 0 and prefix(min(given, stable))
    raise ValueError(f"Invalid range {filt!r}")


def satisfies(compiler, range_):
    """True when the compiler version meets the range. Invalid input raises."""
    # The compiler counts UTF-8 bytes. Python's split() also treats
    # \x1c-\x1f as spaces, which the compiler's split_whitespace does not.
    if not isinstance(range_, str) or not 1 <= len(range_.encode("utf-8")) <= 256 \
            or any("\x1c" <= c <= "\x1f" for c in range_):
        raise ValueError("A kscript range is 1 to 256 bytes without separators")
    version = parse(compiler)
    matched, budget = False, 1024
    for group in range_.split("||"):
        if not group.strip():
            raise ValueError(f"Invalid range {range_!r}")
        ok = True
        for filt in group.split():
            budget -= 1
            if budget < 0:
                raise ValueError("Range too long")
            ok &= _matches(version, filt)
        matched |= ok
    return matched


def next_satisfies(compiler, range_):
    """True when the next patch or minor release after this compiler meets the range."""
    (major, minor, patch), _ = parse(compiler)
    return any(satisfies(release, range_) for release in (f"{major}.{minor}.{patch + 1}", f"{major}.{minor + 1}.0"))
