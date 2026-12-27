"""Identify the compiler checkout and install a complete Preflight host or nothing."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

from scurry_packages import RELEASE, install


def compiler_key():
    # Scurry already binds the runner image and repository tree, including
    # the two workflows with the locked profile, features and build commands.
    key = hashlib.sha256()
    for command in (["git", "rev-parse", "HEAD"], ["rustc", "-vV"], ["cargo", "-Vv"]):
        key.update(subprocess.check_output(command, cwd="toolchain"))
    return "libraries-host-" + key.hexdigest()


def stage(archive, destination=RELEASE):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        staged = Path(folder) / "release"
        install(archive, staged)
        staged.rename(destination)


if __name__ == "__main__":
    if sys.argv[1:] == ["key"]:
        print("key=" + compiler_key())
    elif sys.argv[1:] == ["install"]:
        stage(Path("test-host.tar"))
    else:
        raise SystemExit("Expected key or install")
