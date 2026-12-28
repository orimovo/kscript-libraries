"""Identify the compiler checkout and install a complete Preflight host or nothing."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from scurry_packages import RELEASE, bundle, install

HOSTS = {"packages": RELEASE, "cost": RELEASE, "desktop": RELEASE.with_name("debug")}


def executables(profile, windows=os.name == "nt"):
    # The pinned compiler's ide feature enables the fmt and css binary targets.
    names = {"kscript"} if profile == "desktop" else {"kscript", "kscript-fmt", "kscript-css"}
    return {name + (".exe" if windows else "") for name in names}


def compiler_key(profile="packages"):
    # The two workflow files are part of the tree. Include the effective
    # overrides even when they apply only to the Cargo step in one workflow.
    env = {k: v for k, v in os.environ.items() if k.startswith((
        "RUSTFLAGS", "RUSTC", "CARGO_PROFILE_", "CARGO_TARGET_", "CARGO_BUILD_", "CARGO_ENCODED_RUSTFLAGS",
        "MACOSX_DEPLOYMENT_TARGET", "SDKROOT", "CC", "CXX", "CFLAGS", "LDFLAGS", "KSCRIPT_FAST_TARGET"))}
    if profile == "desktop":
        env.setdefault("CARGO_PROFILE_DEV_DEBUG", "0")
    elif profile == "cost":
        env.setdefault("KSCRIPT_FAST_TARGET", "x86_64-unknown-linux-musl")
    elif profile == "packages":
        env.setdefault("CARGO_PROFILE_RELEASE_LTO", "off")
        env.setdefault("CARGO_PROFILE_RELEASE_CODEGEN_UNITS", "16")
    key = hashlib.sha256(json.dumps(env, sort_keys=True).encode())
    commands = [["git", "rev-parse", "HEAD"], ["rustc", "-vV"], ["cargo", "-Vv"]]
    if env.get("CARGO_BUILD_TARGET") == "x86_64-apple-darwin":
        commands.extend([["xcodebuild", "-version"], ["xcrun", "--show-sdk-version"]])
    for command in commands:
        key.update(subprocess.check_output(command, cwd="toolchain"))
    return f"libraries-host-{profile}-" + key.hexdigest()


def stage(archive, destination, profile):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        staged = Path(folder) / "release"
        install(archive, staged, expected=executables(profile))
        staged.rename(destination)


if __name__ == "__main__":
    profile = os.environ.get("SCURRY_HOST_PROFILE", "packages")
    target = HOSTS[profile]
    archive = Path("test-host.tar")
    if sys.argv[1:] == ["key"]:
        print("key=" + compiler_key(profile))
    elif sys.argv[1:] == ["bundle"]:
        bundle(archive, target, expected=executables(profile))
    elif sys.argv[1:] == ["install"]:
        stage(archive, target, profile)
    else:
        raise SystemExit("Expected key, bundle or install")
