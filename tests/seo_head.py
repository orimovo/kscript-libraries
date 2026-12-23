"""Head tags from kscript/seo on the locked VM and standalone.

Run with python3 -B tests/seo_head.py /path/to/kscript. It needs a compiler
with meta, link and hreflang view slots. No grants, network or files are used.
"""

from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


LIBS = Path(__file__).resolve().parents[1] / "libraries"
HOSTILE = '\\"><script>x</script>'
SOURCE = '''import "kscript/seo" as seo
import "kscript/view" as view
view Head(page: seo.Page) {
    ```html
    <head>{seo.head(page)}</head>
    ```
}
let en = seo.Alternate(lang: "en", url: "https://e.org/", locale: "en_GB")
let fr = seo.Alternate(lang: "fr", url: "https://e.org/fr/", locale: "fr_FR")
let bare = seo.Alternate(lang: "de", url: "/de/")
echo Head(seo.Page(title: "HOSTILE", description: "HOSTILE", url: "https://e.org/fr/?a=1&b=2", image: "https://e.org/i.png", locale: "HOSTILE", alternates: [en, fr, bare], xDefault: "https://e.org/"))
echo seo.head(seo.Page(title: "t"))
echo seo.head(seo.Page(title: "t", locale: "en_GB", alternates: [en, fr], type: "article", card: "summary"))
for bad in ["javascript:alert(1)", "data:text/html,x", "//evil.test/a", "https://e.org/\\"x", "mailto:a@e.org"] {
    let url = seo.head(seo.Page(title: "t", url: bad)) catch => "refused"
    echo url
    let image = seo.head(seo.Page(title: "t", image: bad)) catch => "refused"
    echo image
    let other = seo.head(seo.Page(title: "t", alternates: [seo.Alternate(lang: "en", url: bad)])) catch => "refused"
    echo other
    let fallback = seo.head(seo.Page(title: "t", xDefault: bad)) catch => "refused"
    echo fallback
}
'''.replace("HOSTILE", HOSTILE)


class Tags(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.tags = []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link":
            self.tags.append((a["rel"], a.get("hreflang"), a["href"]))
        elif tag == "meta":
            self.tags.append((a.get("property") or a.get("name"), a["content"]))
        else:
            self.tags.append((tag,))


def check(output):
    full, least, other, *refused = output.split("\n")
    value = '"><script>x</script>'
    url = "https://e.org/fr/?a=1&b=2"
    assert Tags(full).tags == [
        ("head",),
        ("canonical", None, url),
        ("alternate", "en", "https://e.org/"),
        ("alternate", "fr", "https://e.org/fr/"),
        ("alternate", "de", "/de/"),
        ("alternate", "x-default", "https://e.org/"),
        ("og:type", "website"),
        ("og:title", value),
        ("og:description", value),
        ("og:url", url),
        ("og:locale", value),
        ("og:locale:alternate", "en_GB"),
        ("og:locale:alternate", "fr_FR"),
        ("og:image", "https://e.org/i.png"),
        ("twitter:card", "summary_large_image"),
    ], full
    assert Tags(least).tags == [
        ("og:type", "website"), ("og:title", "t"), ("twitter:card", "summary_large_image"),
    ], least
    assert [t for t in Tags(other).tags if t[0] in ("og:type", "og:locale:alternate", "twitter:card")] == [
        ("og:type", "article"), ("og:locale:alternate", "fr_FR"), ("twitter:card", "summary"),
    ], other
    assert refused == ["refused"] * 20, refused


def run(cli, work, *args):
    return subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=120)


def main(cli):
    with tempfile.TemporaryDirectory() as root:
        work = Path(root, "app")
        work.mkdir()
        deps = {}
        for name in ("html", "view", "seo"):
            shutil.copytree(LIBS / f"kscript-{name}", work / f"kscript-{name}")
            deps[f"kscript/{name}"] = {"path": f"kscript-{name}"}
        (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
        (work / "main.test.kscript").write_text(SOURCE, encoding="utf-8")
        for args in (("lock", "main.test.kscript"), ("check", "main.test.kscript", "--locked")):
            done = run(cli, work, *args)
            assert done.returncode == 0, (args, done.stdout, done.stderr)
        done = run(cli, work, "run", "main.test.kscript", "--locked")
        assert done.returncode == 0, (done.stdout, done.stderr)
        output = json.loads(done.stdout)["result"]["output"]
        check(output)
        exe = Path(root, "head" + (".exe" if os.name == "nt" else ""))
        done = run(cli, work, "build", "main.test.kscript", "--out", str(exe), "--locked")
        assert done.returncode == 0, (done.stdout, done.stderr)
        standalone = subprocess.run([exe], cwd=root, capture_output=True, timeout=30)
        assert standalone.returncode == 0 and standalone.stdout.decode() == output + "\n", standalone
    print("Head tags rendered with escaping and URL refusal on the locked VM and standalone")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
