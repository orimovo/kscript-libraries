"""Close an issue through a plain form and a component, on the VM and standalone.

Run with python3 -B tests/issues_web.py /path/to/kscript /path/to/kscript-services.
Both run over a private loopback listener, with disposable SQLite stores. The
component runs as a whole page and as the browser client asks for it. Add --browser for
Chromium with scripts on and off (see issues_web.js). It needs Node with
Playwright on its module path, and openssl for a disposable certificate.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import html
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
from urllib.parse import urlencode

from browser_auth import configure, tls_front
from web import listening
from webstack import FORM, ROOT, SUFFIX, run


HOST = "issues.example.test"
ORIGIN = "https://" + HOST
PASSWORD = "Disposable passphrase!"
TITLE = 'Joë\'s <script>alert("x")</script> & {csrf} $1'
OTHER = "Team nine issue"
CLIENT = r'<script type="module" src="/_live/component\.\w+\.js"></script>'
WORKER = {"kscript/job", "kscript/queue", "kscript/worker"}
# (account, team, may edit). The outsider has an account and no membership.
ACCOUNTS = [("editor", 7, 1), ("reader", 7, 0), ("outsider", None, 0), ("neighbour", 9, 1)]


def prepare(cli, app):
    shutil.copytree(ROOT / "examples/issues-web", app)
    manifest = app / "kscript.json"
    original = manifest.read_text(encoding="utf-8")
    spec = json.loads(original)
    for dep in spec["dependencies"].values():
        if "path" not in dep:
            continue  # A developer tool comes with the CLI.
        shutil.copytree(ROOT / "libraries" / dep["path"], app / dep["path"])
    # Each service delegation is needed, and the listener right is too.
    for name, dep in spec["dependencies"].items():
        # Only the worker entry imports these.
        entry = "worker.kscript" if name in WORKER else "main.kscript"
        for grant in ("service", "listen"):
            if dep.pop(grant, False):
                manifest.write_text(json.dumps(spec), encoding="utf-8")
                run([cli, "lock", entry], app, "KS_GRANT")
                dep[grant] = True
    manifest.write_text(original, encoding="utf-8")
    # A slot the record does not have fails at compile time.
    run([cli, "lock"], app)
    views = app / "views.kscript"
    source = views.read_text(encoding="utf-8")
    views.write_text(source.replace("{record.issue.title}</h1>", "{record.issue.titel}</h1>"), encoding="utf-8")
    run([cli, "check"], app, "KS_FIELD")
    # A page can name only a declared action.
    views.write_text(source.replace("action close(", "fn close("), encoding="utf-8")
    run([cli, "check"], app, "KS_NAME")
    views.write_text(source, encoding="utf-8")
    # A store that takes another revision type does not meet the contract.
    store = app / "store.kscript"
    source = store.read_text(encoding="utf-8")
    struct = source.index("export struct Database")
    store.write_text(source[:struct] + source[struct:].replace("expected: int", "expected: string"), encoding="utf-8")
    run([cli, "check"], app, "KS_CONTRACT")
    store.write_text(source, encoding="utf-8")
    # A job field of the wrong type is refused before the worker runs.
    worker = app / "worker.kscript"
    source = worker.read_text(encoding="utf-8")
    worker.write_text(source.replace("team: row.team, issue", 'team: "seven", issue'), encoding="utf-8")
    run([cli, "lock", "worker.kscript"], app, "KS_TYPE")
    worker.write_text(source, encoding="utf-8")
    # The write is reached only by an editor whose request describes a close.
    shutil.copyfile(ROOT / "tests/issue-contract.test.kscript", app / "contract.test.kscript")
    run([cli, "lock", "contract.test.kscript"], app)
    run([cli, "run", "contract.test.kscript", "--locked"], app)
    (app / "contract.test.kscript").unlink()

    # Fixtures: accounts, and a direct store call that skips every route check.
    calls = "".join(
        f'let {name} = auth.register("{name}@example.test", "{PASSWORD}") ?? '
        'throw Seed "Account exists"\n'
        + (f'if not sql.execute("INSERT INTO members (subject, team, editor) VALUES ($1, $2, $3)", '
           f'params: [{name}.subject, {team}, {editor}]).ok => throw Seed "member"\n' if team else "")
        for name, team, editor in ACCOUNTS)
    (app / "seed.kscript").write_text(
        'import "kscript/auth" as auth\nimport "kscript/sql" as sql\n' + calls, encoding="utf-8")
    (app / "refused.kscript").write_text(
        'import "kscript/sql" as sql\nimport "./store.kscript" as store\n'
        'let issues = store.Database()\n'
        'let found = sql.query("SELECT subject, editor, team FROM members WHERE editor = 0 OR team = 9 ORDER BY team")\n'
        'if found.rows.length != 2 => throw Probe "Expected a reader and a neighbour"\n'
        'if issues->close(found.rows[0].subject, 7, 7, 12) != store.WriteResult.denied => throw Probe "reader"\n'
        # The neighbour owns an issue 7 too, so only their own team's row may move.
        'if issues->close(found.rows[1].subject, 8, 9, 12) != store.WriteResult.missing => throw Probe "missing"\n'
        # Naming another team in the call moves neither team's issue.
        'if issues->close(found.rows[1].subject, 7, 7, 12) != store.WriteResult.conflict => throw Probe "team"\n'
        'if issues->close("0"->repeat(64), 7, 7, 12) != store.WriteResult.missing => throw Probe "stranger"\n',
        encoding="utf-8")


def build(cli, app, entry):
    run([cli, "lock", entry + ".kscript"], app)
    run([cli, "check", entry + ".kscript", "--locked"], app)
    output = app / (entry + SUFFIX)
    run([cli, "build", entry + ".kscript", "--out", output, "--locked"], app)
    return output


def sql(path, query, *params):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        with db:
            return db.execute(query, params).fetchall()


def browser(address):
    def request(path, status=200, cookie=None, data=None, **extra):
        headers = {"Host": HOST}
        if cookie:
            headers["Cookie"] = cookie
        if data is not None:
            headers.update({"Origin": ORIGIN, "Content-Type": FORM, "Sec-Fetch-Site": "same-origin"})
        headers.update(extra)
        with closing(http.client.HTTPConnection(*address, timeout=12)) as client:
            client.request("POST" if data is not None else "GET", path,
                           urlencode(data) if data is not None else None, headers)
            response = client.getresponse()
            body = response.read().decode()
        assert response.status in ([status] if isinstance(status, int) else status), (path, status, response.status)
        assert response.getheader("Cache-Control") == "no-store"
        # Only the component's own page loads the client, and nothing else.
        assert "<script" not in re.sub(CLIENT, "", body, count=1)
        # Without this a real browser posts `Origin: null` and is refused.
        assert "<form" not in body or "<html" not in body or response.getheader("Referrer-Policy") == "same-origin"
        assert not re.search(CLIENT, body) or path.startswith("/cards/")
        issued = response.getheader("Set-Cookie", "")
        if issued:
            assert issued.endswith("; Secure; HttpOnly; SameSite=Lax")
        return body, issued.split(";")[0], response

    return request


def token(page):
    tokens = set(re.findall(r'name="csrf" value="([a-f0-9]{64})"', page))
    assert len(tokens) == 1
    return tokens.pop()


def sign_in(request, name):
    page, guest, _ = request("/login")
    fields = dict(csrf=token(page), address=f"{name}@example.test", password=PASSWORD)
    request("/login", 403, guest, dict(fields, password="Incorrect passphrase!"))
    _, cookie, response = request("/login", 303, guest, fields)
    assert response.getheader("Location") == "/login" and cookie != guest
    return cookie, token(request("/login", cookie=cookie)[0])


def state(store):
    return (sql(store, "SELECT team, id, closed, revision FROM issues ORDER BY team, id"),
            sql(store, "SELECT team, issue, revision, sent FROM outbox ORDER BY team, issue, revision"),
            sql(store, "SELECT team, issue, revision FROM notices ORDER BY team, issue, revision"))


def exercise(request, store):
    """The hand-written form."""
    start = state(store)
    base, path = "/issues", "/issues/7"
    close = path + "/close"
    request(path, 403)
    accounts = {name: sign_in(request, name) for name, _, _ in ACCOUNTS}
    cookie, csrf = accounts["editor"]
    reader, reader_csrf = accounts["reader"]
    outsider, outsider_csrf = accounts["outsider"]
    neighbour, neighbour_csrf = accounts["neighbour"]

    page = request(path, cookie=cookie)[0]
    assert "&lt;script&gt;" in page and OTHER not in page
    assert "Joë&#39;s" in page and "&#123;csrf}" in page
    assert page.count(f'action="{close}"') == 1 and 'name="revision" value="12"' in page
    assert token(page) == csrf
    assert "<form" not in request(path, cookie=reader)[0]
    other = request(path, cookie=neighbour)[0]
    assert OTHER in other and "Joë" not in other
    assert "Joë" not in request(path, 404, outsider)[0]
    for missing in ["/8", "/07", "/x", "/9999999999999999999"]:
        request(base + missing, 404, cookie)

    # The browser sends the hidden fields and the button that was pressed.
    sent = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', page))
    assert sent == dict(csrf=csrf, team="7", revision="12")
    fields = dict(csrf=csrf, team=7, revision=12)
    # Every refusal below must leave the store exactly as it was.
    request(close, 403, None, fields)
    request(close, 403, reader, dict(fields, csrf=reader_csrf))
    request(close, 404, outsider, dict(fields, csrf=outsider_csrf))
    request(close, 403, cookie, dict(fields, csrf=reader_csrf))
    request(close, 403, cookie, dict(fields, csrf="0" * 64))
    for missing in fields:
        request(close, 422, cookie, {k: v for k, v in fields.items() if k != missing})
    request(close, 403, cookie, fields, Origin="https://elsewhere.example.test")
    request(close, 403, cookie, fields, **{"Sec-Fetch-Site": "cross-site"})
    request(close, 403, cookie, fields, Authorization="Bearer " + "0" * 64)
    request(close, 415, cookie, fields, **{"Content-Type": "text/plain"})
    request(close, 400, cookie, [*fields.items(), ("revision", "12")])
    for extra in [dict(id=8), dict(owner="neighbour"), dict(closed=0), dict(issue=8), dict(editor="true")]:
        request(close, 422, cookie, dict(fields, **extra))
    for revision in ["", "012", "-1", "12.0", "9" * 40]:
        request(close, 422, cookie, dict(fields, revision=revision))
    for team in ["", "07", "2147483648"]:
        request(close, 422, cookie, dict(fields, team=team))
    request(close, 422, cookie, dict(fields, revision=2147483648))
    request(base + "/2147483648", 404, cookie)
    request(close, 405, cookie)
    request(base + "/8/close", 404, cookie, fields)
    page = request(close, 409, cookie, dict(fields, revision=11))[0]
    assert 'name="revision" value="12"' in page
    assert state(store) == start

    # A right revoked after the page was read stops the write.
    subject = sql(store, "SELECT subject FROM members WHERE team = 7 AND editor = 1")[0][0]
    sql(store, "UPDATE members SET editor = 0 WHERE subject = ?", subject)
    request(close, 403, cookie, fields)
    assert state(store) == start
    sql(store, "UPDATE members SET editor = 1 WHERE subject = ?", subject)

    # A page shown for one team cannot close the same id in another, even when
    # the caller has moved there and the revision matches.
    sql(store, "UPDATE members SET team = 9 WHERE subject = ?", subject)
    assert 'name="team" value="9"' in request(path, cookie=cookie)[0]
    request(close, 409, cookie, fields)
    assert state(store) == start
    sql(store, "UPDATE members SET team = 7 WHERE subject = ?", subject)

    # A failure after the update rolls the whole transaction back.
    sql(store, "INSERT INTO outbox (team, issue, revision) VALUES (7, 7, 13)")
    request(close, 503, cookie, fields)
    assert state(store)[0] == start[0]
    sql(store, "DELETE FROM outbox")
    assert state(store) == start

    _, _, response = request(close, 303, cookie, fields)
    assert response.getheader("Location") == path
    page = request(path, cookie=cookie)[0]
    assert "Closed" in page and "<form" not in page
    closed = state(store)
    assert closed[0] == [(7, 7, 1, 13), (9, 7, 0, 12)] and closed[1] == [(7, 7, 13, 0)]
    assert "Closed" in request(close, 409, cookie, fields)[0]
    request(close, 403, reader, dict(fields, csrf=reader_csrf, revision=13))
    assert state(store) == closed

    # Two submissions of one revision make one change and one outbox row.
    def submit(_):
        return request(close, [303, 409], neighbour, dict(fields, csrf=neighbour_csrf, team=9))[2].status

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit, range(2))) == [303, 409]
    assert state(store)[1] == [(7, 7, 13, 0), (9, 7, 13, 0)]

    request("/logout", 403, cookie, dict(csrf=reader_csrf))
    request("/logout", 303, cookie, dict(csrf=csrf))
    request(path, 403, cookie)


def exercise_card(request, store, parts):
    """The component. A press comes back to the page that drew its button."""
    start = state(store)
    path, press = "/cards/7", "/cards/7?_live=issuecard-1"
    asked = {"X-KScript-Component": "1"} if parts else {}
    accounts = {name: sign_in(request, name)[0] for name, _, _ in ACCOUNTS}
    cookie, reader, neighbour = (accounts[name] for name in ("editor", "reader", "neighbour"))

    def drawn(who, at=path):
        page = request(at, cookie=who)[0]
        call = re.findall(r'name="_call" value="([^"]+)"', page)
        return page, dict(_seal=re.search(r'name="_seal" value="([^"]+)"', page)[1], _call=html.unescape(call[0]) if call else "")

    request(path, 403)
    page, fields = drawn(cookie)
    assert re.search(CLIENT, page) and "&lt;script&gt;" in page and OTHER not in page
    # Nothing that the page passed in is on the page, apart from the call.
    subject = sql(store, "SELECT subject FROM members WHERE team = 7 AND editor = 1")[0][0]
    assert fields["_call"] == 'close {"revision":12,"team":7}' and subject not in page
    _, seen = drawn(reader)
    assert seen["_call"] == "" and OTHER in drawn(neighbour)[0]
    request(path, 404, accounts["outsider"])

    def refuse(status, who=cookie, data=None, at=press, **extra):
        page = request(at, status, who, dict(fields, **(data or {})), **asked, **extra)[0]
        assert state(store) == start
        return page

    refuse(403, None)
    refuse(409, reader)
    refuse(403, reader, dict(_seal=seen["_seal"]))
    refuse(404, accounts["outsider"])
    refuse(404, at="/cards/8?_live=issuecard-1")
    refuse(409, at="/cards/7?_live=issuecard-2")
    refuse(403, **{"Sec-Fetch-Site": "cross-site"})
    for call in ("close", "close ", 'close {"revision":11,"team":7}', 'close {"revision":12,"team":9}', 'close {"team":7,"revision":12}', "view", "apply"):
        assert ("<html" in refuse(403, data=dict(_call=call))) != parts
    for extra in ("team", "record", "_set.message", "_set.record"):
        refuse(403, data={extra: "1"})

    # A right revoked, a team changed or an issue changed after the page was drawn.
    for change, undo in (("UPDATE members SET editor = 0 WHERE team = 7 AND subject = ?", "UPDATE members SET editor = 1 WHERE subject = ?"),
                         ("UPDATE members SET team = 9 WHERE subject = ?", "UPDATE members SET team = 7 WHERE subject = ?")):
        sql(store, change, subject)
        refuse(403)
        sql(store, undo, subject)
    sql(store, "UPDATE issues SET revision = 13 WHERE team = 7")
    fresh = request(press, 403, cookie, fields, **asked)[0]
    assert "&quot;revision&quot;:13" in fresh and 'role="alert"' in fresh
    sql(store, "UPDATE issues SET revision = 12 WHERE team = 7")

    # A failure after the update rolls the whole transaction back and says so.
    sql(store, "INSERT INTO outbox (team, issue, revision) VALUES (7, 7, 13)")
    assert '<p role="alert">' in request(press, 200, cookie, fields, **asked)[0]
    assert state(store)[0] == start[0]
    sql(store, "DELETE FROM outbox")

    page = request(press, 200, cookie, fields, **asked)[0]
    assert "Closed" in page and "Close issue" not in page and '<p role="alert">' not in page
    closed = state(store)
    assert closed[0] == [(7, 7, 1, 13), (9, 7, 0, 12)] and closed[1] == [(7, 7, 13, 0)]
    # The button is gone, so pressing it again changes nothing.
    request(press, 403, cookie, fields, **asked)
    assert state(store) == closed

    # Two presses at once make one change and one outbox row.
    _, other = drawn(neighbour)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: request(press, [200, 403], neighbour, other, **asked), range(2)))
    assert state(store)[1] == [(7, 7, 13, 0), (9, 7, 13, 0)]


def chromium(address, store, folder):
    with tls_front(HOST, address, folder) as port:
        config = dict(origin=ORIGIN, host=HOST, port=port, backend=address[1], store=store, password=PASSWORD)
        subprocess.run(["node", ROOT / "tests/issues_web.js"], input=json.dumps(config).encode(), env=dict(os.environ), timeout=120, check=True)


def verify(cli, provider, root, visual=False):
    web = root / "web"
    prepare(cli, web)
    # Each entry has its own lock, so each gets its own copy of the application.
    built = {}
    for entry in ["migrate", "seed", "refused", "worker"]:
        shutil.copytree(web, root / entry)
        built[entry] = (root / entry, build(cli, root / entry, entry))
    server = build(cli, web, "main")
    for native in (False, True):
        private = root / ("native" if native else "vm")
        private.mkdir(mode=0o700)
        stores = {name: str(private / (name + ".sqlite")) for name in ["database", "identity", "jobs"]}
        store = stores["database"]
        # The server has no queue and the worker has no sessions.
        service = configure(provider, private / "app", {k: stores[k] for k in ["database", "identity"]} | {"crypto": True})
        background = configure(provider, private / "worker", {k: stores[k] for k in ["database", "jobs"]})

        def execute(entry, grant, error=None):
            directory, executable = built[entry]
            command = [executable] if native else [cli, "run", executable.stem + ".kscript"]
            lock = [] if native else ["--locked"]
            run([*command, "--service", grant, *lock], directory, error)

        execute("migrate", background)
        execute("seed", service)
        for team, title in [(7, TITLE), (9, OTHER)]:
            sql(store, "INSERT INTO issues (team, id, title, revision) VALUES (?, 7, ?, 12)", team, title)
        start = state(store)
        execute("refused", service)
        assert state(store) == start

        flags = ["--service", service, "--workers", "2"]
        command = ([server, "--serve", "--listen", "127.0.0.1:0", *flags] if native else
                   [cli, "serve", "--port", "0", *flags, "--locked"])
        with listening(command, web) as (_, address):
            def reset():
                sql(store, "UPDATE issues SET closed = 0, revision = 12, change = ''")
                sql(store, "DELETE FROM outbox")

            send = browser(address)
            exercise(send, store)
            # The component starts from the same rows as the form.
            for parts in (False, True):
                reset()
                exercise_card(send, store, parts)
            if visual:
                reset()
                chromium(address, store, private)
                reset()
                sql(store, "UPDATE issues SET closed = 1, revision = 13")
                sql(store, "INSERT INTO outbox (team, issue, revision) VALUES (7, 7, 13), (9, 7, 13)")

        execute("worker", background)
        delivered = [(7, 7, 13), (9, 7, 13)]
        assert state(store)[2] == delivered
        assert not sql(stores["jobs"], "SELECT id FROM jobs")
        # A crash between queueing and marking redelivers. One notice remains.
        sql(store, "UPDATE outbox SET sent = 0")
        execute("worker", background)
        assert state(store)[2] == delivered
        assert [row[3] for row in state(store)[1]] == [1, 1]
        assert not sql(stores["jobs"], "SELECT id FROM jobs")
        # A number outside the declared bounds is refused before it is queued.
        sql(store, "UPDATE outbox SET sent = 0, revision = -1 WHERE team = 7")
        execute("worker", background, "KS_REFINEMENT")
        assert state(store)[2] == delivered
        assert not sql(stores["jobs"], "SELECT id FROM jobs")
        sql(store, "UPDATE outbox SET sent = 1, revision = 13 WHERE team = 7")
        # A delivery that keeps failing must not end in a successful run.
        sql(store, "DELETE FROM notices")
        sql(store, "UPDATE outbox SET sent = 0 WHERE team = 7")
        sql(store, "CREATE TRIGGER broken BEFORE INSERT ON notices BEGIN SELECT RAISE(ABORT, 'broken'); END")
        for attempt in (1, 2, 3):
            execute("worker", background, "KS_THROW" if attempt == 3 else None)
            sql(stores["jobs"], "UPDATE jobs SET available_at = 0")
        execute("worker", background, "KS_THROW")
        # The failed job stays, with one record of why it failed.
        jobs = [name for (name,) in sql(stores["jobs"], "SELECT name FROM jobs ORDER BY id")]
        assert not state(store)[2] and jobs[0] == "notices" and len(jobs) == 2 and jobs[1].startswith("ks-why-"), jobs
        sql(store, "DROP TRIGGER broken")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        verify(args.cli.resolve(strict=True), args.provider.resolve(strict=True), Path(directory).resolve(), args.browser)
    print("Issue tracker passed for the form and the component: authorised edit, denied edits without effects, outbox delivered once")
