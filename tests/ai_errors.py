"""Why there is no answer, and when it is worth another try. A key never shows up in any of it.

Run with python3 -B tests/ai_errors.py /path/to/kscript /path/to/kscript-services.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import time

from models import KEY, application, block, chat, claude, ended, events, model, status, text


TRY = '''import "kscript/ai" as ai
fn tried(prompt: string): map {
    try {
        return ai.ask(prompt, retries: RETRIES)->toJson()->parseJson()
    } catch ai.AiError as err {
        return {code: err.code, status: err.status, requestId: err.requestId, attempts: err.attempts, partial: err.partial, message: err.message}
    }
}
echo [ROWS]->toJson()
'''
# Status and type of the server, our code, and whether it is asked again.
REFUSALS = [
    (400, "invalid_request_error", "input", False), (401, "authentication_error", "auth", False), (402, "billing_error", "billing", False),
    (403, "permission_error", "permission", False), (404, "not_found_error", "notFound", False), (413, "request_too_large", "tooLarge", False),
    (429, "rate_limit_error", "rateLimit", True), (500, "api_error", "server", True), (504, "timeout_error", "timeout", True),
    (529, "overloaded_error", "overloaded", True), (302, "", "protocol", False),
]


def tries(count, retries=2):
    return TRY.replace("RETRIES", str(retries)).replace("ROWS", ", ".join(f'tried("{at}")' for at in range(count)))


def refusals(app, server):
    app.configure(claude(server))
    said = f"No {KEY} \u001b[31m\r\n" + "long " * 200
    for program in app.programs("refusals", tries(len(REFUSALS), 0)):
        server.asked.clear()
        server.answers[:] = [status(code, said, kind, {"Location": "/never", "X-Trace": KEY}) for code, kind, *_ in REFUSALS]
        rows = json.loads(app.start(program))
        assert [(row["code"], row["status"], row["attempts"], row["requestId"]) for row in rows] == [(ours, code, 1, "req_1") for code, _, ours, _ in REFUSALS]
        assert all(0 < len(row["message"]) <= 500 and "\u001b" not in row["message"] and "\n" not in row["message"] for row in rows)
        # Nothing is asked elsewhere.
        assert len(server.asked) == len(REFUSALS) and {said.path for said in server.asked} == {"/v1/messages"}


def again(app, server):
    app.configure(claude(server))
    now = {"retry-after": "0"}
    busy, spent = status(529, "busy", "overloaded_error", now), {"error_code": "enforced_spend_limit_reached"}
    half = [{"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "Ha"}}]
    broken = {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
    table = [
        ([busy, busy, text("ok")], ("ok", 3)),
        ([busy, busy, busy], ("overloaded", 3)),
        ([status(429, "", "rate_limit_error", now), text("ok")], ("ok", 2)),
        ([status(429, "", "rate_limit_error", {"retry-after": "61"})], ("rateLimit", 1)),
        ([status(429, "", "rate_limit_error", now, spent)], ("spendLimit", 1)),
        ([status(500, "", "api_error", {"x-should-retry": "false"})], ("server", 1)),
        ([status(400, "", "", {"x-should-retry": "true", **now}), text("ok")], ("ok", 2)),
        # The connection broke in the middle, and the server failed in the middle.
        ([events(*half, *ended(), cut=True), text("ok")], ("ok", 2)),
        ([events(*half, broken), text("ok")], ("ok", 2)),
        ([events(*half, {"type": "error", "error": {"type": "invalid_request_error", "message": KEY}})], ("input", 1)),
        # A refusal is an answer.
        ([events(*ended("refusal", {"type": "refusal", "category": "bio", "explanation": None}))], ("refused", 1)),
        ([text("Half an ans", stop="max_tokens")], ("length", 1)),
        ([text("Half an ans", stop="something_new")], ("stop", 1)),
        ([chat({"content": "another protocol"})], ("protocol", 1)),
        # A server that never stops thinking, one that calls and calls, and words that are for no screen.
        ([events(*block(0, {"type": "thinking", "thinking": ""}, *[{"type": "thinking_delta", "thinking": "x" * 1000000}] * 20), *ended())], ("tooLarge", 1)),
        ([events(*(one for at in range(129) for one in block(at, {"type": "tool_use", "id": f"t{at}", "name": "Pay", "input": {}})), *ended("tool_use"))], ("protocol", 1)),
        ([events(*ended("refusal", {"type": "refusal", "category": "bio", "explanation": f"No {KEY} \u001b[31m"}))], ("refused", 1)),
        ([events({"type": "message_start", "message": {"model": KEY}}, *block(0, {"type": "text", "text": "ok"}), *ended())], ("ok", 1)),
    ]
    for program in app.programs("again", tries(len(table))):
        server.asked.clear()
        server.answers[:] = [answer for answers, _ in table for answer in answers]
        rows = json.loads(app.start(program))
        assert [(row.get("code") or row["text"], row["attempts"]) for row in rows] == [result for _, result in table], rows
        assert not server.answers
        assert "bio" in rows[10]["message"] and rows[11]["partial"] == "Half an ans"
        assert "bio" in rows[-2]["message"] and "\u001b" not in rows[-2]["message"]


def nobody(app, server):
    """No server at all, and one that says when to come back."""
    program = app.programs("nobody", tries(1, 1))[0]
    app.configure({"ai": {"default": "main", "models": {"main": {"adapter": "claude", "origin": "http://127.0.0.1:9", "key": KEY}}}})
    row, = json.loads(app.start(program))
    assert (row["code"], row["status"], row["attempts"]) == ("network", 0, 2)
    app.configure(claude(server))
    server.answers[:] = [status(503, "", "", {"retry-after": "2"}), text("ok")]
    began = time.monotonic()
    row, = json.loads(app.start(program))
    assert (row["text"], row["attempts"]) == ("ok", 2) and time.monotonic() - began >= 2
    # The operator can allow less.
    app.configure(claude(server, retries=0))
    server.answers[:] = [status(503)]
    row, = json.loads(app.start(program))
    assert (row["code"], row["attempts"]) == ("overloaded", 1)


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

        # Each has an application and a server of its own, so their waits overlap.
        def one(check):
            with model() as server:
                app = application(cli, provider, root / check.__name__)
                check(app, server)
                assert KEY.encode() not in app.left()

        with ThreadPoolExecutor(3) as pool:
            list(pool.map(one, (refusals, again, nobody)))
    print("Refusals have their names, only what can pass is tried again, and the key stayed inside")
