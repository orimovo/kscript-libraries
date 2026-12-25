"""The task board of examples/board, on the VM and as a built program.

Run with python3 -B tests/board.py /path/to/kscript /path/to/kscript-services.
Add --browser for tests/board_browser.js. It needs Node with Playwright.
"""

import argparse
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import newer
from live import Site, ids, refused
from live_parts import buttons, events
from web import listening
from webstack import ROOT, SUFFIX, run

SHAPE = re.compile(r'<li [^>]*data-item="(\d+)"[^>]*>(.*?)</li>', re.S)


def columns(page):
    """The items of each column, by name."""
    lists = re.findall(r'<ul class="column" aria-label="([^"]+)"[^>]*>(.*?)</ul>', page, re.S)
    return {name: [int(item) for item, _ in SHAPE.findall(rows)] for name, rows in lists}


def exercise(site):
    page = site.ask("/")[2]

    def press(call, status=200, page=page, name="board-1", path="/", **fields):
        got, _, answer = site.press(page, name, call, fields, path)
        assert got == status, (call, fields, got)
        return answer

    def drop(call, item, at=None, status=200, page=None, path="/"):
        more = {} if at is None else {"_event.at": at}
        return press(call, status, page, path=path, _kind="task", **{"_event.item": item}, **more)

    # The form is there only once somebody asks for it.
    press("add", 403, title="Tea")
    page = press("start")
    for title in ("Tea", "<b>Bread</b>", "Milk"):
        page = press("add", page=page, title=title)
    assert columns(page) == {"To do": [1, 2, 3], "Doing": [], "Done": []}
    assert "&lt;b&gt;Bread" in page and "<b>Bread" not in page
    for title in ("", "   ", "x" * 81):
        wrong = press("add", 422, page=page, title=title)
        assert refused(wrong) == ["title"] and columns(wrong) == columns(page)

    # Dropped at a place, at the end, and far outside the list.
    to = lambda column: json.dumps({"column": column}, separators=(",", ":"))
    assert ["sort", "task", "place " + to("doing")] in events(page)
    page = drop("place " + to("todo"), 3, 0, page=page)
    assert columns(page)["To do"] == [3, 1, 2]
    page = drop("place " + to("doing"), 1, 999999, page=page)
    page = drop("place " + to("doing"), 2, -5, page=page)
    assert columns(page) == {"To do": [3], "Doing": [2, 1], "Done": []}
    # A column that the page does not have, and a task that it does not show.
    drop("place " + to("bin"), 1, 0, 403, page)
    drop("place " + to("done"), 9, 0, 403, page)
    drop("erase", 9, status=403, page=page)
    found = site.ask("/?query=milk")[2]
    assert columns(found) == {"To do": [3], "Doing": [], "Done": []}
    drop("erase", 1, status=403, page=found, path="/?query=milk")

    # The card's own buttons, which the board hears.
    name, call = buttons(page)["Move Milk to Done"]
    assert "3 moves" in page and name.startswith("card-")
    page = press(call, page=page, name=name)
    assert columns(page) == {"To do": [], "Doing": [2, 1], "Done": [3]} and "4 moves" in page
    # An open card stays open where it goes, and saves.
    name, call = buttons(page)["Tea"]
    page = press(call, page=page, name=name)
    page = drop("place " + to("done"), 1, 0, page=page)
    assert columns(page)["Done"] == [1, 3] and page.count("<textarea") == 1
    page = press("save", page=page, name=name, title=" Green tea ", text="Hot\r\nand <i>strong</i>")
    assert "Green tea" in page and "<i>strong" not in page and page.count("<textarea") == 1
    assert refused(press("save", 422, page=page, name=name, title="Tea", text="x" * 2001)) == ["text"]
    page = press("close", page=page, name=name)
    assert "Green tea" in buttons(page)

    status, headers, table = site.press(page, "board-1", "fetch")
    assert status == 200 and "board.csv" in headers["Content-Disposition"]
    assert table.splitlines()[0] == "Column,Title,Text" and '"Hot' in table and table.count("Green tea") == 1
    # The figures come when somebody asks.
    assert "To do: " not in page
    assert "Done: 2" in press("show", page=page, name="figures-later-1")
    page = drop("erase", 2, page=page)
    assert columns(page) == {"To do": [], "Doing": [], "Done": [1, 3]}
    done = site.ask("/done")
    assert done[0] == 200 and "Green tea" in done[2] and "Bread" not in done[2]
    assert "style-src 'self'" in done[1]["Content-Security-Policy"]


def check(cli, provider, work, browser):
    app = work / "app"
    shutil.copytree(ROOT / "examples/board", app)
    for package in json.loads((app / "kscript.json").read_text(encoding="utf-8"))["dependencies"]:
        name = package.replace("/", "-")
        shutil.copytree(ROOT / "libraries" / name, app / name)
        newer.loosen(app / name)
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    os.environ["KSCRIPT_HOME"] = str(work / "home")
    exe = work / ("board" + SUFFIX)
    run([cli, "lock", "main.kscript"], app)
    run([cli, "check", "main.kscript", "--locked"], app)
    run([cli, "build", "main.kscript", "--out", exe, "--locked"], app)
    commands = {"vm": ([cli, "serve", "main.kscript", "--port", "0"], ["--locked"]), "built": ([exe, "--serve", "--listen", "127.0.0.1:0"], [])}
    for kind, (command, last) in commands.items():
        for what in ("http", "browser") if browser else ("http",):
            config.write_text(json.dumps({"database": str(work / f"{kind}-{what}.db")}), encoding="utf-8")
            run([cli, "lock", "migrate.kscript"], app)
            run([cli, "run", "migrate.kscript", "--service", service, "--locked"], app)
            run([cli, "lock", "main.kscript"], app)
            with listening([*command, "--service", service, "--public", app / "public", *last], app) as (_, address):
                if what == "http":
                    exercise(Site(address))
                else:
                    given = json.dumps({"origin": "http://%s:%d" % address}).encode()
                    subprocess.run(["node", Path(__file__).with_name("board_browser.js")], input=given, check=True, timeout=300)
        print(kind, "passed")


if __name__ == "__main__":
    options = argparse.ArgumentParser()
    options.add_argument("kscript", type=Path)
    options.add_argument("provider", type=Path)
    options.add_argument("--browser", action="store_true")
    options = options.parse_args()
    if newer.understands(options.kscript.resolve()):
        with tempfile.TemporaryDirectory() as folder:
            check(options.kscript.resolve(strict=True), options.provider.resolve(strict=True), Path(folder).resolve(), options.browser)
        print("task board passed")
