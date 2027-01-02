"""Run with python3 -B tests/io_files.py /path/to/kscript."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-io"
IMPORT = 'import "kscript/io" as io\n'
EDIT = ["--read", "data", "--edit", "data"]
NAMES = "a.txt b.TXT notes.md old/a.txt old/deep/c.log old/deep/ab.txt".split()

# A script, its flags, what it prints or its code, and the files it leaves
# when it changes any.
CASES = [
    ("echo io.readTextOrNull('none')\necho io.readTextOrNull('no/file')\necho io.readTextOrNull('a.txt')", EDIT, "null\nnull\na.txt", None),
    # A first start without the file, and a log that grows.
    ("let theme = io.readTextOrNull('theme.txt') ?? 'light'\necho theme\nif not io.exists('theme.txt') { io.writeText('theme.txt', 'dark') }\n"
     "echo io.readTextOrNull('theme.txt') ?? 'light'\nio.appendText('app.log', \"one\\n\")\nio.appendText('app.log', \"two\\n\")\n"
     "echo io.readText('app.log')->trim()->lines()->join(' ')", EDIT, "light\ndark\none two", [*NAMES, "theme.txt", "app.log"]),
    ("echo io.exists('a.txt')\necho io.exists('old')\necho io.exists('none')", EDIT, "true\ntrue\nfalse", None),
    ('let found = io.info("old/a.txt")\necho "{found?.name} {found?.folder} {found?.size} {(found?.changed ?? 0) > 1}"\necho io.info("none")',
     EDIT, "old/a.txt false 9 true\nnull", None),
    ("echo io.readText('none')", EDIT, "KS_FILE_MISSING", None),
    ("echo io.isFile('a.txt')\necho io.isFile('old')\necho io.isFile('none')\necho io.isFolder('old')\necho io.isFolder('a.txt')\necho io.isFolder('none')", EDIT, "true\nfalse\nfalse\ntrue\nfalse\nfalse", None),
    ("io.writeText('l.txt', \"one\\r\\ntwo\\n\\nlast\\n\")\nio.writeText('e.txt', '')\necho io.readLines('l.txt')->toJson()\necho io.readLines('e.txt').length\necho io.readLines('a.txt')->toJson()", EDIT, '["one","two","","last"]\n0\n["a.txt"]', [*NAMES, "l.txt", "e.txt"]),
    ("echo io.isFile('../data/a.txt')", EDIT, "KS_GRANT", None),
    ("echo io.readLines('none')", EDIT, "KS_FILE_MISSING", None),
    # LINES also makes old/log, of 2.8 MB, and old/empty. LONG makes one with a long line.
    ("// LINES\nvar lines = 0\nvar found = 0\nfor line in io.lines('old/log') {\n    lines += 1\n    if line->endsWith('99') { found += 1 }\n}\n"
     "echo \"{lines} {found}\"\nfor line in io.lines('old/empty') { echo 'never' }",
     [*EDIT, "--steps", "50000000", "--deadline", "60"], "60000 600", [*NAMES, "old/log", "old/empty"]),
    ("// LINES\nfor line in io.lines('old/log') {\n    if line->endsWith(' 3') => break\n    if line->endsWith(' 1') => continue\n    echo line->trim()->split(' ')->last()\n}",
     EDIT, "0\n2", [*NAMES, "old/log", "old/empty"]),
    # What the loop writes behind the end is not its own to read.
    ("var turns = 0\nfor line in io.lines('a.txt') {\n    turns += 1\n    io.appendText('a.txt', \"\\n{line}\")\n}\necho turns\nfor line in io.lines('a.txt') { echo line }",
     EDIT, "1\na.txt\na.txt", NAMES),
    ("// LINES\nvar first = true\nfor line in io.lines('old/log') {\n    if first { io.replaceText('old/log', 'x') }\n    first = false\n}", EDIT, "KS_FILE_CHANGED", [*NAMES, "old/log", "old/empty"]),
    ("// LINES\nfor line in io.lines('old/log') { io.delete('old/log') }", EDIT, "KS_FILE_CHANGED", [*NAMES, "old/empty"]),
    # The longest line has room for the name of its file beside it.
    ("// LONG 1048000\nfor line in io.lines('old/long') { echo line.length }", EDIT, "3\n1048000", [*NAMES, "old/long"]),
    ("// LONG 1048577\nfor line in io.lines('old/long') { echo line.length }", EDIT, "KS_VALUE_LIMIT", [*NAMES, "old/long"]),
    ("// BYTES\nfor line in io.lines('old/raw') { echo line }", EDIT, "KS_UTF8", [*NAMES, "old/raw"]),
    ("for line in io.lines('none') { echo line }", EDIT, "KS_FILE_MISSING", None),
    ("for line in io.lines('../data/a.txt') { echo line }", EDIT, "KS_GRANT", None),
    ("for line in io.lines('a.txt') { echo line }", ["--edit", "data"], "KS_GRANT", None),
    ("io.writeText('a.txt', 'x')", EDIT, "KS_EXISTS", None),
    ("io.replaceText('a.txt', 'x')\nio.appendText('a.txt', 'y')\necho io.readText('a.txt')", EDIT, "xy", NAMES),
    ("io.replaceText('a.txt', 'x')", ["--read", "data", "--write", "data"], "KS_EDIT", None),
    ("io.appendText('none.txt', 'x')\nio.replaceText('old/new', 'x')", EDIT, "", [*NAMES, "none.txt", "old/new"]),
    ("echo io.createFolder('x/y')\necho io.createFolder('x/y')\nio.writeText('x/y/z', '')", ["--write", "data"], "true\nfalse", [*NAMES, "x/y/z"]),
    ("echo io.delete('a.txt')\necho io.delete('a.txt')", EDIT, "true\nfalse", [name for name in NAMES if name != "a.txt"]),
    ("io.delete('old')", EDIT, "KS_NOT_EMPTY", None),
    ("echo io.delete('old', all)", EDIT, "true", NAMES[:3]),
    ("io.move('old/deep', 'new')\nio.move('a.txt', 'new/a.txt')", EDIT, "",
     ["b.TXT", "notes.md", "old/a.txt", "new/a.txt", "new/c.log", "new/ab.txt"]),
    ("io.move('a.txt', 'notes.md')", EDIT, "KS_EXISTS", None),
    ("io.copy('a.txt', 'copy.txt')\nio.copy('old', 'new/old')", EDIT, "",
     [*NAMES, "copy.txt", "new/old/a.txt", "new/old/deep/c.log", "new/old/deep/ab.txt"]),
    ("io.copy('a.txt', 'notes.md')", EDIT, "KS_EXISTS", None),
    ("echo io.copy('old', 'old') catch NotCopied => err.name", EDIT, "old", None),
    ("io.copy('none', 'new')", EDIT, "KS_FILE_MISSING", None),
    ("io.delete('../data', all)", EDIT, "KS_GRANT", None),
    # BYTES also makes old/raw, which is not UTF-8 text.
    ("// BYTES\nlet raw = io.readBytes('old/raw')\necho raw->toBase64()\necho io.writeBytes('new', raw)\necho io.readBytes('new') == raw",
     EDIT, "iVBORwD/\ntrue\ntrue", [*NAMES, "new", "old/raw"]),
    ("// BYTES\nio.replaceBytes('a.txt', io.readBytes('old/raw', from: 1, length: 3))\nio.appendBytes('a.txt', 'x'->toBytes())\necho io.readText('a.txt')\necho io.readBytes('a.txt', from: 9).length",
     EDIT, "PNGx\n0", [*NAMES, "old/raw"]),
    ("// BYTES\necho io.readBytesOrNull('none') == null\necho io.readBytesOrNull('old/raw')?.length", EDIT, "true\n6", [*NAMES, "old/raw"]),
    ("// BYTES\nio.writeBytes('old/raw', 'x'->toBytes())", EDIT, "KS_EXISTS", [*NAMES, "old/raw"]),
    ("// BYTES\necho io.readText('old/raw')", EDIT, "KS_UTF8", [*NAMES, "old/raw"]),
    ("io.replaceBytes('a.txt', 'x'->toBytes())", ["--read", "data", "--write", "data"], "KS_EDIT", None),
    ("echo io.readBytes('none').length", EDIT, "KS_FILE_MISSING", None),
]
if os.name != "nt":
    # LINK also makes old/link, which leads out of the granted folder.
    CASES += [
        ("// LINK\nfor line in io.lines('old/link') { echo line }", EDIT, "KS_GRANT", None),
        ("// LINK\necho io.copy('old', 'new') catch NotCopied => err.name", EDIT, "old", None),
        ('// LINK\nlet found = io.list("old")\necho "{found.items.length} {found.more} {found.skipped}"', EDIT, "2 false 1", None),
        ("// LINK\necho io.readTextOrNull('old/link')", EDIT, "KS_GRANT", None),
        ("// LINK\necho io.exists('old/link')", EDIT, "KS_GRANT", None),
        ("// LINK\nio.delete('old', all)", EDIT, "KS_GRANT", None),
    ]
if os.name != "nt" and os.geteuid() != 0:
    # SHUT also makes old/shut, a folder that the system does not let anyone list.
    CASES += [
        ("// SHUT\nio.list('old/shut')", EDIT, "KS_GRANT", None),
        ('// SHUT\nlet found = io.list("old", deep)\necho "{found.items.length} {found.more} {found.skipped}"', EDIT, "5 false 1", None),
        ("// SHUT\necho io.copy('old', 'new') catch NotCopied => err.name", EDIT, "old", None),
    ]
PATTERNS = {
    "": "",
    "*": "a.txt b.TXT notes.md old old/a.txt old/deep old/deep/ab.txt old/deep/c.log",
    "**": "a.txt b.TXT notes.md old old/a.txt old/deep old/deep/ab.txt old/deep/c.log",
    "a.txt": "a.txt old/a.txt",
    "*.txt": "a.txt old/a.txt old/deep/ab.txt",
    "?.*": "a.txt b.TXT old/a.txt old/deep/c.log",
    "??.*": "old/deep/ab.txt",
    "*d*": "notes.md old old/deep",
    "*.txt*": "a.txt old/a.txt old/deep/ab.txt",
    "a*a.txt": "",
    "*b*t": "old/deep/ab.txt",
    "o*d": "old",
    "[a].txt": "",
}


def fill(app, source):
    data = app / "data"
    shutil.rmtree(data, ignore_errors=True)
    for name in NAMES:
        (data / name).parent.mkdir(parents=True, exist_ok=True)
        (data / name).write_text(name, encoding="utf-8")
    if "// LINK" in source:
        (data / "old/link").symlink_to(app / "kscript.json")
    if "// SHUT" in source:
        (data / "old/shut").mkdir(mode=0)
    if "// BYTES" in source:
        (data / "old/raw").write_bytes(b"\x89PNG\x00\xff")
    if "// LONG" in source:
        (data / "old/long").write_text("abc\n" + "x" * int(source.split()[2]), encoding="utf-8")
    if "// LINES" in source:
        (data / "old/log").write_text("".join(f"{'request ' * 5}{n}\n" for n in range(60_000)), encoding="utf-8")
        (data / "old/empty").touch()
    return data


def files(data):
    return sorted(path.relative_to(data).as_posix() for path in data.rglob("*") if path.is_file() and not path.is_symlink())


# Scripts that start at the same time, and how many of them get what they want.
# The others end with a code that says why. READER looks all the time.
READER = """
for turn in 0..200 {
    let found = io.readTextOrNull("to") ?? io.readText("whole")
    if found.length != 100000 { echo found.length }
}
"""
RACES = [
    ([f"io.writeText('to', '{letter}'->repeat(100000))" for letter in "abcd"], "KS_EXISTS"),
    ([f"io.copy('{letter}', 'to')" for letter in "abcd"], "KS_EXISTS"),
    ([f"io.move('{letter}', 'to')" for letter in "abcd"], "KS_EXISTS"),
    ([f"io.move('a', 'to{number}')" for number in range(4)], "KS_FILE_MISSING"),
]


def together(kscript, app):
    """One of them has the name, all of it, and no other file is lost."""
    names = ["reader"] + [f"race-{index}-{number}" for index in range(len(RACES)) for number in range(4)]
    sources = [READER] + [source for sources, _ in RACES for source in sources]
    for name, source in zip(names, sources):
        (app / f"{name}.kscript").write_text(IMPORT + source + "\n", encoding="utf-8")
        subprocess.run([kscript, "lock", f"{name}.kscript"], cwd=app, check=True, capture_output=True, timeout=30)
    data = app / "data"
    for index, (sources, refused) in enumerate(RACES):
        for _ in range(3):
            shutil.rmtree(data, ignore_errors=True)
            data.mkdir()
            for letter in "abcd":
                (data / letter).write_text(letter * 100000, encoding="utf-8")
            (data / "whole").write_text("w" * 100000, encoding="utf-8")
            running = [
                subprocess.Popen([kscript, f"{name}.kscript", *EDIT], cwd=app, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                for name in ["reader", *(f"race-{index}-{number}" for number in range(4))]
            ]
            found = [(process.communicate(timeout=60)[0], process.returncode) for process in running]
            assert found[0] == ("", 0), found[0]
            assert [code for _, code in found[1:]].count(0) == 1, (sources, found)
            assert all(code == 0 or code == 3 and refused in text for text, code in found[1:]), (sources, found)
            # As many files as before, or one more, and each is one whole file.
            left = [path.read_text(encoding="utf-8") for path in data.iterdir()]
            assert len(left) == (5 if "move" in sources[0] else 6), (sources, sorted(data.iterdir()))
            assert all(text == text[0] * 100000 for text in left), sources


ROTATE = """
for turn in 0..6 { io.appendRotating("app.log", "line {turn}\\n", maxBytes: 10, keep: 2) }
for turn in 0..3 { io.appendRotating("old/sub.log", "line {turn}\\n", maxBytes: 7, keep: 1) }
io.appendRotating("day.log", "new\\n", daily)
io.appendRotating("day.log", "more\\n", daily)
io.appendRotating("today.log", "new\\n", daily)
"""
# Files that are not its own, whatever they look like.
KEPT = ["app.log.1", "app.log.rotated-old", "app.log.rotated-20200101T000000000Z.bak", "app.log.rotated-2020010xT000000000Z",
        "other.log.rotated-20200101T000000000Z", "old/app.log.rotated-20200101T000000000Z", "app.log.rotated-20000101T000000000Z/inside"]
REFUSED = [
    ("io.appendRotating('new.log', 'x', keep: 0)", EDIT, "keep is at least 1"),
    ("io.appendRotating('new.log', 'x', maxBytes: 0)", EDIT, "maxBytes is at least 1"),
    ("io.appendRotating('../out.log', 'x')", EDIT, "KS_GRANT"),
    ("io.appendRotating('a.txt', 'x', maxBytes: 1)", ["--edit", "data"], "KS_GRANT"),
    ("io.appendRotating('a.txt', 'x', maxBytes: 1)", ["--read", "data"], "KS_EDIT"),
    ("io.appendRotating('a.txt', 'x', maxBytes: 1)", ["--read", "data", "--write", "data"], "KS_EDIT"),
]


def rotation(kscript, app):
    """A full or old file is renamed, `keep` of those stay and nothing else is touched."""
    def run(source, flags):
        (app / "main.kscript").write_text(IMPORT + source + "\n", encoding="utf-8")
        subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True, timeout=30)
        return subprocess.run([kscript, "main.kscript", *flags], cwd=app, capture_output=True, text=True, timeout=30)

    data = fill(app, "")
    for name in KEPT:
        (data / name).parent.mkdir(exist_ok=True)
        (data / name).write_text(name, encoding="utf-8")
    for name in ["day.log", "today.log"]:
        (data / name).write_text("old\n", encoding="utf-8")
    # 4 March 2020.
    os.utime(data / "day.log", (1583298367, 1583298367))
    done = run(ROTATE, EDIT)
    assert (done.returncode, done.stdout) == (0, ""), done
    made = sorted(set(files(data)) - set(KEPT) - set(NAMES))
    kinds = [name.split(".rotated-")[0] + (".rotated" if ".rotated-" in name else "") for name in made]
    assert kinds == ["app.log", "app.log.rotated", "app.log.rotated", "day.log", "day.log.rotated", "old/sub.log", "old/sub.log.rotated", "today.log"], made
    text = [(data / name).read_text(encoding="utf-8") for name in made]
    assert text == ["line 5\n", "line 3\n", "line 4\n", "new\nmore\n", "old\n", "line 2\n", "line 1\n", "old\nnew\n"], (made, text)
    assert made[4].startswith("day.log.rotated-20200304T"), made
    for name in [*KEPT, *NAMES]:
        assert (data / name).read_text(encoding="utf-8") == name, name
    for source, flags, expected in REFUSED:
        data = fill(app, source)
        done = run(source, flags)
        assert done.returncode == 3 and expected in done.stdout + done.stderr, (source, done)
        assert files(data) == sorted(NAMES), (source, files(data))
        assert all((data / name).read_text(encoding="utf-8") == name for name in NAMES), source


def order(kscript, app):
    """A new old file sorts after the others, also when its time of change is not later than their names."""
    (app / "main.kscript").write_text(IMPORT + 'io.appendRotating("app.log", "new\\n", maxBytes: 1, keep: 2)\n', encoding="utf-8")
    subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True, timeout=30)
    data = app / "data"
    # The file last changed on 4 March 2020 at 05:06:07 UTC. The old names are 1
    # and 2 ms past that, as after rotations of one time, and then an hour past
    # it, as after a clock that was set back.
    for first, second, third in [("050607001", "050607002", "050607003"), ("060607001", "060607002", "060607003")]:
        shutil.rmtree(data, ignore_errors=True)
        data.mkdir()
        for name, text in [("app.log", "third\n"), (f"app.log.rotated-20200304T{first}Z", "first\n"),
                           (f"app.log.rotated-20200304T{second}Z", "second\n")]:
            (data / name).write_text(text, encoding="utf-8")
        os.utime(data / "app.log", (1583298367, 1583298367))
        done = subprocess.run([kscript, "main.kscript", *EDIT], cwd=app, capture_output=True, text=True, timeout=30)
        assert (done.returncode, done.stdout) == (0, ""), done
        found = {name: (data / name).read_text(encoding="utf-8") for name in files(data)}
        assert found == {"app.log": "new\n", f"app.log.rotated-20200304T{second}Z": "second\n",
                         f"app.log.rotated-20200304T{third}Z": "third\n"}, found


def apart(kscript, app):
    """Different folders for `--read` and `--edit`, or one too full to list, change nothing."""
    def run(source):
        (app / "main.kscript").write_text(IMPORT + source + "\n", encoding="utf-8")
        subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True, timeout=30)
        return subprocess.run([kscript, "main.kscript", *flags], cwd=app, capture_output=True, text=True, timeout=60)

    flags = ["--read", "seen", "--edit", "data"]
    for seen, changed in [(["app.log"], ["app.log"]), ([], []), ([], ["app.log"]), (["app.log"], [])]:
        for folder, names in [("seen", seen), ("data", changed)]:
            shutil.rmtree(app / folder, ignore_errors=True)
            (app / folder).mkdir()
            for name in names:
                (app / folder / name).write_text("old log\n", encoding="utf-8")
        done = run("io.appendRotating('app.log', 'x', maxBytes: 1)")
        assert done.returncode == 3 and "must give the same folder" in done.stdout + done.stderr, (seen, changed, done)
        for folder, names in [("seen", seen), ("data", changed)]:
            assert files(app / folder) == names, (folder, files(app / folder))
            assert all((app / folder / name).read_text(encoding="utf-8") == "old log\n" for name in names)

    flags = EDIT
    data = app / "data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir()
    for number in range(12000):
        (data / f"0{number:05}").touch()
    (data / "app.log").write_text("old log\n", encoding="utf-8")
    done = run("io.appendRotating('app.log', 'x', maxBytes: 1)")
    assert done.returncode == 3 and "too many files" in done.stdout + done.stderr, done
    assert (data / "app.log").read_text(encoding="utf-8") == "old log\n"
    assert len(files(data)) == 12001


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    listed = "\n".join(
        f"echo io.list(pattern: {json.dumps(pattern)}, deep).items->map(fn(item) => item.name)->join(' ')" for pattern in PATTERNS
    )
    flat = 'echo io.list().items->map(fn(item) => "{item.name}:{item.folder}")->join(" ")\n'
    cases = [*CASES, (flat + listed, EDIT, "\n".join(["a.txt:false b.TXT:false notes.md:false old:true", *PATTERNS.values()]), None)]
    with tempfile.TemporaryDirectory() as folder:
        app = Path(folder).resolve()
        shutil.copytree(PACKAGE, app / PACKAGE.name)
        manifest = {"schemaVersion": 1, "dependencies": {"kscript/io": {"path": PACKAGE.name}}}
        (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        program = app / ("app" + (".exe" if os.name == "nt" else ""))
        for index, (source, flags, expected, left) in enumerate(cases):
            (app / "main.kscript").write_text(IMPORT + source + "\n", encoding="utf-8")
            subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True, timeout=30)
            commands = [[kscript, "main.kscript"]]
            # A build takes longer than a run. Each kind of call has one here.
            if index % 4 == 1 or index == len(cases) - 1 or "--steps" in flags:
                program.unlink(missing_ok=True)
                subprocess.run([kscript, "build", "main.kscript", "--out", program], cwd=app, check=True, capture_output=True, timeout=300)
                commands.append([str(program)])
            for command in commands:
                data = fill(app, source)
                before = files(data)
                try:
                    done = subprocess.run([*command, *flags], cwd=app, capture_output=True, text=True, timeout=30)
                except subprocess.TimeoutExpired as error:
                    raise AssertionError(f"Timed out in file case {index + 1}: {source}") from error
                if expected.startswith("KS_"):
                    assert done.returncode == 3 and expected in done.stdout + done.stderr, (source, done)
                else:
                    assert (done.returncode, done.stdout) == (0, expected and expected + "\n"), (source, done)
                if "// SHUT" in source:
                    (data / "old/shut").chmod(0o700)
                assert files(data) == (before if left is None else sorted(left)), (source, files(data))
                if left is None:
                    assert all((data / name).read_text(encoding="utf-8") == name for name in NAMES), source
        together(kscript, app)
        rotation(kscript, app)
        order(kscript, app)
        apart(kscript, app)
    print("io ok")


if __name__ == "__main__":
    main()
