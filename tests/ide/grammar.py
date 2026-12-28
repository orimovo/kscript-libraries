"""Every word the compiler's editor service colours as a keyword must be
coloured by the generated TextMate grammar, and the committed grammar must
match its generator.

  python3 -B tests/ide/grammar.py /path/to/kscript
"""
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
IDE = ROOT / "libraries/kscript-ide"
sys.path.insert(0, str(IDE))
from generate import LATER

# Contextual words are block heads, not lexer keywords. The grammar colours them
# at the start of a line before a block.
BLOCK_HEADS = ["model", "routes", "app", "policy", "component", "on"]
# Words that are keywords only where a declaration puts them, each with such a
# place. `set` and `json` stay ordinary words anywhere else.
DECLARATION_WORDS = {
    "struct": "struct User {",
    "error": "export error Gone { id: int }",
    "json": "json Api for User strict {",
    "for": "json Api for User {",
    "strict": "json Api for lib.User strict {",
    "private": "    secret?: private string",
    "set": "    hits: private set int = 0",
    "can": "fn show(id: int): int->can(owner) => id",
}
ORDINARY = {"set": "names->set(1)", "json": "let json = 1", "error": "echo error", "can": "echo can(1)"}
# One line per construct so every lexer keyword appears in a keyword position.
PROBE = """import "kscript/x" as x with y
let a = 1
var b = 2
const c = 3
export fn f(): int => 1
type T = int
enum E { A }
interface I { }
if true { echo 1 } else { echo 2 }
while false { break }
for i in [1] { continue }
fn g(): int {
    try { throw 1 } catch (e) { return 2 } finally { }
}
let r = match a { 1 => 2, _ => 3 }
let s = a is int and not b or null
let w = when a { 1 => 2 }
"""


def frame(message):
    body = json.dumps(message).encode()
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def read(stream):
    length = 0
    while (line := stream.readline()) not in (b"\r\n", b""):
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
    return json.loads(stream.read(length))


def keywords(kscript):
    proc = subprocess.Popen([kscript, "lsp", "--env", "dev"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    try:
        uri = "file:///probe.kscript"
        proc.stdin.write(frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"capabilities": {}}}))
        proc.stdin.flush()
        legend = read(proc.stdout)["result"]["capabilities"]["semanticTokensProvider"]["legend"]["tokenTypes"]
        proc.stdin.write(frame({"jsonrpc": "2.0", "method": "initialized", "params": {}}))
        proc.stdin.write(frame({"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
            "textDocument": {"uri": uri, "languageId": "kscript", "version": 1, "text": PROBE}}}))
        proc.stdin.write(frame({"jsonrpc": "2.0", "id": 2, "method": "textDocument/semanticTokens/full",
                                "params": {"textDocument": {"uri": uri}}}))
        proc.stdin.flush()
        while (reply := read(proc.stdout)).get("id") != 2:
            pass
        data = reply["result"]["data"]
    finally:
        proc.kill()
    lines = PROBE.split("\n")
    found, row, col = set(), 0, 0
    for i in range(0, len(data), 5):
        dl, dc, length, kind, _ = data[i:i + 5]
        row += dl
        col = dc if dl else col + dc
        if legend[kind] == "keyword":
            found.add(lines[row][col:col + length])
    return found


def covered(grammar, word, line):
    """Whether some rule of the grammar matches `word` in `line`."""
    for rule in grammar["patterns"]:
        pattern = rule.get("match")
        if not pattern or "storage" not in rule.get("name", "") and "keyword" not in rule.get("name", "") \
                and "captures" not in rule:
            continue
        python = pattern.replace("[[:alpha:]_]", "[A-Za-z_]")
        for hit in re.finditer(python, line, re.M):
            groups = [g for g in hit.groups() if g] or [hit.group(0)]
            if word in groups:
                return True
    return False


def main():
    kscript = Path(sys.argv[1]).resolve()
    subprocess.run([sys.executable, "-B", IDE / "generate.py", kscript, "--check"], check=True)
    grammar = json.loads((IDE / "vscode/syntaxes/kscript.tmLanguage.json").read_text(encoding="utf-8"))
    # Every type of this compiler, and those that a later one brings.
    described = subprocess.run([kscript, "describe", "--json"], check=True, capture_output=True, timeout=15)
    types = set(json.loads(described.stdout)["result"]["types"]) - {"null"} | LATER
    rule = next(r["match"] for r in grammar["patterns"] if r.get("name") == "support.type.kscript")
    missing = sorted(t for t in types if not re.search(rule, f"let x: {t} = y"))
    assert not missing, f"the grammar does not colour types: {missing}"
    found = keywords(kscript) - {"true", "false", "null"}
    assert len(found) > 20, found
    lines = PROBE.split("\n")
    missing = sorted(w for w in found
                     if not any(covered(grammar, w, line) for line in lines if re.search(rf"\b{w}\b", line)))
    assert not missing, f"the grammar does not colour: {missing}"
    heads = {w: f"{w} {{ }}" for w in BLOCK_HEADS}
    missing = [w for w, line in heads.items() if not covered(grammar, w, line)]
    assert not missing, f"the grammar does not colour block heads: {missing}"
    missing = [w for w, line in DECLARATION_WORDS.items() if not covered(grammar, w, line)]
    assert not missing, f"the grammar does not colour declaration words: {missing}"
    coloured = [w for w, line in ORDINARY.items() if covered(grammar, w, line)]
    assert not coloured, f"the grammar colours ordinary words as keywords: {coloured}"
    # A view's tag header ends at `>` or `/>`, never at `>=`.
    end = re.compile(grammar["repository"]["k-tag"]["end"])
    assert end.search("x>") and end.search("x />") and not end.search("x >= 1"), end.pattern
    assert {"include": "#html-fence"} in grammar["patterns"]
    # Each tagged block uses the editor's own grammar, before the plain string.
    plain = next(i for i, r in enumerate(grammar["patterns"]) if r.get("name") == "string.quoted.triple.kscript")
    for tag, scope in [("sql", "source.sql"), ("json", "source.json"), ("yml", "source.yaml"),
                       ("md", "text.html.markdown"), ("css", "source.css"), ("ts", "source.ts")]:
        at, rule = next((i, grammar["repository"][r["include"][1:]]) for i, r in enumerate(grammar["patterns"])
                        if r.get("include", "").endswith("-fence")
                        and re.search(grammar["repository"][r["include"][1:]]["begin"], "```" + tag))
        assert at < plain and {"include": scope} in rule["patterns"][0]["patterns"], tag
    print("ide grammar: ok", len(found))


if __name__ == "__main__":
    main()
