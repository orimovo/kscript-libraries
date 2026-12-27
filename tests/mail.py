"""Mails that a test catches, on the VM and standalone. No mail leaves the machine.

Run with python3 -B tests/mail.py /path/to/kscript /path/to/kscript-services.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile

from letters import JOBS, MAIL, QUEUE, Application


TESTS = Path(__file__).resolve().parent
CATCH = {"default": "fake", "from": {"email": "shop@books.test", "name": "The Shop"}, "allowFrom": ["hello@books.test"]}
CAUGHT = {"people": MAIL, "plain": MAIL, "files": MAIL, "blocks": QUEUE, "job": JOBS, "errors": QUEUE}
HEAD = '''import "kscript/mail" as mail
mail Welcome(subject: 'Hi {name}', text: 'Hi {name}') { to: email, name: string }
echo '''
# Each of these fails before the program runs.
WRONG = [
    ('mail.compose(to: "jo@books.test\\r\\nBcc: a@b.test", subject: "Hi", text: "Tea")', "KS_EMAIL"),
    ('Welcome->message(to: "nope", name: "Ann")', "KS_EMAIL"),
    ('Welcome->send(to: "ann@books.test", name: 3)', "KS_TYPE"),
    ('Welcome->send(to: "ann@books.test", name: "Ann", colour: "x")', "KS_LABEL"),
    ('Welcome->send(to: "ann@books.test")', "KS_FIELD"),
    ('Welcome->message(name: "Ann")', "KS_FIELD"),
]


def exercise(cli, provider, root):
    # Each program has an application of its own, so their waits overlap.
    def one(name, native):
        libraries = CAUGHT[name]
        app = Application(cli, provider, root / f"{name}-{native}", libraries)
        settings = dict(CATCH, **({"errors": {"to": ["ops@books.test"], "everySeconds": 3}} if name == "errors" else {}))
        app.configure({"jobs": str(app.private / "jobs.sqlite"), "mail": settings})
        source = (TESTS / f"mail-{name}.test.kscript").read_text(encoding="utf-8")
        if name == "people" and not native:
            grants(app, source)
        app.start(list(app.programs(name, source))[native])

    with ThreadPoolExecutor(2 * len(CAUGHT)) as pool:
        running = [pool.submit(one, name, native) for name in CAUGHT for native in (0, 1)]
        for each in running:
            each.result()


def grants(app, source):
    """The application gives the right, and whoever runs it gives it too."""
    del app.deps["kscript/mail"]["service"]
    app.manifest()
    (app.folder / "main.test.kscript").write_text(source, encoding="utf-8")
    app.run(app.cli, "lock", "main.test.kscript", error="KS_GRANT")
    app.deps["kscript/mail"]["service"] = True
    app.manifest()
    for expression, code in WRONG:
        (app.folder / "wrong.test.kscript").write_text(HEAD + expression + "\n", encoding="utf-8")
        app.run(app.cli, "check", "wrong.test.kscript", error=code)
    for cmd, flags in app.programs("denied", source):
        app.run(*cmd, *flags, error="KS_GRANT")
    assert not list(app.private.glob("*.sqlite*"))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        exercise(args.kscript.resolve(strict=True), args.provider.resolve(strict=True), Path(directory).resolve())
    print(f"{len(CAUGHT)} programs caught their mail on the VM and standalone, with denied grants")
