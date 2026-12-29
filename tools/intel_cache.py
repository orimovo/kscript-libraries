"""Key release targets for native jobs. Never reuse a checkout's test results."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


# The service harness also includes Rust modules from tests/ via #[path].
CRATES = {"test": ["services", "registry", "tests"], "build": ["services", "registry"], "window": ["desktop"]}


def read(*args):
    return subprocess.check_output(args, text=True).strip()


def identity(role):
    # Include all tracked crate files, including locks, assets and build scripts.
    paths = [*CRATES[role], ".cargo", ".gitattributes", "tools/companions.sh", "tools/window_program.sh",
             "tools/intel_cache.py", ".github/workflows/libraries.yml"]
    if role in ("test", "build"):
        paths.append(".github/workflows/ci-companions.yml")
    else:
        paths.extend([".github/workflows/ci-desktop.yml", "tools/pr_native.py"])
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", *paths], check=True)
    if os.environ.get("RUNNER_OS") == "Windows":
        from pr_native import key
        # Include the Visual Studio version and the installed Windows SDKs.
        sdk = key(role, os.environ["PLATFORM"])
    else:
        sdk = [read("xcodebuild", "-version"), read("xcrun", "--show-sdk-version"), read("sw_vers", "-buildVersion")]
    flags = ("CARGO_PROFILE_", "CARGO_BUILD_", "CARGO_TARGET_", "CARGO_ENCODED_RUSTFLAGS",
             "RUSTFLAGS", "RUSTC", "MACOSX_DEPLOYMENT_TARGET", "SDKROOT", "CC", "CXX", "CFLAGS", "LDFLAGS")
    inputs = [role, str(Path.cwd()), read("git", "ls-tree", "HEAD", "--", *paths),
              read("rustc", "-vV"), read("cargo", "-V"), sdk,
              os.environ["RUNNER_ARCH"], os.environ.get("ImageVersion"),
              {k: v for k, v in os.environ.items() if k.startswith(flags)}]
    return "native-target-v2-" + role + "-" + hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def prepare(role, exact):
    if identity(role) != exact:
        raise ValueError("Native cache inputs changed")
    # A fresh checkout is newer than Cargo's dep-info. Only backdate tracked
    # sources whose complete git trees matched the exact cache entry. Cargo
    # still checks fingerprints and rebuilds missing or stale products.
    files = subprocess.check_output(["git", "ls-files", "--stage", "-z", "--", *CRATES[role]])
    sources = []
    for record in files.split(b"\0"):
        if not record:
            continue
        mode, _, name = record.partition(b"\t")
        path = Path(os.fsdecode(name))
        info = path.lstat()
        if not mode.startswith((b"100644 ", b"100755 ")) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Expected regular source files")
        # Windows can have junctions even when the final file is regular.
        for part in (path, *path.parents):
            metadata = part.lstat()
            if (stat.S_ISLNK(metadata.st_mode) or
                    getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("Linked native source path")
        sources.append(path)
    for name in sources:
        if os.utime in os.supports_follow_symlinks:
            os.utime(name, (946684800, 946684800), follow_symlinks=False)
        else:
            # Windows Python before 3.13 only supports the two-argument form.
            os.utime(name, (946684800, 946684800))


if __name__ == "__main__":
    role = os.environ.get("WINDOW_ROLE") or os.environ["INTEL_ROLE"]
    if sys.argv[1] == "key":
        print("key=" + identity(role))
    elif sys.argv[1] == "prepare":
        if os.environ["MATCHED_KEY"] != os.environ["EXACT_KEY"]:
            raise ValueError("Expected an exact release target match")
        prepare(role, os.environ["EXACT_KEY"])
    else:
        raise SystemExit("Expected key or prepare")
