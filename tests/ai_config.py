"""What the operator decides: the key and where it is, the server, the models, and the sign-in of a developer.

Run with python3 -B tests/ai_config.py /path/to/kscript /path/to/kscript-services.
"""

import argparse
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from models import KEY, application, chat, claude, model, status, text


ASK = '''import "kscript/ai" as ai
fn tried(work: fn(): any): string {
    try {
        let reply = work()
        return "ok"
    } catch ai.AiError as err { return err.code }
}
echo [ROWS]->toJson()
'''
FAST = "loopback-key-fast-77"


def asks(*rows):
    return ASK.replace("ROWS", ", ".join(f"tried(fn() => {row})" for row in rows))


def private(app, name, words, mode=0o600):
    path = app.private / name
    path.touch(mode=0o600)
    path.write_text(words, encoding="utf-8")
    path.chmod(mode)
    return str(path)


def entries(app, server):
    """A program picks an entry by its name, and gets no more than the entry allows."""
    rows = ['ai.ask("a")', 'ai.ask("a", using: "fast")', 'ai.ask("a", using: "fast", model: "small")', 'ai.ask("a", model: "small")',
            'ai.ask("a", using: "other")', 'ai.ask("a", maxTokens: 101)', 'ai.ask("a", maxTokens: 100)', 'ai.fake(["a"])']
    entry = {"adapter": "claude", "origin": server.origin}
    settings = {"ai": {"default": "main", "models": {
        "main": {**entry, "key": KEY, "maxTokens": 100},
        "fast": {**entry, "keyFile": private(app, "fast.key", FAST + "\n"), "model": "medium", "models": ["small"]}}}}
    app.secrets.append(FAST)
    for program in app.programs("entries", asks(*rows)):
        app.configure(settings)
        server.asked.clear()
        server.answers[:] = [text("a")] * 4
        assert json.loads(app.start(program)) == ["ok", "ok", "ok", "denied", "denied", "denied", "ok", "real"]
        assert [(said.headers["x-api-key"], said.body["model"], said.body["max_tokens"]) for said in server.asked] == [
            (KEY, "claude-opus-5-6", 100), (FAST, "medium", 16000), (FAST, "small", 16000), (KEY, "claude-opus-5-6", 100)]
        # A question that got no answer counts too.
        app.configure({"ai": {**settings["ai"], "maxPerMinute": 2}})
        app.forget()
        server.answers[:] = [status(400), text("a")]
        assert json.loads(app.start(program))[:3] == ["input", "ok", "rateLimit"]
        app.forget()
    nothing = app.programs("nothing", asks('ai.ask("a")'))[0]
    for settings in ({}, {"ai": {}}, {"ai": {"models": settings["ai"]["models"]}}):
        app.configure(settings)
        assert json.loads(app.start(nothing)) == ["notConfigured"]


def refused(app, server):
    """A provider that is set up wrong does not start, and does not say what is in its configuration."""
    program = app.programs("refused", asks('ai.ask("a")'))[0]
    good = claude(server)["ai"]["models"]["main"]
    bare = {name: value for name, value in good.items() if name != "key"}
    wrong = [bare, {**good, "keyFile": "/k"}, {**bare, "keyFile": str(app.private / "none")}, {**bare, "keyEnv": "KSCRIPT_NO_SUCH_KEY"},
             {**good, "origin": "http://ai.books.test"}, {**good, "origin": server.origin + "/v1"}, {**good, "url": server.origin},
             {**bare, "ant": "ant"}, {**bare, "ant": str(app.private / "none")}]
    if os.name == "posix":
        wrong.append({**bare, "keyFile": private(app, "open.key", KEY, 0o644)})
    for entry in wrong:
        app.configure({"ai": {"default": "main", "models": {"main": entry}}})
        app.start(program, error="KS_SERVICE")
    app.configure({"ai": {"default": "main", "models": {"main": good}}})
    server.answers[:] = [text("a")]
    assert json.loads(app.start(program)) == ["ok"]


