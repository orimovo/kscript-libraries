"""Check kscript/docs: escaping and links on the VM, then the catalogue
assets through `kscript docs` when the CLI provides it.

  python3 -B tests/docs.py /path/to/kscript
"""
import argparse
import json
import os
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
LIBRARIES = ROOT / "libraries"


def run(cmd, **kwargs):
    proc = subprocess.run(cmd, capture_output=True, timeout=300, **kwargs)
    return proc, json.loads(proc.stdout or b"null")


def library_tests(kscript, root, env):
    app = root / "app"
    deps = {}
    for slug in ("docs", "html"):
        shutil.copytree(LIBRARIES / f"kscript-{slug}", app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    shutil.copyfile(TESTS / "docs.test.kscript", app / "main.test.kscript")
    proc, doc = run([kscript, "test", "main.test.kscript", "--env", "dev", "--json"], cwd=app, env=env)
    result = (doc or {}).get("result", {})
    assert proc.returncode == 0 and result.get("failed") == 0 and result.get("passed", 0) >= 13, (proc, doc)


def active(text):
    """The attributes of a page that would run code. The guide may name
    javascript: in a sentence."""
    found = []

    class Page(HTMLParser):
        def handle_starttag(self, tag, attributes):
            for name, value in attributes:
                target = "".join(c for c in value or "" if c > " ").lower()
                if name.startswith("on") or target.startswith(("javascript:", "vbscript:", "data:text/html")):
                    found.append((tag, name, value))

    Page().feed(text)
    return found


def cli_pages(kscript, root, env):
    proc, doc = run([kscript, "context", "--json"], env=env)
    if "docs" not in doc["result"]["commands"]:
        print("::warning title=Skipped test::skipped: this CLI has no docs command")
        return
    output = root / "catalogue"
    catalog = ROOT / "tools/catalog.py"
    # The catalogue pins an editor build. A stand-in with the matching identity suffices.
    editor = root / "kscript-ide.vsix"
    version = json.loads((LIBRARIES / "kscript-ide/kscript.json").read_bytes())["version"]
    with ZipFile(editor, "w") as archive:
        archive.writestr("extension/package.json",
                         json.dumps(dict(publisher="orimovo", name="kscript-ide", version=version)))
    subprocess.run([sys.executable, "-B", catalog, "--editor", editor, "--output", output,
                    "--compiler", doc["result"]["version"]], check=True, capture_output=True)
    env = dict(env, KSCRIPT_CATALOG=str(output / "kscript-libraries-v1.json"))
    site = root / "site"
    proc, doc = run([kscript, "docs", "--export", site, "--env", "dev", "--json"], env=env)
    assert proc.returncode == 0, proc
    files = json.loads((output / "kscript-libraries-v1.json").read_bytes())["files"]
    slugs = [k[len("kscript-"):-len("/kscript.json")] for k in files
             if k.endswith("/kscript.json") and k.count("/") == 1]
    for slug in slugs:
        assert (site / "lib" / slug / "index.html").is_file(), slug
    # Method pages show one signature entry per method, with an "On this page" list.
    method_pages = sorted((site / "reference" / "methods").glob("*/index.html"))
    assert method_pages, "no method pages"
    for page in method_pages:
        text = page.read_text(encoding="utf-8")
        assert 'class="signature"' in text and 'class="toc-title"' in text and "<table" not in text, page
    for page in site.rglob("*.html"):
        text = page.read_text(encoding="utf-8")
        # Only the site's own script file may load, and no inline code.
        assert "<script>" not in text, page
        assert text.count("<script") == text.count('<script src="'), page
        assert not active(text), (page, active(text))
    # Code is coloured on the server from the editor's grammar, with no script.
    # A compiler from before the tokenizer shows plain chapter code. Skip then.
    import re
    pattern = r'<div class="code" data-lang="kscript">.*?</code>'
    chapters = [b for page in site.rglob("*.html") if "lib" not in page.relative_to(site).parts[:1]
                for b in re.findall(pattern, page.read_text(encoding="utf-8"), re.S)]
    if chapters and any("hl-" in b for b in chapters):
        blocks = [b for page in site.rglob("*.html") for b in re.findall(pattern, page.read_text(encoding="utf-8"), re.S)]
        assert all("hl-" in b for b in blocks), "kscript blocks must be coloured"
    else:
        print("::warning title=Skipped test::skipped colour check: this CLI predates the tokenizer")
    proc = subprocess.run([kscript, "docs", "--quickstart", "--env", "dev"], env=env, capture_output=True, timeout=120)
    assert proc.returncode == 0 and b"```kscript" in proc.stdout, proc


def main():
    for bad in ('<a href="javascript:x()">', "<a href=' java\nscript:x()'>", '<a href="&#106;avascript:x()">', "<p onclick=x()>"):
        assert active(bad), bad
    assert not active('<code>javascript:</code> fails <a href="/docs/">docs</a>')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    args = parser.parse_args()
    kscript = args.kscript.resolve()
    # The docs grammar is the editor's, copied by generate.py.
    subprocess.run([sys.executable, "-B", LIBRARIES / "kscript-docs/generate.py", "--check"], check=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        env = dict(os.environ, KSCRIPT_HOME=str(root / "home"))
        library_tests(kscript, root, env)
        cli_pages(kscript, root, env)
    print("docs: ok")


if __name__ == "__main__":
    main()
