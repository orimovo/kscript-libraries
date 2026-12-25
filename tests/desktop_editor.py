#!/usr/bin/env python3
"""What the editor knows of a window: it offers every element and the inputs of one,
and shows the words about each. It needs a kscript with the feature lsp, and
KSCRIPT_CATALOG.

    python3 -B tests/desktop_editor.py KSCRIPT"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "libraries/kscript-desktop"
IMPORT = 'import "kscript/desktop" as ui\n'


class Editor:
    def __init__(self, kscript, folder):
        self.program = subprocess.Popen([kscript, "lsp", "--workspace", folder, "--env", "dev"], cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.count = 0

    def send(self, method, params, **more):
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, **more}).encode()
        self.program.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.program.stdin.flush()

    def ask(self, method, params):
        self.count += 1
        self.send(method, params, id=self.count)
        while True:
            size = 0
            while line := self.program.stdout.readline().strip():
                if line.lower().startswith(b"content-length:"):
                    size = int(line.split(b":")[1])
            assert size, method
            answer = json.loads(self.program.stdout.read(size))
            if answer.get("id") == self.count and "method" not in answer:
                return answer["result"]


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder).resolve()
        shutil.copytree(PACKAGE, folder / "kscript-desktop")
        (folder / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "main": "main.kscript",
            "dependencies": {"kscript/desktop": {"path": "kscript-desktop"}}}))
        file = folder / "main.kscript"
        file.write_text(IMPORT)
        subprocess.run([kscript, "lock", "main.kscript"], cwd=folder, check=True, capture_output=True, timeout=60)
        editor = Editor(kscript, folder)
        try:
            editor.ask("initialize", {"processId": None, "rootUri": folder.as_uri(), "capabilities": {}})
            editor.send("initialized", {})
            document = {"uri": file.as_uri(), "languageId": "kscript", "version": 1, "text": IMPORT}
            editor.send("textDocument/didOpen", {"textDocument": document})

            def at(method, line, words):
                """What the editor shows after `words`, when a person has written `line`."""
                document["version"] += 1
                editor.send("textDocument/didChange", {
                    "textDocument": document, "contentChanges": [{"text": IMPORT + line}]})
                return editor.ask("textDocument/" + method, {
                    "textDocument": document, "position": {"line": 1, "character": line.index(words) + len(words)}})

            def offered(line, words):
                return {item["label"].rstrip("(): ") for item in at("completion", line, words)["items"]}

            source = (PACKAGE / "src/index.kscript").read_text()
            elements = set(re.findall(r"^export fn (\w+)", source, re.M))
            assert elements and elements <= offered("ui.", "ui."), elements
            inputs = {"primary", "disabled", "variant", "tooltip", "style", "key"}
            assert inputs <= offered('ui.button("Add", fn() => 1, )', "=> 1, ")
            for name in elements:
                shown = at("hover", f"echo ui.{name}()", f"ui.{name}")["contents"]["value"]
                # The declaration, and then the words about it.
                assert name in shown and shown.partition("\n\n")[2], shown
        finally:
            editor.program.kill()
            editor.program.wait()
    print("the editor knows the windows")


if __name__ == "__main__":
    main()
