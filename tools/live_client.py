"""Write the browser client of kscript/component into the library.

`client/component.js` and `client/more.js` are the sources. `src/client.kscript`
holds the same texts under addresses that name their contents, so a browser never
runs an old one.
"""

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "libraries/kscript-component"


def small(source: str) -> str:
    """The source without its comments, blank lines and indentation."""
    lines = (line.strip() for line in source.splitlines())
    return "\n".join(line for line in lines if line and not line.startswith("//")) + "\n"


def address(name: str, text: str) -> str:
    return f"{name}.{hashlib.sha256(text.encode()).hexdigest()[:16]}.js"


def quoted(text: str) -> str:
    for find, use in (("\\", "\\\\"), ('"', '\\"'), ("{", "\\{"), ("}", "\\}"), ("\n", "\\n")):
        text = text.replace(find, use)
    return f'"{text}"'


def written() -> tuple[str, dict]:
    more = small((ROOT / "client/more.js").read_text(encoding="utf-8"))
    client = small((ROOT / "client/component.js").read_text(encoding="utf-8"))
    client = client.replace('"MORE"', f'"/_live/{address("more", more)}"')
    return (
        "// Written by tools/live_client.py from the files in client. Do not edit.\n"
        f'@internal\nexport const clientFile: string = "{address("component", client)}"\n'
        f"@internal\nexport const clientText: string = {quoted(client)}\n"
        f'@internal\nexport const moreFile: string = "{address("more", more)}"\n'
        f"@internal\nexport const moreText: string = {quoted(more)}\n"
    ), {"component.js": len(client.encode()), "more.js": len(more.encode())}


if __name__ == "__main__":
    want, sizes = written()
    target = ROOT / "src/client.kscript"
    if "--check" in sys.argv:
        sys.exit(target.read_text(encoding="utf-8") != want and "Run python3 -B tools/live_client.py")
    target.write_text(want, encoding="utf-8")
    print(sizes)
