"""The components of tests/fixtures/live/parts.kscript, for live.py."""

import html
import re


def buttons(page):
    """The label or text of each button, its component and its call."""
    found = {}
    for label, name, call, text in re.findall(r'<button *(?:aria-label="([^"]*)" )?form="live-([^"]+)-f" name="_call" value="([^"]+)"[^>]*>([^<]*)</button>', page):
        found.setdefault(html.unescape(label) or text, (name, html.unescape(call)))
    return found


def text(page, name):
    return html.unescape(re.search(rf'id="{name}"[^>]*>(.*?)</', page, re.S)[1])


def events(page):
    """Each event of the page: its component's form, words, kind and call."""
    return [line.split(" ", 2) for found in re.findall(r'data-on="([^"]*)"', page) for line in html.unescape(found).split("\n")]


def nested(site):
    """Each row keeps its count wherever it stands, and what holds it hears it."""
    at = "/nested"
    page = site.ask(at)[2]
    assert page.count("<script") == 1

    def press(page, label, status=200, **headers):
        name, call = buttons(page)[label]
        got, _, answer = site.press(page, name, call, path=at, **headers)
        assert got == status, (label, got)
        return answer

    page = press(page, "Row 1 is 0")
    page = press(page, "Five for 1")
    assert "Row 1 is 6" in page and "Row 2 is 0" in page
    # The list that holds it heard both, the other list neither, and the one
    # that asks for the whole page both.
    assert (text(page, "total-a"), text(page, "total-b"), text(page, "tally")) == ("6", "0", "6")
    page = press(page, "Five for 7")
    assert (text(page, "total-a"), text(page, "total-b"), text(page, "tally")) == ("6", "5", "11")
    # The rows change places and keep what they counted.
    page = press(page, "Turn a")
    assert re.findall(r"Row (\d) is (\d+)", page) == [("3", "0"), ("1", "6"), ("2", "0"), ("7", "5"), ("8", "0")]
    page = press(page, "Drop 3")
    assert re.findall(r"Row (\d) is (\d+)", page)[0] == ("1", "6")
    # What was refused is not heard.
    refused = press(page, "Refuse 1", 403)
    assert text(refused, "tally") == "11" and "Row 1 is 6" in refused
    # The script gets the outermost components alone.
    parts = press(page, "Row 1 is 6", X_KScript_Component="1")
    assert "<h1" not in parts and parts.count('<section id="live-rows') == 2 and text(parts, "tally") == "12"
    # Nobody can press what only listens.
    names = re.findall(r'data-live="((?:rows|tally)-\d)"', page)
    for call in ('heard {"times":99}', "heard", 'one {"times":99}', "one"):
        for name in names:
            assert site.press(page, name, call, {"times": "99"}, path=at)[0] == 403, call


def filled(site):
    """An event fills only the inputs that its own element says."""
    at = "/keys"
    page = site.ask(at)[2]
    assert ["keydown.enter", "-", "key"] in events(page) and ["keydown.escape", "-", 'say {"what":"escape"}'] in events(page)

    def send(status, call, page=page, **fields):
        fields = {("_event." + name[1:] if name.startswith("_") and name != "_kind" else name): value for name, value in fields.items()}
        got, _, answer = site.press(page, "keys-1", call, fields, path=at)
        assert got == status, (call, fields, got)
        return text(answer, "last")

    assert send(200, "key", _kind="-", _key="Enter") == "key Enter"
    assert send(200, "key", _kind="-", _key="<b>" * 5) == "key " + "<b>" * 5
    assert send(200, "point", _kind="-", _x="3", _y="4") == "at point"
    # An input that is missing, of another type, or one that the event does not fill.
    assert send(422, "key", _kind="-") == ""
    assert send(422, "point", _kind="-", _x="a", _y="4") == ""
    assert send(200, 'say {"what":"escape"}', _kind="-", _what="mine") == "escape"
    # A call that only an event makes, sent as a button would.
    send(403, "key")
    send(403, "key", key="Enter")
    send(403, "key", _kind="card", _key="Enter")
    send(403, 'say {"what":"other"}', _kind="-")


def moved(site):
    """Only what the page shows can be dropped, and only where it takes it."""
    at = "/board"
    page = site.ask(at)[2]
    left, right = 'place {"column":"left"}', 'place {"column":"right"}'
    assert ["sort", "card", left] in events(page) and ["drop", "card", "erase"] in events(page)
    lists = lambda page: [re.findall(r"Card (\d)", part) for part in page.split('id="right"')]

    def send(status, call, kind="card", page=page, **values):
        got, _, answer = site.press(page, "board-1", call, {"_kind": kind, **{f"_event.{name}": value for name, value in values.items()}}, path=at)
        assert got == status, (call, values, got)
        return answer

    turned = send(200, left, item="3", at="0")
    assert lists(turned) == [["3", "1", "2"], ["4"]]
    # The one that is dragged stands in the list after the one it is dropped on.
    crossed = send(200, right, page=turned, item="3", at="1")
    assert lists(crossed) == [["1", "2"], ["4", "3"]]
    assert lists(send(200, "erase", page=crossed, item="4")) == [["1", "2"], ["3"]]
    for item in ("9", "", "1 ", "<b>", "x" * 5000):
        send(403, left, item=item, at="0")
    send(403, left, kind="other", item="1", at="0")
    send(403, left, kind="-", item="1", at="0")
    send(403, 'place {"column":"bin"}', item="1", at="0")
    send(422, left, at="0")
    for place in ("", "x", "1.5", "99999999999999999999"):
        send(422, left, item="1", at=place)


