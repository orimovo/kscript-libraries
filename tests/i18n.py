"""Run the i18n package cases in a locked VM app and a standalone executable."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-i18n"
IMPORT = 'import "kscript/i18n" as i18n\n'
INVALID = [
    'i18n.pageLanguage("/", [])',
    'i18n.pageLanguage("/", ["en", "EN"])',
    'i18n.languageRedirect("/", ["en", "fr-//host"], asked: "fr")',
    'i18n.translate({en: "bad"}, "hello", "en")',
    'i18n.translate({en: {hello: 42}}, "hello", "en")',
    'i18n.plural(1, "pl")',
    'i18n.longDate("2026-01-01", "cy")',
    'i18n.number(1234.5, "nl")',
    'i18n.money(GBP1, "en_GB")',
    'i18n.percent(0.5, "")',
    'i18n.ordinal(1, "english")',
    'i18n.list(["a"], "sv")',
    'i18n.timeAgo(1h, "ar")',
    'i18n.longDuration(1h, "ko")',
    'i18n.fileSize(1, "pl")',
    'i18n.fileSize(-1, "en")',
    'i18n.translate({en: {cart: {title: "Basket"}}}, "cart", "en")',
    'i18n.translate({en: {items: {other: 42}}}, "items", "en", count: 2)',
    'i18n.translate({pl: {items: {other: "x"}}}, "items", "pl", count: 2)',
]


def check(kscript, root):
    app = root / "app"
    package = shutil.copytree(PACKAGE, app / PACKAGE.name)
    manifest = {"schemaVersion": 1, "dependencies": {"kscript/i18n": {"path": package.name}}}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    entry = app / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def probe(script):
        entry.write_text(IMPORT + script + "\n", encoding="utf-8", newline="\n")

    def cli(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        proc = subprocess.run([kscript, command, entry.name, *args, *flags],
                              cwd=app, env=env, capture_output=True, timeout=120)
        assert (proc.returncode == 0) == (error is None), (command, proc, entry.read_text())
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (entry.read_text(), doc)
        else:
            return doc["result"]

    # Exercise the same test cases with a package import on both backends.
    source = (package / "src" / "i18n.test.kscript").read_text(encoding="utf-8")
    names = re.findall(r"^fn (test\w+)\(\)", source, re.MULTILINE)
    assert names
    cases = source.removeprefix('import "./index.kscript" as i18n\n')
    probe(cases + "".join(f"\n{name}()" for name in names) + '\necho "passed"')
    cli("lock")
    dependency = cli("tree", "--why", "kscript/i18n")
    assert dependency["origin"] == "local" and dependency["effectiveGrants"] == [], dependency
    cli("check")
    assert cli("run")["output"] == "passed"
    exe = root / ("app.exe" if os.name == "nt" else "standalone")
    cli("build", "--out", exe)
    proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)
    assert proc.returncode == 0 and proc.stdout == b"passed\n", proc

    for call in INVALID:
        probe("echo " + call)
        cli("check")
        cli("run", error="KS_THROW")
    for call, error in (
        ('i18n.pageLanguage(1, ["en"])', "KS_TYPE"),
        ('i18n.validTag("fr")', "KS_PRIVATE"),
        ('i18n.number("1234.5", "en")', "KS_TYPE"),
        ('i18n.number(GBP5, "en")', "KS_TYPE"),
        ('i18n.number(1, "en", decimals: 16)', "KS_REFINEMENT"),
        ('i18n.percent(0.5, "en", decimals: -1)', "KS_REFINEMENT"),
        ('i18n.money(9.5, "en")', "KS_TYPE"),
        ('i18n.timeAgo(3600, "en")', "KS_TYPE"),
        ('hostRead("secret")', "KS_CALL"),
    ):
        probe("echo " + call)
        cli("check", error=error)
    probe('let places = "1234567890123456".length\necho i18n.number(1, "en", decimals: places)')
    cli("check")
    cli("run", error="KS_REFINEMENT")
    probe('echo i18n.pageLanguage("/", ["en"])')
    with (package / "src" / "index.kscript").open("a", encoding="utf-8") as source:
        source.write("\n// changed after lock\n")
    cli("run", error="KS_LOCK_DRIFT")
    print(f"{len(names)} locked i18n cases passed on VM and standalone without grants. "
          f"Rejected {len(INVALID)} invalid configurations on VM.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
