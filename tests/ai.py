"""Questions to a model: declared answers, tools, the script of a test, and what each kind of server is sent.

Run with python3 -B tests/ai.py /path/to/kscript /path/to/kscript-services.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import tempfile

from models import KEY, SITE, application, block, chat, claude, ended, events, lines, model, text
from web import HOST, listening, send


TESTS = Path(__file__).parent
# What one program asks of every kind of server.
ASK = '''import "kscript/ai" as ai
type Low with [int] { min: 1, max: 5 }
ai Look(about: "Looks up one order") {
    id: int
    fn run(input: Look): string => input.id > 9 ? missing() : "order {input.id} \\u2600"
}
ai Ticket(about: "A report") { note: string?, summary: string, urgency: Low }
fn missing(): string { throw Missing "No such order" }
let reply = ai.ask("Hi \\u2600", system: "Be short", messages: [ai.user("a"), ai.assistant("b")], tools: [Look], maxTokens: 900)
echo [reply.text, reply.model, reply.requestId, reply.inputTokens, reply.outputTokens]->toJson()
let ticket = Ticket->answer("Report")
echo [ticket.summary, ticket.urgency, ticket.note]->toJson()
'''
PAGE = '''import "kscript/ai" as ai
import "kscript/routes" as routes
fn hello(name: string): string => ai.ask("Greet {name}").text
routes { get("/hello/:name", hello) }
'''
ASKED = '''import "kscript/ai" as ai
echo ai.asked()->map(fn(one) => one.messages[0].content)->toJson()
'''


def output(app, program):
    return [json.loads(line) for line in app.start(program).split("\n")]


def scripts(app):
    """Everything that needs no server, where nothing is configured and where the operator says `fake`."""
    for name in ("shape", "tools", "stop", "fake"):
        source = (TESTS / f"ai-{name}.test.kscript").read_text(encoding="utf-8")
        for program in app.programs(name, source):
            for settings in ({}, {"ai": {"default": "fake", "models": {"fast": {"adapter": "claude", "key": KEY, "model": "big", "models": ["small"]}}}}):
                app.configure(settings)
                assert app.start(program) == name
                app.forget()


def answers(app):
    """A case answers from a function, which only `kscript test` allows."""
    # Of kscript/test only what the cases call, which the compiler alone decides.
    (app.folder / "kscript-test").mkdir()
    library = {"schemaVersion": 1, "name": "kscript/test", "kind": "library", "version": "0.2.1",
               "exports": {".": "index.kscript"}, "dependencies": {}, "capabilities": []}
    (app.folder / "kscript-test/kscript.json").write_text(json.dumps(library), encoding="utf-8")
    (app.folder / "kscript-test/index.kscript").write_text(
        "export fn replace(target: function, with: function) { hostTestReplace(target, with) }\n"
        "export fn calls(target: function): list<any> => hostTestCalls(target)\n", encoding="utf-8")
    deps = dict(app.deps)
    app.deps["kscript/test"] = {"path": "kscript-test"}
    app.manifest()
    name = "ai-answers.test.kscript"
    (app.folder / name).write_text((TESTS / name).read_text(encoding="utf-8"), encoding="utf-8")
    env, app.env = app.env, dict(app.env, KSCRIPT_ENV="dev")
    app.configure({})
    app.run(app.cli, "lock", name)
    app.run(app.cli, "test", name, "--service", app.service, "--locked")
    app.env, app.deps = env, deps
    app.manifest()
    app.forget()


def examples(app):
    """`kscript test` gives the examples of a library no provider, so they run here."""
    source = (TESTS.parent / "libraries/kscript-ai/src/index.kscript").read_text(encoding="utf-8")
    bodies = re.findall(r"^@example \{\n(.*?)^\}", source, re.M | re.S)
    assert len(bodies) == source.count("@example")
    app.configure({})
    for index, body in enumerate(bodies):
        program = app.programs(f"example{index}", 'import "kscript/ai" as ai\n' + body, f"example{index}.test.kscript")[0]
        app.start(program)


def protected(app):
    """The answer is a value of the block, so no field of it is hidden or private set."""
    app.configure({})
    cases = (("", "{ key: hidden string }", "is hidden"), ("", "{ key: private set string }", "is private set"),
             ("struct Base { key: private set string }\n", "with [Base] { n: int }", "is private set"))
    for number, (before, block, why) in enumerate(cases):
        source = f'import "kscript/ai" as ai\n{before}ai Reply {block}\necho Reply.name\n'
        program = app.programs(f"protected{number}", source, f"protected{number}.test.kscript")[0]
        app.start(program, error=f"Reply, field key: a model fills this block, so no field of it {why}")


def on_a_page(app):
    """A test answers for a site, because both use one provider."""
    app.configure({})
    fake = app.programs("fake", 'import "kscript/ai" as ai\nai.fake(["Hi Ann", "Hi Bo"])\n', "fake.test.kscript")[0]
    asked = app.programs("asked", ASKED, "asked.test.kscript")[0]
    for cmd, flags in app.programs("site", PAGE, "main.kscript"):
        grants = ["--service", app.service, "--listen", "127.0.0.1:0", "--serve", "--workers", "2", *flags]
        app.start(fake)
        with listening([*map(str, cmd), *map(str, grants)], app.folder) as (_, address):
            for name, reply in ((b"Ann", b"Hi Ann"), (b"Bo", b"Hi Bo")):
                got = send(address, b"GET /hello/" + name + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                assert got.startswith(b"HTTP/1.1 200 ") and got.endswith(reply), got
        assert json.loads(app.start(asked)) == ["Greet Ann", "Greet Bo"]
        app.forget()


SUMMARY = {"summary": "Blank", "urgency": 2, "note": None}
SENT = {"type": "object", "additionalProperties": False, "required": ["note", "summary", "urgency"], "description": "A report", "properties": {
    "summary": {"type": "string"}, "urgency": {"type": "integer", "description": "At most 5. At least 1."},
    "note": {"anyOf": [{"type": "string"}, {"type": "null"}]}}}
LOOK = {"type": "object", "additionalProperties": False, "required": ["id"], "description": "Looks up one order", "properties": {"id": {"type": "integer"}}}


def of_claude(app, server, programs):
    app.configure(claude(server))
    thought = {"type": "thinking", "thinking": "hm", "signature": "s1g"}
    calls = [{"type": "tool_use", "id": f"t{id}", "name": "Look", "input": {"id": id}} for id in (3, 30)]
    first = events(
        *block(0, {"type": "thinking", "thinking": "", "signature": ""}, {"type": "thinking_delta", "thinking": "hm"}, {"type": "signature_delta", "signature": "s1g"}),
        *(one for at, call in enumerate(calls, 1) for one in block(at, {**call, "input": {}}, *({"type": "input_json_delta", "partial_json": part} for part in ('{"id"', f': {call["input"]["id"]}' + "}")))),
        *ended("tool_use"))
    for program in programs:
        server.asked.clear()
        server.answers[:] = [first, text("Sent ☀"), text(json.dumps(SUMMARY))]
        assert output(app, program) == [["Sent ☀", "test-model", "req_1", 3, 7], ["Blank", 2, None]]
        one, two, three = server.asked
        for said in server.asked:
            assert said.path == "/v1/messages" and said.headers["x-api-key"] == KEY and not said.headers["Authorization"]
            assert said.headers["anthropic-version"] and not said.headers["anthropic-beta"]
        turns = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "Hi ☀"}]
        tools = [{"name": "Look", "description": "Looks up one order", "strict": True, "input_schema": LOOK}]
        assert one.body == {"model": "test-model", "max_tokens": 900, "stream": True, "system": "Be short", "messages": turns, "tools": tools}
        # The same again with more at the end, and the blocks of the model as they came.
        assert {**two.body, "messages": two.body["messages"][:3]} == one.body
        answer, results = two.body["messages"][3:]
        assert answer == {"role": "assistant", "content": [thought, *calls]}
        assert results["role"] == "user" and [(part["tool_use_id"], part.get("is_error", False)) for part in results["content"]] == [("t3", False), ("t30", True)]
        assert results["content"][0]["content"] == "order 3 ☀" and results["content"][1]["content"].startswith("Missing")
        assert three.body["output_config"] == {"format": {"type": "json_schema", "schema": SENT}}, three.body
        assert "tools" not in three.body
    # The usual model asks for the help of another one, unless the operator does not want that.
    for more, beta in (({"model": "claude-opus-5-6"}, True), ({"model": "claude-opus-5-6", "fallbacks": False}, False), ({"model": "claude-haiku-5-5"}, False)):
        app.configure(claude(server, **more))
        server.asked.clear()
        server.answers[:] = [text("a"), text(json.dumps(SUMMARY))]
        output(app, programs[0])
        assert all((said.body.get("fallbacks") == "default") == beta == bool(said.headers["anthropic-beta"]) for said in server.asked)


def of_others(app, server, programs):
    entry = {"origin": server.origin, "model": "test-chat"}
    app.configure({"ai": {"default": "main", "models": {"main": {"adapter": "completions", "key": KEY, "path": "/api/chat/completions", **entry}}}})
    calls = [{"id": "c3", "type": "function", "function": {"name": "Look", "arguments": '{"id":3}'}}]
    for program in programs:
        server.asked.clear()
        server.answers[:] = [chat({"role": "assistant", "content": None}, {"tool_calls": [{"index": 0, "id": "c3", "function": {"name": "Look", "arguments": '{"id"'}}]},
                                  {"tool_calls": [{"index": 0, "function": {"arguments": ":3}"}}]}, {}, stop="tool_calls"),
                             chat({"content": "Se"}, {"content": "nt"}), chat({"content": json.dumps(SUMMARY)})]
        assert output(app, program) == [["Sent", "test-chat", "req_1", 4, 5], ["Blank", 2, None]]
        one, two, three = server.asked
        assert one.path == "/api/chat/completions" and one.headers["Authorization"] == "Bearer " + KEY and not one.headers["x-api-key"]
        assert one.body["messages"][0] == {"role": "system", "content": "Be short"} and one.body["max_tokens"] == 900
        assert one.body["tools"][0]["function"] == {"name": "Look", "description": "Looks up one order", "strict": True, "parameters": LOOK}
        assert two.body["messages"][:4] == one.body["messages"]
        assert two.body["messages"][4:] == [{"role": "assistant", "content": "", "tool_calls": calls}, {"role": "tool", "tool_call_id": "c3", "content": "order 3 ☀"}]
        assert three.body["response_format"] == {"type": "json_schema", "json_schema": {"name": "Ticket", "strict": True, "schema": SENT}}
    app.configure({"ai": {"default": "main", "models": {"main": {"adapter": "ollama", "context": 8192, **entry}}}})
    call = {"function": {"name": "Look", "arguments": {"id": 3}}}
    for program in programs:
        server.asked.clear()
        server.answers[:] = [lines({"content": ""}, {"content": "", "tool_calls": [call]}, {"content": ""}), lines({"content": "Se"}, {"content": "nt"}), lines({"content": json.dumps(SUMMARY)})]
        assert output(app, program) == [["Sent", "test-local", "req_1", 4, 5], ["Blank", 2, None]]
        one, two, three = server.asked
        assert one.path == "/api/chat" and one.body["options"] == {"num_predict": 900, "num_ctx": 8192} and not one.headers["Authorization"]
        assert two.body["messages"][4:] == [{"role": "assistant", "content": "", "tool_calls": [call]}, {"role": "tool", "tool_name": "Look", "content": "order 3 ☀"}]
        assert three.body["format"] == SENT and "summary" in three.body["messages"][0]["content"]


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

        def servers():
            app = application(cli, provider, root / "servers")
            programs = app.programs("ask", ASK)
            of_claude(app, server, programs)
            of_others(app, server, programs)
            assert KEY.encode() not in app.left()

        # Each has an application of its own, and only one asks the server.
        with ThreadPoolExecutor(4) as pool:
            running = [pool.submit(scripts, application(cli, provider, root / "scripts")),
                       pool.submit(examples, application(cli, provider, root / "examples")),
                       pool.submit(protected, application(cli, provider, root / "protected")),
                       pool.submit(on_a_page, application(cli, provider, root / "page", SITE)),
                       pool.submit(answers, application(cli, provider, root / "answers")),
                       pool.submit(servers)]
            for each in running:
                each.result()
    print("Declared answers, tools, stops and scripts passed, and three kinds of server got what they expect")
