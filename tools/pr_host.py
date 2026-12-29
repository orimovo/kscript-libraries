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


def compiler_inputs():
    """Inputs to cargo build --bins / --bin kscript in the external checkout."""
    listing = subprocess.check_output(["git", "ls-tree", "-rz", "HEAD"], cwd="toolchain")
    # The workflow and host build scripts are in Libraries, outside this checkout.
    # Keep embedded guides, examples, Cargo settings and any new paths by default.
    ignored = (b".github/", b"tools/", b"tests/", b"site/", b"progress/")
    if any(entry.startswith((b"120000 ", b"160000 ")) for entry in listing.split(b"\0")):
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd="toolchain")
    return b"\0".join(entry for entry in listing.split(b"\0")
                       if entry and not entry.partition(b"\t")[2].startswith(ignored))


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


# Reuse between unrelated PRs is narrower than same-tree Scurry Preflight.
# Only the cost job of a successful main push, after a local release build,
# can seed this layer. The catalogue and measurements are always fresh.
def cost_name(root=Path(".")):
    inputs = [compiler_key("cost"), os.environ["ImageVersion"], os.environ["RUNNER_OS"],
              os.environ["RUNNER_ARCH"]]
    if not all(inputs):
        raise ValueError("Missing host identity")
    digest = hashlib.sha256(json.dumps(inputs).encode())
    for path in (".github/workflows/prebuild-package.yml", ".github/workflows/libraries.yml",
                 "tools/package_rust.py", "tools/pr_host.py", "tools/scurry_packages.py"):
        digest.update(hashlib.sha256((root / path).read_bytes()).digest())
    return "cost-host-" + digest.hexdigest()


def request(endpoint, *, stream=subprocess.PIPE):
    return subprocess.run(["gh", "api", "--hostname", "github.com", "--allow-escape-sequences",
                           f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/{endpoint}"],
                          stdout=stream, stderr=subprocess.DEVNULL, timeout=15, check=True).stdout


MAX_SIZE = 513 * 1024 * 1024  # tar headers and zip overhead over the executable bound


def cost_artifact(name, repo, get=request):
    page = json.loads(get(f"artifacts?name={name}&per_page=10"))
    item = next(a for a in page["artifacts"] if a["name"] == name and not a["expired"]
                and a["workflow_run"]["head_branch"] == "main")
    source = item["workflow_run"]
    run = json.loads(get(f"runs/{int(source['id'])}"))
    if not (source["repository_id"] == source["head_repository_id"] == repo
            and run["repository"]["id"] == run["head_repository"]["id"] == repo
            and run["id"] == source["id"] and run["head_sha"] == source["head_sha"]
            and run["path"] == ".github/workflows/libraries.yml" and run["event"] == "push"
            and run["head_branch"] == "main" and run["status"] == "completed"
            and run["conclusion"] == "success" and 0 < item["size_in_bytes"] <= MAX_SIZE):
        raise ValueError("Untrusted cost producer")
    jobs = json.loads(get(f"runs/{run['id']}/attempts/{int(run['run_attempt'])}/jobs?per_page=100"))
    job, = [j for j in jobs["jobs"] if j["name"] == "cost"]
    if not (jobs["total_count"] == len(jobs["jobs"]) and job["run_id"] == run["id"]
            and job["run_attempt"] == run["run_attempt"] and job["head_sha"] == run["head_sha"]
            and job["conclusion"] == "success" and job["runner_group_id"] == 0
            and job["runner_group_name"] == "GitHub Actions"):
        raise ValueError("Unverified cost job")
    completed = {s["name"] for s in job["steps"] if s["conclusion"] == "success"}
    if not {"Build kscript as it is released", "Upload locally compiled cost host",
            "Record cost host receipt"} <= completed:
        raise ValueError("Missing local cost build")
    log = get(f"jobs/{int(job['id'])}/logs")
    receipts = re.findall(rb"(?m)^\d{4}-\d{2}-\d{2}T[0-9:.]+Z Stored " + re.escape(name.encode())
                          + rb" artifact (\d+)\r?$", log)
    if receipts != [str(int(item["id"])).encode()]:
        raise ValueError("Missing cost upload receipt")
    return item


def unpack_cost(path, item, destination):
    with path.open("rb") as stream:
        if (path.stat().st_size != item["size_in_bytes"]
                or "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != item["digest"]):
            raise ValueError("Cost archive digest mismatch")
    with zipfile.ZipFile(path) as archive:
        entry, = archive.infolist()
        if entry.filename != "cost-host.tar" or not 0 < entry.file_size <= MAX_SIZE:
            raise ValueError("Unexpected cost archive member")
        with archive.open(entry) as src, path.with_suffix(".tar").open("xb") as out:
            shutil.copyfileobj(src, out)
    stage(path.with_suffix(".tar"), destination, "cost")


def restore_cost(destination):
    try:
        item = cost_artifact(cost_name(), int(os.environ["GITHUB_REPOSITORY_ID"]))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cost.zip"
            with path.open("xb") as stream:
                request(f"artifacts/{int(item['id'])}/zip", stream=stream)
            unpack_cost(path, item, destination)
    except (OSError, ValueError, KeyError, TypeError, StopIteration, subprocess.SubprocessError,
            EOFError, RuntimeError, zipfile.BadZipFile, zlib.error, tarfile.TarError) as error:
        print(f"Cost host miss ({type(error).__name__}). Building locally.", file=sys.stderr)
    else:
        print("installed=true")


if __name__ == "__main__":
    profile = os.environ.get("SCURRY_HOST_PROFILE", "packages")
    target = HOSTS[profile]
    archive = Path("test-host.tar")
    if sys.argv[1:] == ["key"]:
        print("key=" + compiler_key(profile))
    elif profile == "cost" and sys.argv[1:] == ["restore-cost"]:
        restore_cost(target)
    elif profile == "cost" and sys.argv[1:] == ["save-cost"]:
        bundle(Path(os.environ["RUNNER_TEMP"]) / "cost-host.tar", target, expected=executables("cost"))
        print("name=" + cost_name())
    elif sys.argv[1:] == ["bundle"]:
        bundle(archive, target, expected=executables(profile))
    elif sys.argv[1:] == ["install"]:
        stage(archive, target, profile)
    else:
        raise SystemExit("Expected key, bundle or install")
