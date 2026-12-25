"""Every test file inside a package, and every example in the documentation of its functions.

`kscript test libraries` leaves out each package that libraries/kscript.json
names, as it does for the dependencies of any project. So each package is named
here, and a test file that did not run is an error.

Run with python3 -B tests/library_examples.py /path/to/kscript.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from local_packages import LIBRARIES, drop_range


# A test of a package has no provider, so an example that asks one ends with
# KS_GRANT. tests/ai.py and tests/mail.py make the same calls with a provider.
ASKS_PROVIDER = {"kscript-ai", "kscript-mail"}


def main():
    kscript = str(Path(sys.argv[1]).resolve())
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
            result = document.get("result")
            assert result, (package.name, proc.stdout[-4000:], proc.stderr[-1000:])
            # The text of an address such as app@example.test is no example.
            if not files and result.get("error") == "KS_TEST_EMPTY":
                continue
            failed = [case for case in result["cases"] if not case["passed"]]
            asks = [case for case in failed if package.name in ASKS_PROVIDER and case["name"].startswith("example:")
                    and case["diagnostic"]["code"] == "KS_GRANT"]
            assert failed == asks and (proc.returncode == 0) == (not failed), (
                package.name, proc.stdout[-4000:], proc.stderr[-1000:])
            ran = {Path(case["file"]).name for case in result["cases"]}
            assert {path.name for path in files} <= ran, (package.name, ran)
            total += result["passed"]
            print(f"{package.name}: {result['passed']}", flush=True)
    print(f"{total} tests and examples passed")


if __name__ == "__main__":
    main()
