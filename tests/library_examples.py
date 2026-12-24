"""Every example in the documentation of a library's functions.

Run with python3 -B tests/library_examples.py /path/to/kscript.
"""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from local_packages import LIBRARIES, drop_range


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp).resolve() / "libraries"
        shutil.copytree(LIBRARIES, copy)
        for path in copy.glob("*/kscript.json"):
            drop_range(path)
        raise SystemExit(subprocess.run([kscript, "test", str(copy)]).returncode)


if __name__ == "__main__":
    main()
