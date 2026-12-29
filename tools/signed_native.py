"""Reuse signed release files only with the receipt of the matching main producer.

The Linux discovery job verifies the signature and historical publication. This
runner checks build identity and provenance, then hashes the actual release
bytes. Nothing here installs a Cargo target, restores tests or signs anything.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Timer
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pr_native
from signed_source import DIGEST, NATIVE_LIMIT, PLATFORMS, REPO, TAG, WORKFLOW, asset, require, unique


HOSTS = {
    "linux-x64": ("ubuntu-24.04", "Linux", "X64"),
    "linux-arm64": ("ubuntu-24.04-arm", "Linux", "ARM64"),
    "macos-arm64": ("macos-15", "macOS", "ARM64"),
    "macos-x64": ("macos-15", "macOS", "ARM64"),
    "windows-x64": ("windows-2022", "Windows", "X64"),
    "windows-arm64": ("windows-11-arm", "Windows", "ARM64"),
}


def producer(role, platform):
    label, _, _ = HOSTS[platform]
    if role == "build":
        if platform == "linux-x64":
            return "companion-linux-build"
        return f"companions / companions ({label}, {platform}, build)"
    require(role == "window")
    if platform == "macos-x64":
        return "desktop-intel-window"
    return f"desktop / desktop ({label}, {platform})"


def source_tree(role):
    # The two companion manifests are built together. Desktop has its own
    # workspace, lock and vendored dependencies. No library catalogue input
    # is compiled into either release.
    paths = [".cargo", ".gitattributes", "Cargo.toml", "Cargo.lock", "rust-toolchain",
             "rust-toolchain.toml", WORKFLOW, ".github/actions/signed-native",
             "tools/signed_source.py", "tools/signed_native.py", "tools/pr_native.py",
             "tools/intel_target.sh", "tools/check_intel.py", "tools/debian12.sh", "tools/debian12_check.sh"]
    if role == "build":
        paths += ["services", "registry", "tools/companions.sh", ".github/workflows/ci-companions.yml"]
        paths += [p.as_posix() for p in Path("tests").glob("*.rs")]
    else:
        paths += ["desktop", "tools/window_program.sh", ".github/workflows/ci-desktop.yml"]
    require(pr_native.read("git", "rev-parse", "HEAD") == os.environ["GITHUB_SHA"])
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", *paths], check=True)
    require(not subprocess.check_output(["git", "ls-files", "--others", "-z", "--", *paths]))
    tree = subprocess.check_output(["git", "ls-tree", "-rz", "HEAD", "--", *paths])
    digest = hashlib.sha256(tree)
    # Include the bytes Cargo actually sees (e.g. checkout line endings).
    for entry in tree.rstrip(b"\0").split(b"\0"):
        info, name = entry.split(b"\t", 1)
        path = Path(os.fsdecode(name))
        require(info.startswith((b"100644 blob ", b"100755 blob ")) and not path.is_symlink())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def fingerprint(role, platform):
    _, system, arch = HOSTS[platform]
    require(os.environ["RUNNER_OS"] == system and os.environ["RUNNER_ARCH"] == arch)
    if platform == "macos-x64":
        require(os.environ["CARGO_BUILD_TARGET"] == "x86_64-apple-darwin")
    image = os.environ["ImageVersion"]
    require(image and os.environ["RUSTUP_TOOLCHAIN"])
    # pr_native includes absolute workspace, rustc, cargo, target, Rust/C
    # flags, Xcode/SDK or Visual Studio and Windows SDK directories.
    flags = {k: v for k, v in os.environ.items() if k.upper() == "AR" or k.upper().startswith((
        "CXX", "AR_", "RANLIB", "LDFLAGS", "LIBRARY_PATH", "CPPFLAGS", "SOURCE_DATE_EPOCH",
        "RUSTUP_", "KSCRIPT_", "CARGO_HOME", "CARGO_INCREMENTAL",
        "LIBCLANG_PATH", "DEVELOPER_DIR", "WINDOWSSDKVERSION", "VCTOOLSVERSION"))}
    inputs = [producer(role, platform), system, arch, image, os.getenv("ImageOS"), flags,
              pr_native.key(role, platform), source_tree(role)]
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def receipt(key, run, attempt, sha, files):
    require(re.fullmatch(DIGEST, key) and re.fullmatch("[0-9a-f]{40}", sha))
    return f"Signed native {run}.{attempt} {sha} {key} " + " ".join(
        f"{name}={files[name]}" for name in sorted(files))


def record(role, platform):
    files = {}
    folder = Path("target-artifacts")
    require(not folder.is_symlink())
    for name in pr_native.files(role, platform):
        path = folder / name
        require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= NATIVE_LIMIT)
        files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    print(receipt(os.environ["NATIVE_KEY"], int(os.environ["GITHUB_RUN_ID"]),
                  int(os.environ["GITHUB_RUN_ATTEMPT"]), os.environ["GITHUB_SHA"], files))


def request(endpoint, token, deadline, limit, *, binary=False):
    # gh follows the API's redirect to signed asset/log storage. Bound the
    # pipe even when the server omits Content-Length. One budget for all calls.
    require(time.monotonic() < deadline)
    args = ["gh", "api", "--hostname", "github.com", "--allow-escape-sequences"]
    if binary:
        args += ["-H", "Accept: application/octet-stream"]
    with subprocess.Popen([*args, f"repos/{REPO}/{endpoint}"], env=dict(os.environ, GH_TOKEN=token),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        timer = Timer(max(0, deadline - time.monotonic()), child.kill)
        timer.start()
        try:
            data = child.stdout.read(limit + 1)
            if len(data) > limit:
                child.kill()
            require(child.wait() == 0 and 0 < len(data) <= limit and time.monotonic() < deadline)
            return data
        finally:
            timer.cancel()


def restore(source, role, platform, key, token):
    require(token and isinstance(source, dict) and set(source) == {"run", "attempt", "tag", "sha", "files"})
    rid, attempt, tag, sha = (source[k] for k in ("run", "attempt", "tag", "sha"))
    require(all(type(n) is int and n > 0 for n in (rid, attempt)))
    require(re.fullmatch(TAG, tag) and re.fullmatch("[0-9a-f]{40}", sha))
    expected = {f for p in PLATFORMS for r in ("window", "build") for f in pr_native.files(r, p)}
    require(isinstance(source["files"], dict) and set(source["files"]) == expected
            and all(re.fullmatch(DIGEST, d) for d in source["files"].values()))
    files = {name: source["files"][name] for name in pr_native.files(role, platform)}
    deadline = time.monotonic() + 30

    def metadata(endpoint):
        return json.loads(request(endpoint, token, deadline, 8 * 1024 * 1024), object_pairs_hook=unique)

    run = metadata(f"actions/runs/{rid}")
    require(run["repository"]["id"] == run["head_repository"]["id"] == int(os.environ["GITHUB_REPOSITORY_ID"])
            and run["path"] == WORKFLOW and run["event"] == "push" and run["head_branch"] == "main"
            and run["id"] == rid and run["run_attempt"] == attempt and run["head_sha"] == sha
            and run["status"] == "completed" and run["conclusion"] == "success"
            and tag == f"catalog/{run['run_number']}.{attempt}"
            and run["run_number"] < int(os.environ["GITHUB_RUN_NUMBER"]))
    page = metadata(f"actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100")
    job, = [j for j in page["jobs"] if j["name"] == producer(role, platform)]
    require(page["total_count"] == len(page["jobs"]) and job["run_id"] == rid
            and job["run_attempt"] == attempt and job["head_sha"] == sha
            and job["status"] == "completed" and job["conclusion"] == "success"
            and job["runner_group_id"] == 0 and job["runner_group_name"] == "GitHub Actions"
            and job["labels"] == [HOSTS[platform][0]] and type(job["id"]) is int and job["id"] > 0)
    step, = [s for s in job["steps"] if s["name"] == "Record native build identity"]
    require(step["conclusion"] == "success")
    log = request(f"actions/jobs/{job['id']}/logs", token, deadline, 8 * 1024 * 1024)
    receipts = re.findall(rb"(?m)^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z "
                          rb"(Signed native [1-9][0-9]*\.[1-9][0-9]* [^\r\n]*)\r?$", log)
    require(receipts == [receipt(key, rid, attempt, sha, files).encode()])

    release = metadata(f"releases/tags/{tag}")
    require(release["tag_name"] == tag and release["draft"] is False and release["published_at"])
    destination = Path("prebuilt-native")
    require(not destination.exists() and not destination.is_symlink())
    with tempfile.TemporaryDirectory(dir=".") as tmp:
        staged = Path(tmp) / "programs"
        staged.mkdir()
        for name, digest in files.items():
            item = asset(release, name, NATIVE_LIMIT)
            data = request(f"releases/assets/{item['id']}", token, deadline, item["size"], binary=True)
            require(len(data) == item["size"] and hashlib.sha256(data).hexdigest() == digest)
            path = staged / name
            path.write_bytes(data)
            path.chmod(0o755)
        staged.rename(destination)


def main(command):
    if (os.environ.get("GITHUB_REPOSITORY") != REPO or os.environ.get("GITHUB_EVENT_NAME") != "push"
            or os.environ.get("GITHUB_REF") != "refs/heads/main"):
        return
    role, platform = os.environ["NATIVE_ROLE"], os.environ["PLATFORM"]
    require(role in ("window", "build") and platform in HOSTS)
    if command == "record":
        record(role, platform)
        return
    require(command == "restore")
    token = os.environ.pop("GH_TOKEN", "")
    try:
        key = fingerprint(role, platform)
        print(f"key={key}")
        source = json.loads(os.environ.get("SOURCE", "{}"), object_pairs_hook=unique)
        if source:
            restore(source, role, platform, key, token)
            print("mode=restored")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Native reuse miss ({type(error).__name__}). Building clean.", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])
