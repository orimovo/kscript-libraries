"""Key release targets for Intel jobs. Never reuse a checkout's test results."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


CRATES = {"test": ["services", "registry"], "window": ["desktop"]}


def read(*args):
    return subprocess.check_output(args, text=True).strip()


def identity(role):
    # Include all tracked crate files, including locks, assets and build scripts.
    paths = [*CRATES[role], ".cargo", "tools/companions.sh", "tools/window_program.sh",
             "tools/intel_cache.py", ".github/workflows/libraries.yml"]
    if role == "test":
        paths.append(".github/workflows/ci-companions.yml")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", *paths], check=True)
    inputs = [role, str(Path.cwd()), read("git", "ls-tree", "HEAD", "--", *paths),
              read("rustc", "-vV"), read("cargo", "-V"), read("xcodebuild", "-version"),
              read("xcrun", "--show-sdk-version"), read("sw_vers", "-buildVersion"),
              os.environ["RUNNER_ARCH"], os.environ.get("ImageVersion"),
              {k: v for k, v in os.environ.items() if k.startswith(("CARGO_PROFILE_", "CARGO_BUILD_", "RUSTFLAGS", "MACOSX_DEPLOYMENT_TARGET"))}]
    return "intel-v1-" + role + "-" + hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def prepare(role, exact):
    if identity(role) != exact:
        raise ValueError("Intel cache inputs changed")
    # A fresh checkout is newer than Cargo's dep-info. Only backdate tracked
    # sources whose complete git trees matched the exact cache entry. Cargo
    # still checks fingerprints and rebuilds missing or stale products.
    files = subprocess.check_output(["git", "ls-files", "-z", "--", *CRATES[role]])
    for name in files.split(b"\0"):
        if name:
            os.utime(name, (946684800, 946684800), follow_symlinks=False)


if __name__ == "__main__":
    role = os.environ["INTEL_ROLE"]
    if sys.argv[1] == "key":
        print("key=" + identity(role))
    elif sys.argv[1] == "prepare":
        prepare(role, os.environ["EXACT_KEY"])
    else:
        raise SystemExit("Expected key or prepare")
