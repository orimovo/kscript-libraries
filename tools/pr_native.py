"""Transport exact release binaries, never cached test results or Cargo state."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile


def read(*args):
    return subprocess.check_output(args, text=True).strip()


def key(role, platform, *, target=None):
    # Scurry also binds the entire tracked tree (includes both workflows,
    # dependencies, build scripts and Debian image digest) and hosted image.
    flags = {k: v for k, v in os.environ.items() if k.startswith((
        "RUSTFLAGS", "RUSTC", "CARGO_PROFILE_", "CARGO_TARGET_", "CARGO_BUILD_",
        "CARGO_ENCODED_RUSTFLAGS", "MACOSX_DEPLOYMENT_TARGET", "SDKROOT", "CC", "CFLAGS"))}
    if target is not None:
        flags["CARGO_BUILD_TARGET"] = target
    inputs = [role, platform, str(Path.cwd()), read("rustc", "-vV"), read("cargo", "-Vv"), flags]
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


# Branch builds can look up both Preflight keys on a single Apple Silicon
# runner. On main, only test workers and the Intel test host relay harnesses.
TEST_ROLES = {"build": "test", "window": "window-tests"}


def ci_keys(role, platform, *, merged=False):
    if platform == "macos-x64" and role in TEST_ROLES.values():
        # The native Intel test runner can only receive its own test set.
        return {"receive": "true"}
    if merged and role != "test":
        raise ValueError("Only companion tests can look up merged native bundles here")
    result = {"key": key(role, platform)}
    if merged and platform == "macos-arm64":
        # Recreate the same target fingerprint as intel_target.sh without
        # retargeting this worker or installing the cross toolchain.
        result["test-role"] = "test"
        result["harness"] = key("test", "macos-x64", target="x86_64-apple-darwin")
    if (platform == "macos-x64" and role in TEST_ROLES
            and os.environ.get("CARGO_BUILD_TARGET") == "x86_64-apple-darwin"):
        result["test-role"] = TEST_ROLES[role]
        result["harness"] = key(TEST_ROLES[role], platform)
    return result


def receive(role, platform):
    if platform != "macos-x64" or role not in TEST_ROLES.values() or os.environ["RUNNER_ARCH"] != "X64":
        raise ValueError("Expected an Intel test worker")
    token = os.environ.pop("GH_TOKEN")
    run = int(os.environ["GITHUB_RUN_ID"])
    name = f"intel-{role}-{int(os.environ['GITHUB_RUN_ATTEMPT'])}"
    base = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions"
    gh = ["gh", "api", "--hostname", "github.com", "--allow-escape-sequences"]
    api_env = dict(os.environ, GH_TOKEN=token)
    # A queued Apple Silicon relay can start after its Intel worker. Extend
    # the wait once on main only if the first attempt still has a producer.
    start = time.monotonic()
    extended = False
    while (elapsed := time.monotonic() - start) < 90:
        if elapsed >= 45 and not extended:
            if (role != "test" or os.environ["GITHUB_RUN_ATTEMPT"] != "1"
                    or os.environ.get("GITHUB_REF") != "refs/heads/main"):
                return False
        page = json.loads(subprocess.check_output(
            gh + [f"{base}/runs/{run}/artifacts?name={name}"], timeout=10, env=api_env))
        if page["total_count"]:
            break
        if elapsed >= 45 and not extended:
            jobs = json.loads(subprocess.check_output(
                gh + [f"{base}/runs/{run}/attempts/1/jobs?per_page=100"], timeout=10, env=api_env))
            relay = "companions / companions (macos-15, macos-arm64, test)"
            if not any(j["name"] == relay and j["status"] == "in_progress" for j in jobs["jobs"]):
                return False
            extended = True
        time.sleep(4)
    else:
        return False
    item, = page["artifacts"]
    origin = item["workflow_run"]
    limit = 400 * 1024 * 1024
    if (page["total_count"] != 1 or item["name"] != name or item["expired"] or origin["id"] != run
            or origin["head_sha"] != os.environ["GITHUB_SHA"]
            or origin["repository_id"] != origin["head_repository_id"]
            or origin["repository_id"] != int(os.environ["GITHUB_REPOSITORY_ID"])
            or not 0 < item["size_in_bytes"] <= limit):
        return False
    with tempfile.TemporaryDirectory(dir=".") as tmp:
        root = Path(tmp)
        path = root / "download.zip"
        with path.open("xb") as output:
            subprocess.run(gh + [f"{base}/artifacts/{int(item['id'])}/zip"], env=api_env,
                           stdout=output, timeout=30, check=True)
        with path.open("rb") as source:
            if (path.stat().st_size != item["size_in_bytes"]
                    or item["digest"] != "sha256:" + hashlib.file_digest(source, "sha256").hexdigest()):
                return False
        archive = root / "intel-harness.tar"
        with zipfile.ZipFile(path) as bundle:
            entry, = bundle.infolist()
            if (entry.orig_filename != archive.name or not 0 < entry.file_size <= limit
                    or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)):
                return False
            with bundle.open(entry) as source, archive.open("xb") as output:
                shutil.copyfileobj(source, output)
        tests = files(role, platform)
        staged = root / "tests"
        install(archive, tests, staged)
        if any(read("lipo", "-archs", str(staged / test)) != "x86_64" for test in tests):
            return False
        staged.rename("prebuilt-native")
        print(f"Installed {name} from this workflow attempt.")
        return True


# Cargo runs doctests separately. Only the three libtest harnesses transfer.
DESKTOP_TESTS = {("lib", "kscript_desktop"): "test-desktop-lib",
                 ("bin", "kscript-desktop"): "test-desktop-bin",
                 ("test", "view"): "test-desktop-view"}


def desktop_binaries(messages):
    metadata = json.loads(read("cargo", "metadata", "--locked", "--no-deps", "--format-version", "1",
                               "--manifest-path", "desktop/Cargo.toml"))
    package, = metadata["packages"]
    def target(item):
        kind, = item["kind"]
        return kind, item["name"]
    expected = [target(item) for item in package["targets"] if item["test"]]
    if sorted(expected) != sorted(DESKTOP_TESTS):
        raise ValueError("Unexpected desktop test target")
    paths = {}
    for msg in messages:
        if (msg["reason"] == "compiler-artifact" and msg["package_id"] == package["id"]
                and msg["profile"]["test"] and msg["executable"]):
            name = DESKTOP_TESTS[target(msg["target"])]
            if name in paths:
                raise ValueError("Duplicate test executable")
            paths[name] = Path(msg["executable"])
    if paths.keys() != set(DESKTOP_TESTS.values()):
        raise ValueError("Missing test executable")
    return paths


def compile_desktop():
    messages = read("cargo", "test", "--locked", "--manifest-path", "desktop/Cargo.toml",
                    "--no-run", "--message-format=json-render-diagnostics")
    Path("target-artifacts").mkdir(exist_ok=True)
    for name, path in desktop_binaries(map(json.loads, messages.splitlines())).items():
        shutil.copyfile(path, Path("target-artifacts") / name)


def files(role, platform):
    if role == "window-tests" and platform == "macos-x64":
        return list(DESKTOP_TESTS.values())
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
    elif command == "ci-key":
        merged = os.environ.get("GITHUB_REF") == "refs/heads/main"
        for name, value in ci_keys(role, platform, merged=merged).items():
            print(f"{name}={value}")
    elif command == "receive":
        if not receive(role, platform):
            raise SystemExit("No compatible Intel harness from this attempt")
    elif command == "compile-desktop":
        compile_desktop()
    elif command == "check-desktop":
        manifest = ["--manifest-path", "desktop/Cargo.toml"]
        lint = ["cargo", "clippy", "--locked", "--all-targets", *manifest, "--", "-D", "warnings"]
        tests = ["cargo", "test", "--locked", "--no-fail-fast", *manifest]
        if os.environ.get("NATIVE_MODE") == "restored":
            # The prebuilt harnesses never touch Cargo's target directory.
            # Keep them sequential for window focus while Cargo checks the source.
            from concurrent.futures import ThreadPoolExecutor

            def check_source():
                return [subprocess.run(command).returncode for command in (lint, tests + ["--doc"])]

            with ThreadPoolExecutor(max_workers=1) as pool:
                checked = pool.submit(check_source)
                results = [subprocess.run([str(Path("prebuilt-native", name).resolve())], cwd="desktop").returncode
                           for name in DESKTOP_TESTS.values()]
                results.extend(checked.result())
            if any(results):
                raise SystemExit("Intel desktop tests failed")
        else:
            subprocess.run(lint, check=True)
            subprocess.run(tests, check=True)
    elif command == "compile-tests":
        compile_tests(sys.argv[2], ".exe" if platform.startswith("windows-") else "")
    elif command == "pack":
        pack("native.tar", files(role, platform))
    elif command == "install":
        install("native.tar", files(role, platform))
    else:
        raise SystemExit("Expected key, compile-tests, pack or install")
