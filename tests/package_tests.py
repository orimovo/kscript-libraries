"""Run the test files that lie inside the packages.

`kscript test libraries` leaves out every package that libraries/kscript.json
names as a dependency, as for any project. So each package is named here, and
a test file that did not run is an error.

    python3 -B tests/package_tests.py KSCRIPT
"""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main(kscript):
    files = {path.relative_to(ROOT).as_posix() for path in ROOT.glob("libraries/kscript-*/src/**/*.test.kscript")}
    assert files
    for folder in sorted({"/".join(name.split("/")[:3]) for name in files}):
        proc = subprocess.run([kscript, "test", folder, "--env", "dev", "--json"], cwd=ROOT,
                              capture_output=True, encoding="utf-8", timeout=120)
        assert proc.returncode == 0, (folder, proc.stdout[-4000:], proc.stderr[-1000:])
        result = json.loads(proc.stdout)["result"]
        ran = {case["file"].replace("\\", "/") for case in result["cases"]}
        expected = {name for name in files if name.startswith(folder + "/")}
        assert result["failed"] == 0 and ran == expected, (folder, expected ^ ran)
        print(f"{folder}: {result['passed']} tests")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
