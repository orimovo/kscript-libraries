"""Answers that take long, long questions and long answers, and a question that a later program finishes.

Run with python3 -B tests/ai_slow.py /path/to/kscript /path/to/kscript-services.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import time

from models import SITE, application, claude, model, text
from web import HOST, listening, send


WAIT = '''import "kscript/ai" as ai
echo ai.ask("Write a story").text
'''
LONG = '''import "kscript/ai" as ai
let reply = ai.ask("\\u00fc"->repeat(200000) + "a"->repeat(300000), maxTokens: 120000)
echo [reply.text.length, reply.text->slice(0, 3), reply.text->slice(299997)]->toJson()
var turns: list<ai.Message> = []
for index in 0..1023 { turns = turns->push(index % 2 == 0 ? ai.user("a") : ai.assistant("b")) }
echo ai.ask("The last", messages: turns).text
fn code(text: string, messages: list<ai.Message>? = null): string {
    try {
        let never = ai.ask(text, messages: messages)
    } catch ai.AiError as err { return err.code }
    return ""
}
echo [code("a"->repeat(900001)), code("One more", turns->push(ai.user("a"))), code("Too long an answer")]->toJson()
'''
LATE = '''import "kscript/ai" as ai
fn failure(timeout: duration): string {
    try {
        let never = ai.ask("Hi", timeout: timeout)
    } catch ai.AiError as err { return err.code }
    return ""
}
echo [failure(999ms), failure(16m), failure(2s)]->toJson()
'''
PAGE = '''import "kscript/ai" as ai
import "kscript/routes" as routes
import "kscript/http" as http
fn ask(): string => ai.start("Write a story")
fn read(task: ai.Task): string => ai.result(task)?.text ?? "not yet"
fn stop(task: ai.Task): string {
    ai.cancel(task)
    return "stopped"
}
routes {
    post("/ask", ask)
    get("/read/:task", read)
    post("/stop/:task", stop)
}
'''
START = '''import "kscript/ai" as ai
let task = ai.start("Write a story", timeout: 5m)
for index in 0..300 { let early = ai.result(task) }
echo task
'''
READ = '''import "kscript/ai" as ai
let task: ai.Task = "TASK"
var reply = ai.result(task)
while reply == null { reply = ai.result(task) }
echo reply?.text
'''


def soon(done):
    until = time.monotonic() + 15
    while not done():
        assert time.monotonic() < until, "nothing happened"
        time.sleep(0.05)


def waits(app, server):
    app.configure(claude(server, maxTokens=128000))
    story = "x" * 300000
    for program in app.programs("wait", WAIT):
        server.answers[:] = [text("The end", wait=9)]
        began = time.monotonic()
        assert app.start(program) == "The end"
        assert time.monotonic() - began >= 9
    for program in app.programs("long", LONG):
        server.asked.clear()
        server.answers[:] = [text(story[:-3] + "end"), text("ok"), text("x" * 1100000)]
        sizes, last, codes = app.start(program).split("\n")
        assert json.loads(sizes) == [300000, "xxx", "end"] and last == "ok"
        assert json.loads(codes) == ["input", "input", "tooLarge"]
        assert len(server.asked) == 3
        assert len(server.asked[0].body["messages"][0]["content"]) == 500000
        assert len(server.asked[1].body["messages"]) == 1024
    for program in app.programs("late", LATE):
        server.dropped.clear()
        server.answers[:] = [text("never", wait=30)]
        began = time.monotonic()
        assert json.loads(app.start(program)) == ["input", "input", "timeout"]
        assert time.monotonic() - began < 15
        # The server is not left with a question that nobody waits for.
        soon(lambda: server.dropped)


def pages(app, server):
    """A request asks, and a later one of any worker reads."""
    app.configure(claude(server))
    for cmd, flags in app.programs("site", PAGE, "main.kscript"):
        grants = ["--service", app.service, "--listen", "127.0.0.1:0", "--serve", "--workers", "3", *flags]
        server.answers[:] = [text("The end", wait=6), text("never", wait=60)]
        server.dropped.clear()
        with listening([*map(str, cmd), *map(str, grants)], app.folder) as (_, address):
            def ask(method, path):
                got = send(address, f"{method} {path} HTTP/1.1\r\n".encode() + HOST + b"Content-Length: 0\r\n\r\n")
                head, body = got.split(b"\r\n\r\n", 1)
                return head.split(b" ")[1], body.decode()

            began = time.monotonic()
            status, task = ask("POST", "/ask")
            assert status == b"200" and len(task) == 64 and time.monotonic() - began < 5
            early = [ask("GET", "/read/" + task) for _ in range(6)]
            assert early == [(b"200", "not yet")] * 6
            while (reply := ask("GET", "/read/" + task)) == (b"200", "not yet"):
                time.sleep(0.2)
            # And again, by whichever worker is next.
            assert [reply] + [ask("GET", "/read/" + task) for _ in range(6)] == [(b"200", "The end")] * 7
            assert ask("GET", "/read/" + task[:-1])[0] == b"404"
            assert ask("GET", "/read/" + "0" * 64)[0] == b"500"
            server.asked.clear()
            other = ask("POST", "/ask")[1]
            soon(lambda: server.asked)
            assert ask("POST", "/stop/" + other) == (b"200", "stopped")
            soon(lambda: server.dropped)
        app.forget()


def later(app, server):
    """The program that asked is gone before the answer came. Another one asks again and reads it."""
    app.configure(claude(server))
    start = app.programs("start", START, "start.test.kscript")[0]
    server.asked.clear()
    server.answers[:] = [text("never", wait=30), text("The end")]
    task = app.start(start)
    read = app.programs("read", READ.replace("TASK", task), "read.test.kscript")[0]
    assert app.start(read) == "The end"
    assert app.start(read) == "The end"
    assert len(server.asked) == 2 and server.asked[0].body == server.asked[1].body


def check(case, app):
    # Each application gets its own loopback server and scripted answers.
    with model() as server:
        case(app, server)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    cli, provider = args.kscript.resolve(strict=True), args.provider.resolve(strict=True)
    with tempfile.TemporaryDirectory() as directory, ThreadPoolExecutor(3) as pool:
        root = Path(directory).resolve()
        checks = [
            pool.submit(check, waits, application(cli, provider, root / "waits")),
            pool.submit(check, pages, application(cli, provider, root / "pages", SITE)),
            pool.submit(check, later, application(cli, provider, root / "later")),
        ]
        for future in checks:
            future.result()
    print("Slow and long answers arrived, a page read one later, and a question outlived its program")
