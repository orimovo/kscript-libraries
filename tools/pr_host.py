"""Identify the compiler checkout and install a complete Preflight host or nothing."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib

from scurry_packages import RELEASE, bundle, install

HOSTS = {"packages": RELEASE, "cost": RELEASE, "desktop": RELEASE.with_name("debug")}


def executables(profile, windows=os.name == "nt"):
    # The pinned compiler's ide feature enables the fmt and css binary targets.
    names = {"kscript"} if profile == "desktop" else {"kscript", "kscript-fmt", "kscript-css"}
    return {name + (".exe" if windows else "") for name in names}


# Reviewed at kscript-lang 4996fac2 and with the packed copy host. Recheck
# the build scripts, manifests and Rust embeds before adding a digest.
# The root pin selects a runtime catalogue. The planning notes are not
# chapters of the embedded guide.
PLANNING_NOTES = (b"PROGRESS.md", b"SCRATCHPAD.md", b"SUGGESTIONS.md")
PIN_RECIPES = {
    "cbc9053bfba173323475bda9ab05606921786f7f6244af8d6ea193e9e0ff3b49",
    "ecd5f1d8ce66f66b2a0d95fb808e0238da4ddecc4bcc482a5c3daede72004d8b",
}


def reviewed_recipe(entries):
    names = "|".join(re.escape(path.decode("ascii")) for path in PLANNING_NOTES)
    try:
        sources = subprocess.check_output([
            "git", "grep", "-lzwE", r"include(_str|_bytes)?|catalogue\.json|" + names,
            "HEAD", "--", "*.rs", "src", "image", "meter", ":!tests/**", ":!tools/**",
        ], cwd="toolchain", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    # Match the macro name alone to catch aliases, split lines and concat!.
    reviewed = {name.removeprefix(b"HEAD:") for name in sources.split(b"\0")}
    reviewed.update((b"src/image_codec.rs", b"src/pack_codec.rs", b"src/template_delta.rs", b"src/standalone.in"))
    recipe = b"\0".join(entry for path, entry in entries.items()
                        if path in reviewed or path.startswith(b".cargo/") or
                        path.rsplit(b"/", 1)[-1] in (b"build.rs", b"Cargo.toml", b"Cargo.lock"))
    return hashlib.sha256(recipe).hexdigest() in PIN_RECIPES


def compiler_inputs():
    """Inputs to cargo build --bins / --bin kscript in the external checkout."""
    listing = subprocess.check_output(["git", "ls-tree", "-rz", "HEAD"], cwd="toolchain")
    # The workflow and host build scripts are in Libraries, outside this checkout.
    # Keep embedded guides, examples, Cargo settings and any new paths by default.
    ignored = (b".github/", b"tools/", b"tests/", b"site/", b"progress/")
    if any(entry.startswith((b"120000 ", b"160000 ")) for entry in listing.split(b"\0")):
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd="toolchain")
    entries = {entry.partition(b"\t")[2]: entry for entry in listing.split(b"\0") if entry}
    pin = b"catalogue.json"
    if entries.get(pin, b"").startswith(b"100644 blob ") and reviewed_recipe(entries):
        entries[pin] = b"100644 runtime-pin\tcatalogue.json"
        for path in PLANNING_NOTES:
            if entries.get(path, b"").startswith(b"100644 blob "):
                entries[path] = b"100644 planning-note\t" + path
    return b"\0".join(entry for path, entry in entries.items() if not path.startswith(ignored))


def compiler_key(profile="packages"):
    # The two workflow files are part of the tree. Include the effective
    # overrides even when they apply only to the Cargo step in one workflow.
    env = {k: v for k, v in os.environ.items() if k.startswith((
        "RUSTFLAGS", "RUSTC", "CARGO_PROFILE_", "CARGO_TARGET_", "CARGO_BUILD_", "CARGO_ENCODED_RUSTFLAGS",
        "MACOSX_DEPLOYMENT_TARGET", "SDKROOT", "CC", "CXX", "CFLAGS", "LDFLAGS", "KSCRIPT_FAST_TARGET",
        "KSCRIPT_CATALOGUE_PUBLIC_KEY"))}
    if profile == "desktop":
        env.setdefault("CARGO_PROFILE_DEV_DEBUG", "0")
    elif profile == "cost":
        env.setdefault("KSCRIPT_FAST_TARGET", "x86_64-unknown-linux-musl")
    elif profile == "packages":
        env.setdefault("CARGO_PROFILE_RELEASE_LTO", "off")
        env.setdefault("CARGO_PROFILE_RELEASE_CODEGEN_UNITS", "16")
    key = hashlib.sha256(json.dumps(env, sort_keys=True).encode())
    key.update(hashlib.sha256(compiler_inputs()).digest())
    commands = [["rustc", "-vV"], ["cargo", "-Vv"]]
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


# Reuse between unrelated PRs is narrower than same-tree Preflight. Only
# locally built test hosts of successful main pushes can seed this layer.
def producer(profile):
    if profile == "cost":
        return "cost"
    system, arch = os.environ["RUNNER_OS"], os.environ["RUNNER_ARCH"]
    if profile == "packages":
        return {("Linux", "X64"): "host", ("macOS", "ARM64"): "mac-package-host",
                ("Windows", "X64"): "libraries / windows-host"}[system, arch]
    if os.environ.get("CARGO_BUILD_TARGET") == "x86_64-apple-darwin":
        return "desktop-intel-host"
    platform = {
        ("Linux", "X64"): "ubuntu-24.04, linux-x64",
        ("Linux", "ARM64"): "ubuntu-24.04-arm, linux-arm64",
        ("macOS", "ARM64"): "macos-15, macos-arm64",
        ("Windows", "X64"): "windows-2022, windows-x64",
        ("Windows", "ARM64"): "windows-11-arm, windows-arm64",
    }[system, arch]
    return f"desktop / applications ({platform})"


def host_name(profile, root=Path(".")):
    inputs = [compiler_key(profile), producer(profile), os.environ["ImageVersion"],
              os.environ["RUNNER_OS"], os.environ["RUNNER_ARCH"]]
    if os.environ["RUNNER_OS"] == "macOS":
        inputs.extend([subprocess.check_output(cmd, text=True).strip() for cmd in
                       (["xcodebuild", "-version"], ["xcrun", "--show-sdk-version"])])
    if os.environ["RUNNER_OS"] == "Windows":
        root_dir = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        vs = root_dir / "Microsoft Visual Studio/Installer/vswhere.exe"
        sdk = root_dir / "Windows Kits/10/Include"
        inputs.extend([subprocess.check_output([vs, "-latest", "-products", "*", "-property",
                                                "installationVersion"], text=True).strip(),
                       sorted(p.name for p in sdk.iterdir() if p.is_dir())])
    if not all(inputs):
        raise ValueError("Missing host toolchain")
    paths = [".github/workflows/prebuild-package.yml", ".github/workflows/libraries.yml",
             "tools/package_rust.py", "tools/pr_host.py", "tools/scurry_packages.py",
             "tools/compilers.py", ".github/actions/compiler-pin/action.yml"]
    if profile != "cost":
        paths.append(".github/actions/save-test-host/action.yml")
    if profile == "desktop":
        paths.extend(["tools/test_windows.sh", "tools/intel_target.sh", ".github/workflows/ci-desktop.yml"])
    if profile == "packages" and os.environ["RUNNER_OS"] == "Windows":
        paths.append(".github/workflows/ci-windows-packages.yml")
    digest = hashlib.sha256(json.dumps(inputs).encode())
    # Cargo also reads settings from the parent Libraries checkout, even
    # when a command points explicitly at the compiler's manifest.
    digest.update(subprocess.check_output(["git", "ls-tree", "-rz", "HEAD", "--", ".cargo",
                                           "rust-toolchain.toml", "rust-toolchain"], cwd=root))
    for path in paths:
        digest.update(hashlib.sha256((root / path).read_bytes()).digest())
    return f"{profile}-host-" + digest.hexdigest()


def request(endpoint, *, stream=subprocess.PIPE):
    return subprocess.run(["gh", "api", "--hostname", "github.com", "--allow-escape-sequences",
                           f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/{endpoint}"],
                          stdout=stream, stderr=subprocess.DEVNULL, timeout=15, check=True).stdout


MAX_SIZE = 513 * 1024 * 1024  # tar headers and zip overhead over the executable bound


def host_artifact(name, repo, profile, get=request):
    page = json.loads(get(f"artifacts?name={name}&per_page=10"))
    # A failed publication or an in-progress build can hide an older good
    # artifact. Check each independently. Network failures fall back locally.
    for item in page["artifacts"][:10]:
        try:
            if (item["name"] == name and not item["expired"]
                    and item["workflow_run"]["head_branch"] == "main"):
                return verified_artifact(item, repo, profile, get)
        except (TypeError, ValueError, KeyError):
            continue
    raise ValueError("No verified host")


def verified_artifact(item, repo, profile, get):
    source = item["workflow_run"]
    run = json.loads(get(f"runs/{int(source['id'])}"))
    if not (source["repository_id"] == source["head_repository_id"] == repo
            and run["repository"]["id"] == run["head_repository"]["id"] == repo
            and run["id"] == source["id"] and run["head_sha"] == source["head_sha"]
            and run["path"] == ".github/workflows/libraries.yml" and run["event"] == "push"
            and run["head_branch"] == "main" and run["status"] == "completed"
            and run["conclusion"] == "success" and 0 < item["size_in_bytes"] <= MAX_SIZE):
        raise ValueError("Untrusted host producer")
    jobs = json.loads(get(f"runs/{run['id']}/attempts/{int(run['run_attempt'])}/jobs?per_page=100"))
    job, = [j for j in jobs["jobs"] if j["name"] == producer(profile)]
    if not (jobs["total_count"] == len(jobs["jobs"]) and job["run_id"] == run["id"]
            and job["run_attempt"] == run["run_attempt"] and job["head_sha"] == run["head_sha"]
            and job["conclusion"] == "success" and job["runner_group_id"] == 0
            and job["runner_group_name"] == "GitHub Actions"):
        raise ValueError("Unverified host job")
    completed = {s["name"] for s in job["steps"] if s["conclusion"] == "success"}
    required = ({"Build kscript as it is released", "Upload locally compiled cost host", "Record cost host receipt"}
                if profile == "cost" else {"Build the host", "Save locally compiled test host"})
    if not required <= completed:
        raise ValueError("Missing local host build")
    log = get(f"jobs/{int(job['id'])}/logs")
    name = item["name"]
    receipts = re.findall(rb"(?m)^\d{4}-\d{2}-\d{2}T[0-9:.]+Z Stored " + re.escape(name.encode())
                          + rb" artifact (\d+)\r?$", log)
    if receipts != [str(int(item["id"])).encode()]:
        raise ValueError("Missing host upload receipt")
    return item


def unpack_host(path, item, destination, profile):
    with path.open("rb") as stream:
        if (path.stat().st_size != item["size_in_bytes"]
                or "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != item["digest"]):
            raise ValueError("Host archive digest mismatch")
    with zipfile.ZipFile(path) as archive:
        entry, = archive.infolist()
        if entry.filename != f"{profile}-host.tar" or not 0 < entry.file_size <= MAX_SIZE:
            raise ValueError("Unexpected host archive member")
        with archive.open(entry) as src, path.with_suffix(".tar").open("xb") as out:
            shutil.copyfileobj(src, out)
    stage(path.with_suffix(".tar"), destination, profile)


def restore_host(destination, profile):
    try:
        item = host_artifact(host_name(profile), int(os.environ["GITHUB_REPOSITORY_ID"]), profile)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "host.zip"
            with path.open("xb") as stream:
                request(f"artifacts/{int(item['id'])}/zip", stream=stream)
            unpack_host(path, item, destination, profile)
    except (OSError, ValueError, KeyError, TypeError, StopIteration, subprocess.SubprocessError,
            EOFError, RuntimeError, zipfile.BadZipFile, zlib.error, tarfile.TarError) as error:
        print(f"{profile} host miss ({type(error).__name__}). Building locally.", file=sys.stderr)
    else:
        print("installed=true")


if __name__ == "__main__":
    profile = os.environ.get("SCURRY_HOST_PROFILE", "packages")
    target = HOSTS[profile]
    archive = Path("test-host.tar")
    if sys.argv[1:] == ["key"]:
        print("key=" + compiler_key(profile))
    elif sys.argv[1:] == ["restore-host"] or profile == "cost" and sys.argv[1:] == ["restore-cost"]:
        restore_host(target, profile)
    elif sys.argv[1:] == ["save-host"] or profile == "cost" and sys.argv[1:] == ["save-cost"]:
        bundle(Path(os.environ["RUNNER_TEMP"]) / f"{profile}-host.tar", target, expected=executables(profile))
        print("name=" + host_name(profile))
        print(f"file={profile}-host.tar")
    elif sys.argv[1:] == ["bundle"]:
        bundle(archive, target, expected=executables(profile))
    elif profile == "cost" and sys.argv[1:] == ["install-exchange"]:
        stage(Path("cost-exchange.tar"), target, profile)
    elif sys.argv[1:] == ["install"]:
        stage(archive, target, profile)
    else:
        raise SystemExit("Expected key, bundle or install")
