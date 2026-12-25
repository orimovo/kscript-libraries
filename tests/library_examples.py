"""Every test file inside a package, and every example in the documentation of its functions.

`kscript test libraries` leaves out each package that libraries/kscript.json
names, as it does for the dependencies of any project. So each package is named
here, and a test file that did not run is an error. So is a package that no
next release of KScript would take, because the catalogue would leave it out
for ever.

Run with python3 -B tests/library_examples.py /path/to/kscript.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from local_packages import LIBRARIES, ROOT, drop_range

sys.path.insert(0, str(ROOT / "tools"))
from compiler_range import next_satisfies, satisfies  # noqa: E402


def check_ranges(version):
    """Names each package that waits, and refuses one that waits for no release to come."""
    for path in sorted(LIBRARIES.glob("kscript-*/kscript.json")):
        spec = json.loads(path.read_text(encoding="utf-8"))
        if "kscript" in spec and not satisfies(version, spec["kscript"]):
            print(f"{spec['name']} waits for kscript {spec['kscript']}, not in a catalogue for {version}")
            assert next_satisfies(version, spec["kscript"]), spec["name"]


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    context = json.loads(subprocess.check_output([kscript, "context", "--json"]))
    check_ranges(context["result"]["version"])
    total = 0
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp).resolve() / "libraries"
        shutil.copytree(LIBRARIES, copy)
        for path in copy.glob("*/kscript.json"):
            drop_range(path)
        for package in sorted(path.parent for path in copy.glob("kscript-*/kscript.json")):
            files = sorted(package.glob("src/**/*.test.kscript"))
            proc = subprocess.run([kscript, "test", str(package), "--json"], cwd=copy,
                                  capture_output=True, encoding="utf-8", timeout=120)
            document = json.loads(proc.stdout)
            codes = {item["code"] for item in document.get("diagnostics", [])}
            if not files and codes == {"KS_TEST_EMPTY"}:
                continue
            assert proc.returncode == 0, (package.name, proc.stdout[-4000:], proc.stderr[-1000:])
            result = document["result"]
            ran = {Path(case["file"]).name for case in result["cases"]}
            assert result["failed"] == 0 and {path.name for path in files} <= ran, (package.name, ran)
            total += result["passed"]
            print(f"{package.name}: {result['passed']}", flush=True)
    print(f"{total} tests and examples passed")


if __name__ == "__main__":
    main()
