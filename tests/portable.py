"""Run locked content and application data cases with local package sources."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


TESTS = Path(__file__).resolve().parent
LIBRARIES = TESTS.parent / "libraries"
PACKAGES = ("markdown", "convert", "csv", "html", "view", "style", "search", "storage", "cache", "io")


def exercise(kscript, root):
    app = root / "app"
    dependencies = {}
    for slug in PACKAGES:
        folder = "kscript-" + slug
        shutil.copytree(LIBRARIES / folder, app / folder)
        dependencies["kscript/" + slug] = {"path": folder}
    manifest = {"schemaVersion": 1, "dependencies": dependencies}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    entry = app / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")

    def cli(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        proc = subprocess.run([kscript, command, entry.name, *args, *flags], cwd=app,
                              env=env, capture_output=True, timeout=300)
        assert (proc.returncode == 0) == (error is None), (proc, entry.read_text())
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (entry.read_text(), doc)
        else:
            return doc["result"]

    def build(name):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", exe)

        def run(*args, error=None):
            proc = subprocess.run([exe, *args], cwd=root, env=env, capture_output=True, timeout=30)
            if error:
                assert proc.returncode and not proc.stdout and proc.stderr.split()[0] == error.encode(), proc
            else:
                assert not proc.returncode and not proc.stderr, proc
                return proc.stdout.decode("utf-8").rstrip("\r\n")
        return run

    def load(name, packages):
        shutil.copyfile(TESTS / (name + ".test.kscript"), entry)
        cli("lock")
        cli("check")
        for slug in packages:
            tree = cli("tree", "--why", "kscript/" + slug)
            assert tree["origin"] == "local" and tree["effectiveGrants"] == [], tree

    # Run the snippets directly so the documented API stays executable.
    for slug in ("markdown", "style", "search", "cache", "storage"):
        readme = (app / ("kscript-" + slug) / "README.md").read_text(encoding="utf-8")
        snippet = readme.split("```kscript\n", 1)[1].split("\n```", 1)[0]
        entry.write_text(snippet + "\n", encoding="utf-8")
        cli("lock")
        cli("check")
        example = build("example-" + slug)
        if slug == "storage":
            for runtime in ("vm", "standalone"):
                folder = root / "example" / runtime / "notes"
                folder.mkdir(parents=True)
                (folder / "first.txt").write_text("tea", encoding="utf-8")
                args = ["--read", folder.parent, "--write", folder.parent]
                if runtime == "vm":
                    cli("run", *args)
                else:
                    example(*args)
                assert (folder / "reply.txt").read_text(encoding="utf-8") == "Copied tea"
        else:
            assert cli("run")["output"] == example()

    def validate(name, packages, invalid, rejected):
        load(name, packages)
        assert cli("run")["output"] == name
        assert build(name)() == name
        imports = "".join(line + "\n" for line in entry.read_text(encoding="utf-8").splitlines()
                          if line.startswith("import "))
        for i, expression in enumerate(invalid):
            entry.write_text(imports + "echo " + expression + "\n", encoding="utf-8")
            cli("run", error="KS_THROW")
            build(f"{name}-invalid-{i}")(error="KS_THROW")
        for expression, code in rejected:
            entry.write_text(imports + "echo " + expression + "\n", encoding="utf-8")
            cli("check", error=code)

    validate("content", ("markdown", "html", "style", "search"), [
        """html.compose('<script>{{v}}</script>', {v: 'text'}, {})""",
        """html.compose('<a onclick="if (x > y) {{v}}">', {v: 'text'}, {})""",
        """html.compose('<a href="{{@v}}">', {v: 'javascript:alert(1)'}, {})""",
        """html.compose('<p>{{v}}</p>'->repeat(257), {v: 'text'}, {})""",
        """html.render('{v}'->repeat(257), {v: 'text'})""",
        'search.index()->query("a b c d e f g h i j k l m n o p q")',
        'search.index()->upsert({id: " ", title: "a", body: "b"})',
        'search.index()->upsert({id: "x", title: "a", body: "b"->repeat(4097)})',
    ], [
        ('style.rem(-1)', "KS_REFINEMENT"),
        ('style.token("red")', "KS_PRIVATE"),
        ('search.index()->query("hello", limit: 0)', "KS_REFINEMENT"),
        ('search.index()->query("hello", offset: 257)', "KS_REFINEMENT"),
        ('hostRead("secret")', "KS_CALL"),
    ])
    validate("markdown", ("markdown", "view", "html"), [
        'markdown.render("x"->repeat(65537))',
        r'markdown.render("- a\n"->repeat(5000))',
    ], [
        ('markdown.destination("javascript:hello")', "KS_PRIVATE"),
        ('markdown.pictured("https://example.org/a.png")', "KS_PRIVATE"),
    ])
    # The first two fill the step budget of a run.
    for name in ("markdown-lines", "markdown-limits", "markdown-blocks", "markdown-a25", "markdown-links", "markdown-helpers", "markdown-page", "markdown-page-limits", "markdown-page-full", "markdown-page-wide", "markdown-extras"):
        load(name, ("markdown",))
        assert cli("run")["output"] == build(name)() == name
    # Each case has the steps of a run of its own.
    load("markdown-extras-limits", ("markdown",))
    # Tests are refused in the production environment that the rest runs in.
    tested = subprocess.run([kscript, "test", entry.name], cwd=app, capture_output=True, timeout=300,
                            env={name: value for name, value in env.items() if name != "KSCRIPT_ENV"})
    assert not tested.returncode, (tested.stdout[-3000:], tested.stderr[-900:])
    # Each mark at full length ends in a page or a MarkdownError, never in a
    # limit of the run, which nothing can catch.
    for mark in [*'!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~a', "[a] ", "[a](/b) ", "<a@b.co> ", "a@b.co ", "https://e.org/x ", "$x$ ", "**a** ", "> " * 12, "- ", "|a", "if ",
                 "[a](", "](", "[a](p.html) ", "<a ", "<a x='", "<!-- ", "<p>", "<div>\n", "<i>x</i> "]:
        literal = json.dumps(mark).replace("{", "\\{")
        for size in (65536, 262144):
            fence = "```kscript\\n" if mark == "if " else "[a]: /b\\n\\n"
            calls = [f"markdown.html(text, headingIds: true, math: true, most: {size}, anyLinks: true)->toString()"]
            # Kept HTML takes another way through, and has its own run.
            if "<" in mark:
                calls.append(f"markdown.render(text, most: {size}, anyLinks: true, keepHtml: true)")
            for call in calls:
                entry.write_text(f'''import "kscript/markdown" as markdown

let mark = {literal}
let line = mark->repeat(9999->divFloor(mark.length)) + "\\n"
let text = "{fence}" + line->repeat({size - 20}->divFloor(line.length))
try {{ let _ = {call} }} catch MarkdownError {{ }}
echo "ok"
''', encoding="utf-8")
                assert cli("run")["output"] == "ok", (mark, size, call)
    # The marks that `extras` reads end the same way.
    for mark in ["-- ", "==a== ", "x^2^ ", "H~2~", "[^a] ", "AB ", "::: a\n", "a. b\n", "t\n: d\n\n", "w {.a}\n\n", "![a](/b.png)\n\n"]:
        literal = json.dumps(mark).replace("{", "\\{")
        for size in (65536, 262144):
            entry.write_text(f'''import "kscript/markdown" as markdown

let mark = {literal}
let block = mark->contains("\\n")
let line = mark->repeat(block ? 1 : 9999->divFloor(mark.length)) + (block ? "" : "\\n")
let text = "[^a]: n\\n*[AB]: words\\n\\n" + line->repeat({size - 40}->divFloor(line.length))
try {{ let _ = markdown.html(text, headingIds: true, extras: true, most: {size})->toString() }} catch MarkdownError {{ }}
echo "ok"
''', encoding="utf-8")
            assert cli("run")["output"] == "ok", (mark, size)
    # A page of headings with long addresses, deep in `%` codes, ends.
    for url in ('"/%" + "25"->repeat(398)', '"/" + "a"->repeat(990)'):
        entry.write_text(f'''import "kscript/markdown" as markdown

let url = {url}
let text = ("# [a](" + url + ") [a](" + url + ") [a](" + url + ")\\n")->repeat(80)
let _ = markdown.render(text, headingIds: true, most: 262144)
echo "ok"
''', encoding="utf-8")
        assert cli("run")["output"] == "ok", url
    # A definition is checked once, however often it is used.
    for url in ('"%25"->repeat(340)', '"/" + "%25"->repeat(340)'):
        for more in ("", ", anyLinks: true"):
            entry.write_text(f'''import "kscript/markdown" as markdown

let u = {url}
let text = "[a]: " + u + "\\n\\n" + ("# " + "[a]"->repeat(36) + "\\n")->repeat(8) + ("# [b](" + u + ") [b](" + u + ") [b](" + u + ")\\n")->repeat(20)
let _ = markdown.render(text, headingIds: true{more})
echo "ok"
''', encoding="utf-8")
            assert cli("run")["output"] == "ok", (url, more)
    validate("appdata", ("cache", "storage"), [
        'cache.memory()->put("key", "x", 0, 0s)',
        'cache.memory()->put("key", "x", 0, 1s, [""])',
        'cache.memory()->put("key", "x", 0, 1s, ["x"->repeat(65)])',
        'storage.disk("..")',
        'storage.disk("notes")->create("../outside", "write")',
        'storage.path({folder: "../outside"}, "file")',
    ], [
        ('cache.memory(0)', "KS_REFINEMENT"),
        ('cache.memory()->lookup("", 1)', "KS_REFINEMENT"),
        ('cache.memory()->lookup("x", -1)', "KS_REFINEMENT"),
        ('storage.segment("secret")', "KS_PRIVATE"),
        ('hostWrite("secret", "value")', "KS_CALL"),
    ])

    load("appdata-disk", ("storage",))
    native = build("disk")
    for backend, run in (("vm", lambda *args, error=None: cli("run", *args, error=error)),
                         ("native", native)):
        src = root / backend / "in"
        dest = root / backend / "out"
        first = src / "notes/inbox/first.txt"
        reply = dest / "notes/outbox/reply.txt"
        first.parent.mkdir(parents=True)
        reply.parent.mkdir(parents=True)
        first.write_text("tea ☕", encoding="utf-8")
        run(error="KS_GRANT")
        run("--write", dest, error="KS_GRANT")
        run("--read", src, error="KS_GRANT")
        args = ["--read", src, "--write", dest]
        if os.name != "nt":
            outside = root / backend / "outside"
            outside.mkdir()
            linked = dest / "notes/outbox"
            linked.rmdir()
            linked.symlink_to(outside, target_is_directory=True)
            run(*args, error="KS_GRANT")
            assert not (outside / "reply.txt").exists()
            linked.unlink()
            linked.mkdir()
            original = first.rename(outside / "secret.txt")
            first.symlink_to(original)
            run(*args, error="KS_GRANT")
            first.unlink()
            original.rename(first)
        assert not reply.exists()
        result = run(*args)
        assert (result["output"] if backend == "vm" else result) == "copied"
        first.write_text("replacement", encoding="utf-8")
        run(*args, error="KS_EXISTS")
        assert reply.read_text(encoding="utf-8") == "Copied tea ☕"


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as directory:
        exercise(parser.parse_args().kscript.resolve(strict=True), Path(directory).resolve())
    print("Locked VM and standalone passed Markdown, Style, Search, Cache and disk Storage cases")
