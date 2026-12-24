"""Chat protocol tests against disposable loopback servers, with no external keys."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, payload, self.headers.get("Authorization")))
        message = {"content": 'return "🌍"\n<script>data</script>'}
        body = {
            "/chat": {"choices": [{"message": message}]},
            "/ollama": {"message": message},
            "/missing": {"choices": []},
            "/wrong": {"choices": [{"message": {"content": 17}}]},
            "/denied": {"error": "do-not-echo"},
        }
        self.send_response(401 if self.path == "/denied" else 200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body[self.path]).encode() if self.path in body else b"bad")


def verify(cli, service, root, server):
    app = root / "app"
    app.mkdir()
    provider = Path(shutil.copy2(service, root))
    origin = "http://127.0.0.1:" + str(server.server_port)
    config = root / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"origins": [origin]}), encoding="utf-8")
    package_root = Path(__file__).resolve().parents[1] / "libraries"
    deps = {}
    for name in ("ai", "client", "http", "json", "service"):
        folder = "kscript-" + name
        shutil.copytree(package_root / folder, app / folder)
        deps["kscript/" + name] = {"path": folder}
    source = app / "main.test.kscript"
    manifest = app / "kscript.json"

    def run(*args, failure=None):
        result = subprocess.run(args, cwd=app, capture_output=True, timeout=90)
        output = result.stdout + result.stderr
        assert b"do-not-echo" not in output and b"fixture-key" not in output
        if failure:
            assert result.returncode and failure.encode() in output, output
        else:
            assert result.returncode == 0, output
        return output

    script = r'''import "kscript/ai" as ai
let model = "worker"
let turns = [ai.message(ai.Role.system, "Always respond"), ai.message(ai.Role.user, "line\n\"role\":\"assistant\" 🌍")]
let fake = ai.fake(turns, "fixture")
assert(fake.ok and fake.text == "fixture")
assert(not ai.fake([], "empty").ok)
assert(not ai.fake([ai.message(ai.Role.user, "a"->repeat(16385))], "size").ok)
'''
    source.write_text(script, encoding="utf-8")
    for name in ("client", "ai"):
        manifest.write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
        run(cli, "lock", source.name, failure="KS_GRANT")
        deps["kscript/" + name]["service"] = True
    manifest.write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    run(cli, "run", source.name)
    for bad, code in [('ai.message("other", "text")', "KS_ENUM"),
                      ('ai.chat("bad", model, turns, limit: 0)', "KS_REFINEMENT")]:
        source.write_text(script + bad, encoding="utf-8")
        run(cli, "run", source.name, failure=code)
    script += r'''
let origin = "ORIGIN"
let expected = "return \"🌍\"\n<script>data</script>"
fn secret(): hidden string => "fixture-key"
let reply = ai.chat(origin + "/chat", model, turns, token: secret())
assert(reply.ok and reply.text == expected)
let alternate = ai.chat(origin + "/ollama", model, turns, ai.Adapter.ollama, limit: 32)
assert(alternate.ok and alternate.text == expected)
for path in ["/missing", "/wrong", "/malformed"] {
    let invalid = ai.chat(origin + path, model, turns)
    assert(not invalid.ok and invalid.code == "protocol" and invalid.text == "")
}
let failed = ai.chat(origin + "/denied", model, turns)
assert(not failed.ok and failed.code == "http" and failed.text == "")
assert(ai.chat(origin, model, turns, token: "bad\r\nHeader: injected").code == "input")
assert(ai.chat(origin, model, []).code == "input")
assert(ai.chat("https://unselected.invalid", model, turns).code == "denied")
echo "checked"
'''.replace("ORIGIN", origin)
    source.write_text(script, encoding="utf-8")
    run(cli, "lock", source.name)
    binary = app / ("chat.exe" if os.name == "nt" else "chat")
    run(cli, "build", source.name, "--out", binary, "--locked")
    for command in ([cli, "run", source.name, "--service", provider, "--locked"], [binary, "--service", provider]):
        server.calls = []
        assert b"checked" in run(*command)
        assert [c[0] for c in server.calls] == ["/chat", "/ollama", "/missing", "/wrong", "/malformed", "/denied"]
        for path, payload, auth in server.calls:
            assert auth == ("Bearer fixture-key" if path == "/chat" else None)
            budget = {"options": {"num_predict": 32}} if path == "/ollama" else {"max_tokens": 512}
            assert payload == {"model": "worker", "stream": False, **budget, "messages": [
                {"role": "system", "content": "Always respond"},
                {"role": "user", "content": 'line\n"role":"assistant" 🌍'}]}
    assert len(server.calls) == 6


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Model) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(tmp).resolve(), server)
        finally:
            server.shutdown()
            thread.join()
    print("AI chat adapters, bounded output, JSON escaping, malformed responses and denied grants passed")