def frame(*fields):
    data = b"".join(struct.pack("<I", len(field.encode())) + field.encode() for field in fields)
    return struct.pack("<I", len(data)) + data


def environment(app, server):
    """The provider itself, with the variables that a host may pass on some day."""
    entry = {"adapter": "completions", "originEnv": "AI_ORIGIN", "keyEnv": "AI_KEY", "modelEnv": "AI_MODEL"}
    app.configure({"ai": {"default": "main", "models": {"main": entry}}})
    question = json.dumps({"messages": [{"role": "user", "content": "a"}]})
    values = {"AI_ORIGIN": server.origin, "AI_KEY": KEY, "AI_MODEL": "from-outside"}
    base = {name: os.environ[name] for name in ("SystemRoot",) if name in os.environ}

    def provider(env):
        return subprocess.Popen([app.service], env={**base, **env}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def call(child, *fields):
        child.stdin.write(frame(*fields))
        child.stdin.flush()
        data = child.stdout.read(struct.unpack("<I", child.stdout.read(4))[0])
        out = []
        while data:
            size = struct.unpack("<I", data[:4])[0]
            out.append(data[4:4 + size].decode())
            data = data[4 + size:]
        return out

    for name in values:
        done = provider({other: value for other, value in values.items() if other != name}).communicate(timeout=30)
        assert not done[0] and b"configuration" in done[1] and KEY.encode() not in done[1]
    server.asked.clear()
    server.answers[:] = [chat({"content": "b"})]
    with provider(values) as child:
        ok, running, task = call(child, "ai.start", "", "20000", "0", question)
        assert (ok, running) == ("", "running")
        reply = ["", "running"]
        while reply[1] == "running":
            reply = call(child, "ai.wait", task, "4000")
        assert reply[1] == "done" and json.loads(reply[2])["text"] == "b"
        child.stdin.close()
    said, = server.asked
    assert said.body["model"] == "from-outside" and said.headers["Authorization"] == "Bearer " + KEY


def signed_in(app, server):
    """A stand-in for the `ant` command. The real one is never started."""
    count = app.private / "count"
    token = private(app, "token", "loopback-token-1")
    app.secrets += ["loopback-token-1", "loopback-token-2"]
    ant = app.private / "ant"
    ant.write_text(f"""#!/bin/sh
[ "$*" = "auth print-credentials --access-token" ] || exit 1
[ -n "$HOME" ] && [ -z "$KSCRIPT_HOME" ] || exit 1
echo x >> '{count}'
cat '{token}'
echo loopback-token-2 > '{token}'
""", encoding="utf-8")
    ant.chmod(0o700)
    app.configure({"ai": {"default": "main", "models": {"main": {"adapter": "claude", "origin": server.origin, "ant": str(ant)}}}})
    for program in app.programs("signed", asks('ai.ask("a", retries: 0)', 'ai.ask("a")', 'ai.ask("a")')):
        (app.private / "token").write_text("loopback-token-1\n", encoding="utf-8")
        count.unlink(missing_ok=True)
        server.asked.clear()
        # The first token is no longer good. A second refusal is one.
        server.answers[:] = [status(401), text("a"), text("a"), status(401), status(401)]
        assert json.loads(app.start(program)) == ["ok", "ok", "auth"]
        assert [said.headers["Authorization"][-1] for said in server.asked] == ["1", "2", "2", "2", "2"]
        assert all(not said.headers["x-api-key"] for said in server.asked)
        assert count.read_text(encoding="utf-8").count("x") == 3
        app.forget()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    cli, provider = args.kscript.resolve(strict=True), args.provider.resolve(strict=True)
    with tempfile.TemporaryDirectory() as directory, model() as server:
        root = Path(directory).resolve()
        app = application(cli, provider, root / "config")
        entries(app, server)
        refused(app, server)
        environment(app, server)
        if os.name == "posix":
            signed_in(application(cli, provider, root / "signed"), server)
        assert KEY.encode() not in app.left()
    print("Entries, keys, variables and the sign-in of a developer passed")
