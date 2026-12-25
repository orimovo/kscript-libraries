"""One program in three environments: its mail is shown, caught or sent. Nothing in the program says which.

Run with python3 -B tests/mail_modes.py /path/to/kscript /path/to/kscript-services.
"""

import argparse
import json
from pathlib import Path
import tempfile

from letters import WEB, Application, post
from web import HOST, listening, send


SEND = '''import "kscript/mail" as mail
let note = mail.compose(to: "joan@books.test", from: "shop@books.test", subject: "Welcome", html: "<p>Hi Joan \\u001b[31m</p>" + "-"->repeat(9000) + "end")
echo [note->send(), note->send(mailer: "bulk"), note->send()]->toJson()
'''
UNSIGNED = 'import "kscript/mail" as mail\necho mail.compose(to: "joan@books.test", subject: "Hi", text: "Hi")->send()\n'
FAKE = 'import "kscript/mail" as mail\nmail.fake()\n'
# The program of a site, and a test that looks at what it sent.
SITE = '''import "kscript/mail" as mail
import "kscript/routes" as routes
mail Welcome(from: "shop@books.test", subject: 'Welcome, {name}', text: 'Hi {name}') { to: email, name: string }
fn join(name: string): string {
    return Welcome->send(to: "joan@books.test", name: name).via
}
routes { post("/join/:name", join) }
'''
LOOK = '''import "kscript/mail" as mail
echo mail.sent()->map(fn(note) => note.subject)->toJson()
'''


def modes(app):
    shop = {"email": "shop@books.test"}
    for program in app.programs("send", SEND):
        cmd, flags = program

        def run():
            done = app.run(*cmd, "--service", app.service, *flags)
            text = done.stdout.decode("utf-8")
            sent = json.loads(json.loads(text)["result"]["output"] if flags else text)
            return [(one["accepted"], one["via"], one["code"]) for one in sent], done.stderr.decode("utf-8")

        # Nobody set anything: the mail is shown to whoever runs it, and stays here.
        app.configure({})
        sent, shown = run()
        assert sent == [(True, "log", "")] * 3
        assert shown.count("joan@books.test") == 3 and "Welcome" in shown and "Hi Joan" in shown
        assert "\x1b" not in shown and "end" not in shown and len(shown) < 9000
        assert not list(app.private.glob("*.sqlite*"))

        with post() as server:
            mailers = {name: {"transport": "smtp", "host": "127.0.0.1", "port": server.port, "encryption": "none"}
                       for name in ("shop", "bulk")}
            # In a test: caught, though the mailers are there.
            app.configure({"mail": {"default": "fake", "from": shop, "mailers": mailers}})
            sent, shown = run()
            assert sent == [(True, "fake", "")] * 3 and not shown
            assert not server.heard
            # And on the server. Two a minute, and the third has to wait.
            app.configure({"mail": {"default": "shop", "from": shop, "mailers": mailers, "maxPerMinute": 2}})
            sent, shown = run()
            assert sent == [(True, "shop", ""), (True, "bulk", ""), (False, "", "limit")] and not shown
            assert len(server.letters) == 2
        app.forget()

    app.configure({})
    for program in app.programs("unsigned", UNSIGNED):
        app.start(program, error="KS_THROW")


def shared(app):
    """A test catches what the site sends, because both use one provider. The site is as it always is."""
    app.configure({})
    fake, look = app.programs("fake", FAKE, "fake.test.kscript")[0], app.programs("look", LOOK, "look.test.kscript")[0]
    for cmd, flags in app.programs("site", SITE, "main.kscript"):
        grants = ["--service", app.service, "--listen", "127.0.0.1:0", "--serve", "--workers", "2", *flags]
        with listening([*map(str, cmd), *map(str, grants)], app.folder) as (_, address):
            def join(name):
                reply = send(address, b"POST /join/" + name + b" HTTP/1.1\r\n" + HOST + b"Content-Length: 0\r\n\r\n")
                assert reply.startswith(b"HTTP/1.1 200 "), reply
                return reply.split(b"\r\n\r\n")[1]

            assert join(b"Ann") == b"log"
            app.start(fake)
            assert join(b"Bo") == b"fake" and join(b"Cy") == b"fake"
            assert json.loads(app.start(look)) == ["Welcome, Bo", "Welcome, Cy"]
            app.start(fake)
            assert json.loads(app.start(look)) == []
        app.forget()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    cli, provider = args.kscript.resolve(strict=True), args.provider.resolve(strict=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        modes(Application(cli, provider, root / "modes"))
        shared(Application(cli, provider, root / "shared", WEB))
    print("One program showed, caught and sent its mail, and a test saw the mail of a site")
