"""The document kscript/view writes for <k:page>, on the locked VM and standalone.

Run with python3 -B tests/view_page.py /path/to/kscript. The library's part runs
on every supported compiler. The tag itself runs where the compiler has it. No
grants, network or files are used.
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
VALUE = '"></title><script>x</script>{y}'
HOSTILE = VALUE.replace('"', '\\"').replace("{", "\\{").replace("}", "\\}")
URLS = ["javascript:alert(1)", " javascript:x", "JavaScript:x", "data:text/html,x", "//evil.test/a", "https://e.org/\\\"x", "mailto:a@e.org", "tel:1", "\\\\\\\\evil.test"]
FILES = ["//evil.test/a.js", "https://e.org/a.js", "javascript:x", "a.js", "../a.js", "/a/../b.js", "/a%2f..%2fb.js", "/a//b.js", "/a\\\"b.js", "/a?b.js", "/.env", "/", ""]
SOURCE = '''import "kscript/view" as view
let head = view.unsafeRaw("<link rel=\\"extra\\" href=\\"/x\\">")
let body = view.unsafeRaw("<body><p>b</p></body>")
let en = view.Alternate(lang: "en", url: "https://e.org/", og: "en_GB")
let fr = view.Alternate(lang: "fr", url: "https://e.org/fr/?a=1&b=2", og: "fr_FR")
let odd = view.Alternate(lang: "HOSTILE", url: "/de/")
echo view.page(view.Page(title: "HOSTILE", lang: "HOSTILE", description: "HOSTILE", url: fr.url, image: "https://e.org/i.png", alternates: [en, fr, odd], xDefault: "https://e.org/", type: "HOSTILE", card: "HOSTILE", light: "HOSTILE", dark: "HOSTILE", icon: "/favicon.ico", touchIcon: "/t.png", manifest: "/site.webmanifest", styles: ["/css/a.css", "/css/b.css"], scripts: ["/js/a.js"], viewportCover: true), head, body)
echo view.page(view.Page(title: "t", lang: "en"), view.inline(""), body)
echo view.page(view.Page(title: "t", lang: "en", dark: "#000"), view.inline(""), body)
fn made(page: view.Page): string => view.page(page, view.inline(""), view.inline("")) catch ViewError => "refused"
for bad in [URLS] {
    echo made(view.Page(title: "t", lang: "en", url: bad))
    echo made(view.Page(title: "t", lang: "en", image: bad))
    echo made(view.Page(title: "t", lang: "en", icon: bad))
    echo made(view.Page(title: "t", lang: "en", touchIcon: bad))
    echo made(view.Page(title: "t", lang: "en", xDefault: bad))
    echo made(view.Page(title: "t", lang: "en", alternates: [view.Alternate(lang: "en", url: bad)]))
}
for bad in [FILES] {
    echo made(view.Page(title: "t", lang: "en", manifest: bad))
    echo made(view.Page(title: "t", lang: "en", styles: ["/a.css", bad]))
    echo made(view.Page(title: "t", lang: "en", scripts: [bad]))
}
'''.replace("HOSTILE", HOSTILE)
for name, values in (("[URLS]", URLS), ("[FILES]", FILES)):
    SOURCE = SOURCE.replace(name, "[" + ", ".join(f'"{v}"' for v in values) + "]")
REFUSED = len(URLS) * 6 + len(FILES) * 3

TAG = '''import "kscript/view" as view
view Site(title: string, tone: string?, content: view.Html) {
    let full = "{title} · Site"
    ```html
    <k:page view.Page(title: full, lang: "en", styles: ["/css/a.css"])>
      <head><link rel="stylesheet" href="https://e.org/badge.css"></head>
      <body class={tone}><main>{content}</main></body>
    </k:page>
    ```
}
view Home(title: string) {
    ```html
    <k:layout Site(title, "\\"x") />
    <p>{title}</p>
    ```
}
view Small(page: view.Page) {
    ```html
    <k:page page><p>b</p></k:page>
    ```
}
echo Home("<b>")
echo "#"
echo Small(view.Page(title: "t", lang: "en"))
'''


class Tags(HTMLParser):
    """Each start tag with its attributes, and the text of the title."""

    def __init__(self, markup):
        super().__init__()
        self.tags, self.title, self.inside, self.declarations = [], "", False, []
        self.feed(markup)
        self.close()

    def handle_decl(self, decl):
        self.declarations.append(decl.lower())

    def handle_starttag(self, tag, attrs):
        assert len(dict(attrs)) == len(attrs), attrs
        self.tags.append((tag, dict(attrs)))
        self.inside = tag == "title"

    def handle_endtag(self, tag):
        self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.title += data


def meta(name, content, key="property", **more):
    return ("meta", {key: name, "content": content, **more})


def link(rel, href, **more):
    return ("link", {"rel": rel, "href": href, **more})


def check(output):
    full, least, dark, *refused = output.split("\n")
    page = Tags(full)
    url = "https://e.org/fr/?a=1&b=2"
    scheme = "(prefers-color-scheme: {})".format
    assert page.declarations == ["doctype html"] and page.title == VALUE, full
    assert page.tags == [
        ("html", {"lang": VALUE}),
        ("head", {}),
        ("meta", {"charset": "utf-8"}),
        meta("viewport", "width=device-width, initial-scale=1, viewport-fit=cover", "name"),
        ("title", {}),
        meta("description", VALUE, "name"),
        meta("color-scheme", "light dark", "name"),
        meta("theme-color", VALUE, "name", media=scheme("light")),
        meta("theme-color", VALUE, "name", media=scheme("dark")),
        link("icon", "/favicon.ico"),
        link("apple-touch-icon", "/t.png"),
        link("manifest", "/site.webmanifest"),
        link("canonical", url),
        link("alternate", "https://e.org/", hreflang="en"),
        link("alternate", url, hreflang="fr"),
        link("alternate", "/de/", hreflang=VALUE),
        link("alternate", "https://e.org/", hreflang="x-default"),
        meta("og:type", VALUE),
        meta("og:title", VALUE),
        meta("og:description", VALUE),
        meta("og:url", url),
        meta("og:locale", "fr_FR"),
        meta("og:locale:alternate", "en_GB"),
        meta("og:image", "https://e.org/i.png"),
        meta("twitter:card", VALUE, "name"),
        link("stylesheet", "/css/a.css"),
        link("stylesheet", "/css/b.css"),
        link("extra", "/x"),
        ("script", {"type": "module", "src": "/js/a.js"}),
        ("body", {}),
        ("p", {}),
    ], full
    assert Tags(least).tags == [
        ("html", {"lang": "en"}),
        ("head", {}),
        ("meta", {"charset": "utf-8"}),
        meta("viewport", "width=device-width, initial-scale=1", "name"),
        ("title", {}),
        meta("og:type", "website"),
        meta("og:title", "t"),
        meta("twitter:card", "summary_large_image", "name"),
        ("body", {}),
        ("p", {}),
    ], least
    colors = [a for tag, a in Tags(dark).tags if a.get("name") in ("color-scheme", "theme-color")]
    assert [a["content"] for a in colors] == ["dark", "#000"], dark
    assert refused == ["refused"] * REFUSED, refused


def check_tag(output):
    home, small = output.split("\n#\n")
    page = Tags(home)
    assert page.title == "<b> · Site" and page.declarations == ["doctype html"], home
    names = [tag for tag, _ in page.tags]
    assert [names.count(tag) for tag in ("html", "head", "title", "body", "main", "p", "b")] == [1, 1, 1, 1, 1, 1, 0], home
    assert ("body", {"class": '"x'}) in page.tags, home
    styles = [a["href"] for tag, a in page.tags if a.get("rel") == "stylesheet"]
    assert styles == ["/css/a.css", "https://e.org/badge.css"], home
    assert Tags(small).tags[-2:] == [("body", {}), ("p", {})], small


def run(cli, work, *args):
    return subprocess.run([cli, *args], cwd=work, capture_output=True, timeout=120)


def both(cli, root, work, name, source):
    """The output on the VM, after the standalone program printed the same."""
    (work / "main.test.kscript").write_text(source, encoding="utf-8")
    for args in (("lock", "main.test.kscript"), ("check", "main.test.kscript", "--locked")):
        done = run(cli, work, *args)
        assert done.returncode == 0, (args, done.stdout, done.stderr)
    done = run(cli, work, "run", "main.test.kscript", "--locked")
    assert done.returncode == 0, (done.stdout, done.stderr)
    output = json.loads(done.stdout)["result"]["output"]
    exe = Path(root, name + (".exe" if os.name == "nt" else ""))
    done = run(cli, work, "build", "main.test.kscript", "--out", str(exe), "--locked")
    assert done.returncode == 0, (done.stdout, done.stderr)
    standalone = subprocess.run([exe], cwd=root, capture_output=True, timeout=30)
    assert standalone.returncode == 0 and standalone.stdout.decode() == output + "\n", standalone
    return output


def main(cli):
    with tempfile.TemporaryDirectory() as root:
        work = Path(root, "app")
        work.mkdir()
        deps = {}
        for name in ("html", "view"):
            shutil.copytree(LIBS / f"kscript-{name}", work / f"kscript-{name}")
            deps[f"kscript/{name}"] = {"path": f"kscript-{name}"}
        (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
        check(both(cli, root, work, "page", SOURCE))
        print("Page documents rendered with escaping, and unsafe addresses and files refused, on the locked VM and standalone")
        # An older compiler does not know the tag.
        (work / "probe.kscript").write_text('import "kscript/view" as view\nview P(p: view.Page) {\n    ```html\n    <k:page p></k:page>\n    ```\n}\n', encoding="utf-8")
        known = run(cli, work, "lock", "probe.kscript")
        if known.returncode:
            assert json.loads(known.stdout)["diagnostics"][0]["code"] == "KS_VIEW", known.stdout
            print("::warning title=Skipped test::Skipped <k:page>: this compiler does not have it")
            return
        check_tag(both(cli, root, work, "tag", TAG))
        print("<k:page> wrote the document on the locked VM and standalone")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
