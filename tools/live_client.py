"""Write the browser client of kscript/component into the library.

`client/component.js` is the source. `src/client.kscript` holds the same text
under an address that names its contents, so a browser never runs an old one.
"""

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "libraries/kscript-component"


def small(source: str) -> str:
    """The source without its comments, blank lines and indentation."""
    lines = (line.strip() for line in source.splitlines())
    return "\n".join(line for line in lines if line and not line.startswith("//")) + "\n"


def written(source: str) -> str:
    text = small(source)
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    for find, use in (("\\", "\\\\"), ('"', '\\"'), ("{", "\\{"), ("}", "\\}"), ("\n", "\\n")):
        text = text.replace(find, use)
    return (
        "// Written by tools/live_client.py from client/component.js. Do not edit.\n"
        f'@internal\nexport const clientFile: string = "component.{digest}.js"\n'
        f'@internal\nexport const clientText: string = "{text}"\n'
    )


if __name__ == "__main__":
    want = written((ROOT / "client/component.js").read_text())
    target = ROOT / "src/client.kscript"
    if "--check" in sys.argv:
        sys.exit(target.read_text() != want and "Run python3 -B tools/live_client.py")
    target.write_text(want)
    print(len(small((ROOT / "client/component.js").read_text()).encode()), "bytes sent")
