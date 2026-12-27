"""Transport exact release binaries, never cached test results or Cargo state."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile


def read(*args):
    return subprocess.check_output(args, text=True).strip()


def key(role, platform):
    # Scurry also binds the entire tracked tree (includes both workflows,
    # dependencies, build scripts and Debian image digest) and hosted image.
    inputs = [role, platform, str(Path.cwd()), read("rustc", "-vV"), read("cargo", "-Vv"),
              {k: v for k, v in os.environ.items() if k.startswith((
                  "RUSTFLAGS", "RUSTC", "CARGO_PROFILE_", "CARGO_TARGET_", "CARGO_BUILD_",
                  "CARGO_ENCODED_RUSTFLAGS", "MACOSX_DEPLOYMENT_TARGET", "SDKROOT", "CC", "CFLAGS"))}]
    if platform.startswith("macos-"):
        inputs += [read("xcodebuild", "-version"), read("xcrun", "--show-sdk-version")]
    elif platform.startswith("windows-"):
        root = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        sdk = root / "Windows Kits/10/Include"
        inputs += [read(root / "Microsoft Visual Studio/Installer/vswhere.exe", "-latest",
                        "-products", "*", "-property", "installationVersion"),
                   sorted(p.name for p in sdk.iterdir() if p.is_dir())]
    else:
        inputs.append(read("cc", "--version"))
    return "native-" + hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def files(role, platform):
    ext = ".exe" if platform.startswith("windows-") else ""
    if role == "window":
        return [f"kscript-desktop-{platform}{ext}"]
    if role not in ("all", "build", "test"):
        raise ValueError("Unknown companion task")
    names = []
    for tool in ("services", "registry"):
        if role != "test":
            names.append(f"kscript-{tool}-{platform}{ext}")
        if role != "build":
            names.append(f"test-{tool}{ext}")
    return names


def test_binary(tool, messages):
    # Direct execution is only equivalent for these single-bin crates.
    # A new target (including library doctests) requires the Cargo path.
    manifest = f"{tool}/Cargo.toml"
    metadata = json.loads(read("cargo", "metadata", "--locked", "--no-deps", "--format-version", "1",
                               "--manifest-path", manifest))
    package, = metadata["packages"]
    target, = package["targets"]
    if target["kind"] != ["bin"] or target["name"] != f"kscript-{tool}":
        raise ValueError("Unexpected test target")
    executable, = (msg["executable"] for msg in messages if msg["reason"] == "compiler-artifact"
                   and msg["profile"]["test"] and msg["executable"] and msg["package_id"] == package["id"])
    return Path(executable)


def compile_tests(tool, ext):
    messages = read("cargo", "test", "--locked", "--release", "--manifest-path", f"{tool}/Cargo.toml",
                    "--target-dir", f"target/{tool}", "--no-run", "--message-format=json-render-diagnostics")
    path = test_binary(tool, map(json.loads, messages.splitlines()))
    Path("target-artifacts").mkdir(exist_ok=True)
    shutil.copyfile(path, f"target-artifacts/test-{tool}{ext}")


def pack(archive, names):
    with tarfile.open(archive, "w") as tar:
        for name in names:
            path = Path("target-artifacts") / name
            if not path.is_file() or path.is_symlink() or not path.stat().st_size:
                raise ValueError("Missing native binary")
            tar.add(path, arcname=name)


def install(archive, names, destination=Path("prebuilt-native")):
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp, tarfile.open(archive, "r:") as tar:
        staged = Path(tmp) / "bin"
        staged.mkdir()
        remaining = set(names)
        for member in tar:
            if (member.name not in remaining or member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE)
                    or member.sparse is not None or not 0 < member.size <= 128 * 1024 * 1024):
                raise ValueError("Unexpected native artifact member")
            remaining.remove(member.name)
            output = staged / member.name
            with tar.extractfile(member) as source, output.open("xb") as out:
                shutil.copyfileobj(source, out)
            output.chmod(0o755)
        if remaining:
            raise ValueError("Incomplete native build")
        staged.rename(destination)


if __name__ == "__main__":
    command = sys.argv[1]
    role, platform = os.environ["NATIVE_ROLE"], os.environ["PLATFORM"]
    if command == "key":
        print("key=" + key(role, platform))
    elif command == "compile-tests":
        compile_tests(sys.argv[2], ".exe" if platform.startswith("windows-") else "")
    elif command == "pack":
        pack("native.tar", files(role, platform))
    elif command == "install":
        install("native.tar", files(role, platform))
    else:
        raise SystemExit("Expected key, compile-tests, pack or install")
