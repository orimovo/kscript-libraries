"""The cache keys of the programs that the service tests of a branch run.

    python3 -B tools/service_cache.py

Prints `host=KEY` and `native=KEY`. A key names everything that its program is
built from, so a restored program is never one of other sources. It fails when an
input is unknown, and the job then fails too.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
# The toolchain of kscript-services, which the action installs on a miss.
NATIVE_RUST = "1.91.1"
# Cargo reads these from the checkout of the libraries, also for the compiler.
SETTINGS = (".cargo", "rust-toolchain", "rust-toolchain.toml")
# The commands and the flags of the build are in these.
RECIPE = (".github/actions/service-binaries/action.yml", "tools/service_cache.py")
FLAGS = ("RUSTFLAGS", "RUSTC", "CARGO_PROFILE_", "CARGO_BUILD_", "CARGO_ENCODED_RUSTFLAGS",
         "CC", "CXX", "CFLAGS", "LDFLAGS", "KSCRIPT_", "CARGO_TARGET_")
# Says where something is, and changes no program. Only a job that tests sets the
# catalogue, so with it in the key a pull request would never find main's cache.
# The action sets the target folder itself, after the keys are made.
UNKEYED = {"KSCRIPT_CATALOG", "CARGO_TARGET_DIR"}


def output(root, *args):
    return subprocess.check_output(args, cwd=root, text=True)


def keys(root=ROOT, env=os.environ, run=output):
    compiler = run(root / "toolchain", "git", "rev-parse", "HEAD").strip()
    if not re.fullmatch("[0-9a-f]{40}", compiler):
        raise ValueError("Unknown compiler commit")
    services = run(root, "git", "ls-tree", "-r", "HEAD", "--", "services")
    if "\tservices/Cargo.lock\n" not in services:
        raise ValueError("No lock file of the services")
    shared = [compiler, str(root), env["ImageOS"], env["ImageVersion"], env["RUNNER_ARCH"],
              run(root, "git", "ls-tree", "-r", "HEAD", "--", *SETTINGS),
              sorted((k, v) for k, v in env.items() if k.startswith(FLAGS) and k not in UNKEYED),
              [hashlib.sha256((root / path).read_bytes()).hexdigest() for path in RECIPE]]

    def key(name, *inputs):
        digest = hashlib.sha256(json.dumps([*shared, *inputs]).encode()).hexdigest()
        return f"service-tests-{name}-{digest}"

    # The compiler's own checkout may choose its Rust, so ask inside it.
    return {"host": key("host", run(root / "toolchain", "rustc", "-vV"), run(root / "toolchain", "cargo", "-Vv")),
            "native": key("native", services, NATIVE_RUST)}


if __name__ == "__main__":
    for name, value in keys().items():
        print(f"{name}={value}")
