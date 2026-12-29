"""Run the same package script with one macOS host build and exact test assignments."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tarfile
import tempfile

from scurry_services import execute, inventory


RELEASE = Path("toolchain/target/release")
PACKAGES = ["bash", "tools/test_packages.sh", str(RELEASE / "kscript")]
HOST = "kscript.exe" if os.name == "nt" else "kscript"


def executable(name, host):
    if host == "kscript.exe":
        return re.fullmatch(r"kscript(?:-[a-zA-Z0-9_-]+)?[.]exe", name)
    return re.fullmatch(r"kscript(?:-[a-zA-Z0-9_-]+)?", name)


def bundle(archive, directory=RELEASE, host=HOST, expected=None):
    with tarfile.open(archive, "w") as output:
        for path in sorted(directory.glob("kscript*")):
            if (executable(path.name, host) and not path.is_symlink()
                    and path.is_file() and os.access(path, os.X_OK)):
                output.add(path, arcname=path.name)
        if expected is not None and set(output.getnames()) != expected:
            raise ValueError("Unexpected host executable set")
        if host not in output.getnames():
            raise ValueError("Missing executable host")


def install(archive, directory=RELEASE, host=HOST, expected=None):
    directory.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:") as source:
        size = 0
        for entry in source:
            size += entry.size
            if expected is not None and entry.name not in expected:
                raise ValueError("Unexpected host executable")
            if (entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or entry.sparse is not None
                    or not executable(entry.name, host) or not 0 < entry.size or size > 512 * 1024 * 1024):
                raise ValueError("Unexpected host archive entry")
            path = directory / entry.name
            with source.extractfile(entry) as binary, path.open("xb") as output:
                shutil.copyfileobj(binary, output)
            path.chmod(0o755)
        if expected is not None and set(source.getnames()) != expected:
            raise ValueError("Incomplete host archive")
        if host not in source.getnames():
            raise ValueError("Missing host")


def finish_producer(temp, attempt):
    """Keep the published producer files separate from the worker's fresh download."""
    root = temp / "scurry"
    name = root / "name"
    if (root.is_symlink() or name.is_symlink()
            or name.read_text() != f"scurry-mac-packages-{attempt}"):
        raise ValueError("Unexpected macOS package producer")
    saved = temp / "mac-package-producer"
    saved.mkdir(mode=0o700)
    root.rename(saved / "scurry")


def run(archive, selected):
    # The producer's Cargo output may still be present. Always test the shared archive.
    with tempfile.TemporaryDirectory() as folder:
        install(archive, Path(folder))
        return execute(selected, [*PACKAGES[:-1], str(Path(folder) / "kscript")])


if __name__ == "__main__":
    if sys.argv[1] == "finish-producer":
        finish_producer(Path(os.environ["RUNNER_TEMP"]), os.environ["GITHUB_RUN_ATTEMPT"])
        raise SystemExit
    archive = Path(os.environ["SCURRY_ARCHIVE"])
    if sys.argv[1] == "bundle":
        bundle(archive)
    elif sys.argv[1] == "list":
        Path(os.environ["SCURRY_INVENTORY"]).write_text(json.dumps(inventory(PACKAGES)))
    elif sys.argv[1] == "run":
        plan = json.loads(Path(os.environ["SCURRY_PLAN"]).read_text())
        observed = run(archive, plan[int(os.environ["SCURRY_INDEX"])])
        Path(os.environ["SCURRY_RESULT"]).write_text(json.dumps(observed))
    else:
        raise SystemExit("Expected bundle, list, run or finish-producer")
