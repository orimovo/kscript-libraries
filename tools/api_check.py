"""Refuse a change after which an old call still builds and does something else.

  api_check.py [--base REF] [--head REF]

Compares each exported function of HEAD with the last released catalogue, the
highest catalog/RUN.ATTEMPT tag. It reads signatures, not bodies. To change what
a call means, give the function a new name or the argument a new type, so that
old calls do not build.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CALLABLE = ("fn", "modifier")
OPEN, CLOSE = "([{<", ")]}>"
CATALOGUE = re.compile(r"catalog/([1-9][0-9]*)[.]([1-9][0-9]*)")
# Old values of another type that a parameter of this type takes as well.
TAKES_ALL = ("any", "value")
# A type that no text is, so a new one of these refuses old text and the reverse.
NOT_TEXT = ("int", "float", "decimal", "bool", "duration", "bytes", "list", "map")
NUMBERS = ("int", "float", "decimal")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout


def last_catalogue(tags):
    found = [(int(m[1]), int(m[2]), tag) for tag in tags if (m := CATALOGUE.fullmatch(tag))]
    if not found:
        raise ValueError("No catalog/RUN.ATTEMPT tag. Fetch the tags, or pass --base")
    return max(found)[2]


def packages(repo, ref):
    """{slug: [source of each file of the public surface]}"""
    names = git(repo, "ls-tree", "-r", "--name-only", ref, "libraries", "providers").splitlines()
    found = {}
    for path in names:
        parts = path.split("/")
        if len(parts) != 3 or not parts[1].startswith("kscript-") or parts[2] != "kscript.json":
            continue
        folder, slug = "/".join(parts[:2]), parts[1].removeprefix("kscript-")
        manifest = json.loads(git(repo, "show", f"{ref}:{path}"))
        files = ["src/index.kscript", *manifest.get("parts", [])]
        found[slug] = [git(repo, "show", f"{ref}:{folder}/{f}")
                       for f in files if f"{folder}/{f}" in names]
    return found


def scan(text, i):
    """The end of the string, comment or pattern that starts at i, or None."""
    if text.startswith("//", i):
        end = text.find("\n", i)
        return len(text) if end < 0 else end
    if text.startswith("```", i):
        return text.index("```", i + 3) + 3
    if text[i] in "\"'`":
        j = i + 1
        while text[j] != text[i]:
            j += 2 if text[j] == "\\" else 1
        return j + 1
    # A pattern literal stands where a value starts: after ':', '=', '(' or ','.
    if text[i] == "/" and re.search(r"[:=(,]\s*$", text[max(0, i - 20):i]):
        j = i + 1
        while text[j] not in "/\n":
            j += 2 if text[j] == "\\" else 1
        return j + 1
    return None


def walk(text, start):
    """Yield (index, character, depth before it) of the code from start, skipping strings."""
    depth, i = 0, start
    while i < len(text):
        end = scan(text, i)
        if end is not None:
            yield i, '"', depth
            i = end
            continue
        c = text[i]
        if c == ">" and i and text[i - 1] in "=-":
            yield i, c, depth
        else:
            yield i, c, depth
            if c in OPEN:
                depth += 1
            elif c in CLOSE:
                depth -= 1
        i += 1


def closing(text, start):
    """The index of the bracket that closes the one at start."""
    for i, c, depth in walk(text, start):
        if c in CLOSE and depth == 1 and not (c == ">" and text[i - 1] in "=-"):
            return i
    raise ValueError("unclosed bracket")


def strip_comments(text):
    out, i = [], 0
    while i < len(text):
        end = scan(text, i)
        if end is not None:
            if not text.startswith("//", i):
                out.append(text[i:end])
            i = end
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def squash(text):
    return re.sub(r"\s+", " ", strip_comments(text)).strip()


def split(text, separator=","):
    parts, last = [], 0
    for i, c, depth in walk(text, 0):
        if c == separator and depth == 0:
            parts.append(text[last:i])
            last = i + 1
    parts.append(text[last:])
    return [p.strip() for p in parts if p.strip()]


def parameter(text):
    default = None
    for i, c, depth in walk(text, 0):
        if c == "=" and depth == 0 and text[i + 1:i + 2] != ">":
            text, default = text[:i].strip(), text[i + 1:].strip()
            break
    head, _, kind = text.partition(":")
    words = head.split()
    name = words[-1] if words else ""
    return {"name": name.rstrip("?"), "optional": name.endswith("?"), "modifiers": words[:-1],
            "type": kind.strip(), "default": default}


def end_of_return(text, i):
    """text[i:] follows ')'. The index where the body starts."""
    j = re.compile(r"\s*").match(text, i).end()
    if text.startswith(":", j):
        j = re.compile(r"\s*").match(text, j + 1).end()
        if text.startswith("{", j):
            j = closing(text, j) + 1
    for k, c, depth in walk(text, j):
        if depth == 0 and (c == "{" or text.startswith("=>", k)):
            return k
    return len(text)


def declarations(source):
    for match in re.finditer(r"^export +(sealed +)?([a-z]+) +([A-Za-z_0-9]+)", source, re.M):
        kind, name, i = match[2], match[3], match.end()
        if kind in CALLABLE:
            generics = ""
            if source[i] == "<":
                end = closing(source, i)
                generics, i = squash(source[i:end + 1]), end + 1
            i = source.index("(", i)
            end = closing(source, i)
            params = [parameter(squash(p)) for p in split(strip_comments(source[i + 1:end]))]
            body = end_of_return(source, end + 1)
            returns = squash(source[end + 1:body]).lstrip(":").strip()
            yield kind, name, {"generics": generics, "params": params, "returns": returns}
        elif kind in ("interface", "struct", "enum", "error"):
            start = source.index("{", i)
            end = closing(source, start)
            inside = strip_comments(source[start + 1:end])
            # Members are separated by commas or new lines.
            members = [squash(m) for line in split(inside) for m in split(line, "\n")]
            yield kind, name, {"head": squash(source[i:start]), "members": [m for m in members if m]}
        else:
            line = source.find("\n", i)
            text = source[i:line if line > 0 else len(source)]
            if text.count("{") > text.count("}"):
                text = source[i:closing(source, source.index("{", i)) + 1]
            yield kind, name, {"head": squash(text)}


def surface(sources):
    functions, types = {}, {}
    for text in sources:
        for kind, name, body in declarations(text):
            if kind in CALLABLE:
                first = body["params"][:1]
                receiver = first[0]["type"] if first and first[0]["name"] == "self" else ""
                functions.setdefault((name, receiver), []).append(body)
            else:
                types[(kind, name)] = body
    return functions, types


def show(name, body):
    def one(p):
        text = " ".join([*p["modifiers"], p["name"] + ("?" if p["optional"] else "")])
        text += f": {p['type']}" if p["type"] else ""
        return text + (f" = {p['default']}" if p["default"] is not None else "")

    return f"{name}({', '.join(map(one, body['params']))})"


def still_takes(old, new):
    """Whether a value written for the type `old` may also build for `new`."""
    if old == new or new in TAKES_ALL or not old or not new:
        return True
    if old in [part.strip() for part in new.split("|")]:
        return True
    plain = [kind.split("<")[0].rstrip("?") for kind in (old, new)]
    if all(kind in NUMBERS for kind in plain):
        return True
    # Two named types may both be text: `redis.Key` takes a string literal.
    return not any(kind in NOT_TEXT for kind in plain)


def reasons(old, new):
    """Why a call written for `old` may build for `new` and mean something else."""
    found = []
    before = [p for p in old["params"] if p["name"] != "self"]
    after = [p for p in new["params"] if p["name"] != "self"]
    for place, (was, now) in enumerate(zip(before, after), 1):
        if was["name"] != now["name"] and still_takes(was["type"], now["type"]):
            found.append(f"argument {place} was {was['name']}, is now {now['name']}")
    later = {p["name"]: p for p in after}
    for was in before:
        now = later.get(was["name"])
        # Without a default the old call that left it out does not build.
        omitted = now and (now["default"] is not None or now["optional"])
        if omitted and was["default"] is not None and now["default"] != was["default"]:
            found.append(f"a call without {was['name']} had {was['default']}, "
                         f"now has {now['default']}")
    return found


def broken(old, new):
    """Lines for every function of a package that both have."""
    lines = []
    for slug in sorted(set(old) & set(new)):
        was, now = surface(old[slug])[0], surface(new[slug])[0]
        for key in sorted(set(was) & set(now)):
            for before in was[key]:
                # One of several forms of a name has to keep the old meaning.
                results = [reasons(before, after) for after in now[key]]
                if all(results):
                    name = key[0]
                    lines.append(f"kscript/{slug} {name}: {'; '.join(results[0])}\n"
                                 f"  before {show(name, before)}\n"
                                 f"  after  {show(name, now[key][0])}")
    return lines


def main(argv=None, repo=ROOT):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)
    base = args.base or last_catalogue(git(repo, "tag", "--list", "catalog/*").split())
    lines = broken(packages(repo, base), packages(repo, args.head))
    if not lines:
        print(f"No old call changes its meaning since {base}")
        return 0
    print(f"Since {base}, old calls of these still build and may do something else:\n")
    print("\n".join(lines))
    print("\nGive the function a new name or the argument a new type, so that old calls "
          "do not build.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
