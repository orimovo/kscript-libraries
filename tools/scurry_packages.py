"""Run the same package script with one macOS host build and exact test assignments."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tarfile

from scurry_services import execute, inventory


RELEASE = Path("toolchain/target/release")
PACKAGES = ["bash", "tools/test_packages.sh", str(RELEASE / "kscript")]
BINARY = re.compile(r"kscript(?:-[a-zA-Z0-9_-]+)?")


def bundle(archive, directory=RELEASE):
    with tarfile.open(archive, "w") as output:
        for path in sorted(directory.glob("kscript*")):
            if (BINARY.fullmatch(path.name) and not path.is_symlink()
                    and path.is_file() and os.access(path, os.X_OK)):
                output.add(path, arcname=path.name)
        if "kscript" not in output.getnames():
            raise ValueError("Missing executable host")


def install(archive, directory=RELEASE):
    directory.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:") as source:
        size = 0
        for entry in source:
            size += entry.size
            if (entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or entry.sparse is not None
                    or not BINARY.fullmatch(entry.name) or not 0 < entry.size or size > 512 * 1024 * 1024):
                raise ValueError("Unexpected host archive entry")
            path = directory / entry.name
            with source.extractfile(entry) as binary, path.open("xb") as output:
                shutil.copyfileobj(binary, output)
            path.chmod(0o755)
        if "kscript" not in source.getnames():
            raise ValueError("Missing host")


if __name__ == "__main__":
    archive = Path(os.environ["SCURRY_ARCHIVE"])
    if sys.argv[1] == "bundle":
        bundle(archive)
    elif sys.argv[1] == "list":
        Path(os.environ["SCURRY_INVENTORY"]).write_text(json.dumps(inventory(PACKAGES)))
    elif sys.argv[1] == "run":
        install(archive)
        plan = json.loads(Path(os.environ["SCURRY_PLAN"]).read_text())
        observed = execute(plan[int(os.environ["SCURRY_INDEX"])], PACKAGES)
        Path(os.environ["SCURRY_RESULT"]).write_text(json.dumps(observed))
    else:
        raise SystemExit("Expected bundle, list or run")
