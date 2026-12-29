"""Whether a change touches what the service tests test.

    git diff --name-only --no-renames BASE HEAD | python3 -B tools/service_touched.py

Prints `true` or `false`. quick.yml starts the service tests of a pull request
only for `true`. The merge queue runs them for every change.
"""

import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("services/", "providers/", "examples/", "tests/")
# What builds, runs and starts those tests.
FILES = {".github/workflows/quick.yml", ".github/workflows/branch-services.yml", "tools/test_services.sh",
         "tools/test_servers.sh", "tools/test_list.sh", "tools/service_parts.kscript", "tools/service_times.txt",
         "tools/builds.py", "tools/catalog.py",
         ".github/actions/service-binaries/action.yml", "tools/service_cache.py", "tools/pull_images.py"}


def libraries(root=ROOT):
    """The folders of the packages that use the native service, and of those the service tests name."""
    records = {}
    for path in (root / "libraries").glob("*/kscript.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        records[data.get("name")] = (path.parent.name, set(data.get("dependencies", {})))
    using = {"kscript/service"}
    while more := {name for name, (_, needs) in records.items() if needs & using} - using:
        using |= more
    named = re.findall(r"\blibraries/(kscript-[\w-]+)/", (root / "tools/test_services.sh").read_text(encoding="utf-8"))
    return {records[name][0] for name in using if name in records} | set(named)


def static(root=ROOT):
    """The tests that quick.yml runs by themselves. A change to one needs no service."""
    text = (root / ".github/workflows/quick.yml").read_text(encoding="utf-8")
    return set(re.findall(r"(?m)^      - run: python3 -B (tests/\S+\.py)$", text))


def touched(changed, root=ROOT):
    ours, alone = libraries(root), static(root)
    for path in changed:
        if path in alone:
            continue
        if path in FILES or path.startswith(FOLDERS):
            return True
        parts = path.split("/")
        # A file beside the packages, such as their shared manifest, counts too.
        if parts[0] == "libraries" and (len(parts) == 2 or parts[1] in ours):
            return True
    return False


if __name__ == "__main__":
    print("true" if touched(sys.stdin.read().splitlines()) else "false")
