"""Refresh the offline editor syntax snapshot with a trusted native CLI."""
import argparse
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parent
# Types that a later compiler brings. The grammar has them before that compiler
# is out, so its check passes with both. Take a type out once the oldest
# supported KScript has it.
LATER = {"date", "datetime", "decimal", "regex", "url"}


def generate(cli, check=False):
    def request(command):
        response = subprocess.run([cli, command, "--json"], cwd=ROOT, capture_output=True,
                                  check=True, timeout=15)
        return json.loads(response.stdout)["result"]

    def emit(name, data):
        path = ROOT / "vscode" / name
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        if check:
            if path.read_text(encoding="utf-8") != text:
                raise ValueError(f"{name} is stale. Run generate.py with the pinned KScript CLI.")
        else:
            path.write_text(text, encoding="utf-8", newline="\n")

    lines = request("syntax/generate.kscript")["output"].splitlines()
    snippets = {}
    for start in range(0, len(lines), 3):
        prefix, title, body = lines[start:start + 3]
        if title in snippets or not re.fullmatch("[a-z]+", prefix):
            raise ValueError("Invalid snippet definition")
        snippets[title] = dict(prefix=prefix, description=title,
                               body=body.replace(r"\t", "\t").split(r"\n"))
    # VS Code contributes static snippets to every KScript document.
    # Keep test declarations in the context-aware provider instead.
    tests = {k: v for k, v in snippets.items() if v["prefix"] == "test"}
    emit("snippets.json", {k: v for k, v in snippets.items() if k not in tests})
    emit("tests.json", tests)
    grammar = json.loads((ROOT / "grammar.json").read_text(encoding="utf-8"))
    names = sorted(set(request("describe")["types"]) - {"null"} | {"any"} | LATER)
    for rule in grammar["patterns"]:
        if rule.get("name") == "support.type.kscript":
            rule["match"] = r"\b(" + "|".join(map(re.escape, names)) + r")\b"
    emit("syntaxes/kscript.tmLanguage.json", grammar)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    generate(args.cli.resolve(strict=True), args.check)
