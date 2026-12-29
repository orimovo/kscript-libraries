"""Gate the Apple Silicon build on Intel ABI and both companions on native startup."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

COMPANIONS = ("services", "registry")


def read(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def verify(tool):
    path = Path("target-artifacts") / f"kscript-{tool}-macos-x64"
    if read("lipo", "-archs", path) != "x86_64":
        raise ValueError(f"Expected one x86_64 slice in {path}")
    # Preserve the minimum macOS version of the native Intel release.
    info = read("xcrun", "vtool", "-show-build", path)
    if "cmd LC_VERSION_MIN_MACOSX" in info:
        key = "version"
    elif "cmd LC_BUILD_VERSION" in info and re.search(r"(?m)^\s*platform MACOS$", info):
        key = "minos"
    else:
        raise ValueError(f"Missing macOS deployment target in {path}")
    if re.findall(rf"(?m)^\s*{key} (\S+)$", info) != ["10.12"]:
        raise ValueError(f"Unexpected deployment target in {path}")
    print(info)


def start(root):
    if os.environ["RUNNER_OS"] != "macOS" or os.environ["RUNNER_ARCH"] != "X64":
        raise ValueError("Intel macOS required")
    with tempfile.TemporaryDirectory() as tmp:
        # The service rejects a configuration readable by group or others.
        config = Path(tmp, "kscript-services.json")
        config.touch(mode=0o600, exist_ok=False)
        config.write_text("{}", encoding="utf-8")
        for tool, command in zip(COMPANIONS, ("check", "--help"), strict=True):
            # The service reads its configuration beside its executable.
            program = Path(tmp) / f"kscript-{tool}-macos-x64"
            shutil.copyfile(root / program.name, program)
            program.chmod(0o700)
            subprocess.run([program, command], check=True, cwd=tmp, stdin=subprocess.DEVNULL, timeout=30)


if __name__ == "__main__":
    if sys.argv[1] == "start":
        start(Path("target-artifacts"))
    else:
        for tool in {"window": ("desktop",), "companions": COMPANIONS}[sys.argv[1]]:
            verify(tool)