def later(site):
    """The part and its arguments wait until somebody sees the place."""
    # Its argument would fail, so the page shows that nobody asked it yet.
    assert site.ask("/lazy?year=-1")[0] == 200
    status, _, page = site.ask("/lazy")
    assert status == 200 and "Loading sales" in page and "Sales of" not in page
    status, _, page = site.press(page, "sales-later-1", "show", path="/lazy")
    assert status == 200 and "Sales of 2026" in page and "Loading sales" not in page, (status, page)
    # It stays, and what is in it works.
    name, call = buttons(page)["Seen 0"]
    status, _, page = site.press(page, name, call, path="/lazy")
    assert status == 200 and "Seen 1" in page and "Sales of 2026" in page
    assert site.press(site.ask("/lazy")[2], "sales-later-1", "look", path="/lazy")[0] == 403


def going(site):
    """An action leads on to a page of this site, or gives a file."""
    page = site.ask("/going")[2]
    name = lambda label: buttons(page)[label]
    status, headers, _ = site.press(page, *name("Leave"), path="/going")
    assert status == 303 and headers["Location"] == "/order"
    status, _, parts = site.press(page, *name("Leave"), path="/going", X_KScript_Component="1")
    assert status == 200 and re.search(r'<a hidden data-go href="([^"]+)">', parts)[1] == "/order"
    status, headers, body = site.press(page, *name("Give"), path="/going")
    assert status == 200 and body == "tea,1\n" and headers["Content-Disposition"].startswith("attachment")
    parts = site.press(page, *name("Give"), path="/going", X_KScript_Component="1")[2]
    assert 'data-file="dGVhLDEK"' in parts and "<section" in parts
    # Another site is a mistake of the program, never a place to go.
    status, headers, _ = site.press(page, *name("Away"), path="/going")
    assert status == 500 and headers["Location"] is None


def gone(site):
    """The action removed the record that its page shows. It still leads on."""
    script = {"X_KScript_Component": "1"}
    number = iter(range(1, 100))

    def press(label, at="/reader/", **headers):
        path = at + str(next(number))
        status, _, page = site.ask(path)
        assert status == 200
        answer = site.press(page, *buttons(page)[label], path=path, **headers)
        assert site.ask(path)[0] == 404
        return answer

    for at in ("/reader/", "/reader-text/"):
        status, headers, _ = press("Erase", at)
        assert status == 303 and headers["Location"] == "/order"
        status, _, parts = press("Erase", at, **script)
        assert status == 200 and re.search(r'<a hidden data-go href="([^"]+)">', parts)[1] == "/order"
        status, headers, body = press("Take", at)
        assert (status, body) == (200, "x") and headers["Content-Disposition"].startswith("attachment")
        status, _, parts = press("Take", at, **script)
        # The name is as clean as that of any other file.
        name = re.search(r'data-name="([^"]*)" data-file="eA=="', parts)[1]
        assert status == 200 and name.isascii() and name.endswith(".csv")
        assert press("Only", at)[0] == press("Only", at, **script)[0] == 404


def beside(site):
    """A part that fails takes nothing with it that stands beside it."""
    page = site.ask("/beside")[2]
    assert "Not there now" in page and page.count("<script") == 1 and page.count("data-show=\"failed\"") == 2
    status, _, parts = site.press(page, "seen-1", "seen", {"_kind": "-"}, path="/beside", X_KScript_Component="1")
    assert status == 200 and "Seen 1 times" in parts and "data-live=\"tally-1\"" in parts


def misplaced(site):
    assert [site.ask("/wrong/" + kind)[0] for kind in ("none", "form", "table")] == [200, 500, 500]


def large(site):
    """Hundreds of components on one page."""
    page = site.ask("/many/300")[2]
    name, call = buttons(page)["Row 299 is 0"]
    # The browser sends only those that changed.
    from live import seal
    body = [("_seal", seal(page, name)), ("_call", call)]
    status, _, parts = site.ask("/many/300?_live=" + name, body, X_KScript_Component="1")
    assert status == 200 and "Row 299 is 1" in parts


def parts(site):
    for case in (nested, filled, moved, later, going, gone, beside, misplaced, large):
        case(site)
