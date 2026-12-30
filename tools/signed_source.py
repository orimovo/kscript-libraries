"""Discover one previous published main build. Output only authenticated asset digests."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import signer_pin  # noqa: E402

REPO = "orimovo/kscript-libraries"
WORKFLOW = ".github/workflows/libraries.yml"
CATALOGUE = "kscript-libraries-v1.json"
INDEX = "kscript-registry-v1.json"
VERIFIER = "kscript-registry-linux-x64"
NATIVE_LIMIT = 64 * 1024 * 1024
LIMITS = {CATALOGUE: 16 * 1024 * 1024, INDEX: 16384, "kscript-registry-v1.sig": 64, "kscript-ide.vsix": 131072}
PLATFORMS = [f"{os_name}-{arch}" for os_name in ("linux", "macos", "windows") for arch in ("arm64", "x64")]
TAG = r"catalog/[1-9][0-9]*[.][1-9][0-9]*"
DIGEST = r"[0-9a-f]{64}"


def require(condition):
    if not condition:
        raise ValueError("Unverified catalogue")


def request(endpoint, limit=8 * 1024 * 1024, *, binary=False):
    # Linux discovery only. Cap bytes written even for a chunked response.
    accept = "application/octet-stream" if binary else "application/vnd.github+json"
    with tempfile.TemporaryFile() as out:
        subprocess.run(["prlimit", f"--fsize={limit + 1}", "--", "gh", "api", "--hostname", "github.com",
                        "--allow-escape-sequences", "-H", f"Accept: {accept}", f"repos/{REPO}/{endpoint}"],
                       env={k: os.environ[k] for k in ("PATH", "HOME", "GH_TOKEN")},
                       timeout=8, check=True, stdout=out, stderr=subprocess.DEVNULL)
        require(0 < out.tell() <= limit)
        out.seek(0)
        return out.read()


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def metadata(endpoint):
    return json.loads(request(endpoint), object_pairs_hook=unique)


def previous_run():
    repo_id = int(os.environ["GITHUB_REPOSITORY_ID"])
    head = os.environ["GITHUB_SHA"]
    require(re.fullmatch(r"[0-9a-f]{40}", head))
    page = metadata("actions/workflows/libraries.yml/runs?branch=main&event=push&status=success&per_page=1")
    run, = page["workflow_runs"]
    rid, number, attempt, sha = run["id"], run["run_number"], run["run_attempt"], run["head_sha"]
    require(all(type(n) is int and n > 0 for n in (rid, number, attempt)))
    require(run["repository"]["id"] == run["head_repository"]["id"] == repo_id
            and run["path"] == WORKFLOW and run["event"] == "push" and run["head_branch"] == "main"
            and run["status"] == "completed" and run["conclusion"] == "success"
            and number < int(os.environ["GITHUB_RUN_NUMBER"]) and re.fullmatch(r"[0-9a-f]{40}", sha))
    tag = f"catalog/{number}.{attempt}"
    subprocess.run(["git", "merge-base", "--is-ancestor", sha, head], check=True, timeout=5,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return dict(run=rid, attempt=attempt, sha=sha, tag=tag)


def publication(source):
    rid, attempt, sha = source["run"], source["attempt"], source["sha"]
    page = metadata(f"actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100")
    require(page["total_count"] == len(page["jobs"]))
    for name in ("ci-ok", "tag", "publish"):
        job, = [item for item in page["jobs"] if item["name"] == name]
        require(job["run_id"] == rid and job["run_attempt"] == attempt and job["head_sha"] == sha
                and job["conclusion"] == "success" and job["runner_group_id"] == 0
                and job["runner_group_name"] == "GitHub Actions")
        if name == "publish":
            completed = {step["name"] for step in job["steps"] if step["conclusion"] == "success"}
            require({"Sign with the approved signer", "Verify the complete signed index",
                     "Publish the tested catalogue in main history order"} <= completed)


def release(tag):
    data = metadata(f"releases/tags/{tag}")
    require(data["tag_name"] == tag and data["draft"] is False and data["published_at"]
            and type(data["prerelease"]) is bool)
    return data


def asset(data, name, limit):
    item, = [a for a in data["assets"] if a["name"] == name]
    require(item["state"] == "uploaded" and type(item["id"]) is int and item["id"] > 0
            and type(item["size"]) is int and 0 < item["size"] <= limit)
    return item


def fetch(data, name, limit):
    item = asset(data, name, limit)
    payload = request(f"releases/assets/{item['id']}", item["size"], binary=True)
    require(len(payload) == item["size"])
    return payload


def signed_files(folder, data, channel):
    # Catalogue mode verifies the complete registry signature and the hashes
    # of the catalogue and VSIX. Desktop digests are inside that catalogue.
    index = json.loads((folder / INDEX).read_bytes(), object_pairs_hook=unique)
    catalogue = json.loads((folder / CATALOGUE).read_bytes(), object_pairs_hook=unique)
    tag = data["tag_name"]
    require(index["tag"] == tag and index["channel"] == channel and index["registry"] == REPO
            and index["schemaVersion"] == catalogue["schemaVersion"] == 1)
    files = {}
    for platform in PLATFORMS:
        for kind in ("services", "registry", "desktop"):
            name = f"kscript-{kind}-{platform}" + (".exe" if platform.startswith("windows-") else "")
            item = asset(data, name, NATIVE_LIMIT)
            if kind == "registry":
                digest = index["sha256"][name]
            else:
                entry = catalogue["programs"][kind][platform]
                require(entry["name"] == name and entry["tag"] == tag and entry["size"] == item["size"])
                digest = entry["sha256"]
                if kind == "services":
                    require(index["sha256"][name] == digest)
            require(re.fullmatch(DIGEST, digest))
            files[name] = digest
    return files


def discover():
    if os.environ.get("GITHUB_EVENT_NAME") != "push" or os.environ.get("GITHUB_REF") != "refs/heads/main":
        return {}
    require(os.environ["GITHUB_REPOSITORY"] == REPO)
    # signer_pin.load has checked the form of both.
    named = signer_pin.load()
    pin, expected = named["tag"], named["linuxX64Sha256"]
    key = os.environ["KSCRIPT_REGISTRY_PUBLIC_KEY"]
    require(re.fullmatch(r"[a-fA-F0-9]{64}", key))
    source = previous_run()
    tag = source["tag"]
    with ThreadPoolExecutor(max_workers=5) as pool, tempfile.TemporaryDirectory() as tmp:
        checked = pool.submit(publication, source)
        ref = pool.submit(metadata, f"git/ref/tags/{tag}")
        signer_release = pool.submit(release, pin)
        data = release(tag)
        checked.result()
        target = ref.result()["object"]
        require(target["type"] == "commit" and target["sha"] == source["sha"])
        signer = pool.submit(fetch, signer_release.result(), VERIFIER, NATIVE_LIMIT)
        downloads = {name: pool.submit(fetch, data, name, limit) for name, limit in LIMITS.items()}
        root = Path(tmp)
        folder = root / "catalogue"
        folder.mkdir()
        for name, payload in downloads.items():
            (folder / name).write_bytes(payload.result())
        verifier = root / "verifier"
        require(hashlib.sha256(signer.result()).hexdigest() == expected)
        verifier.write_bytes(signer.result())
        verifier.chmod(0o700)
        channel = "prerelease" if data["prerelease"] else "stable"
        subprocess.run([verifier, "verify", folder, channel, tag, key, root / "state", "catalogue"],
                       cwd=root, env={}, check=True, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        source["files"] = signed_files(folder, data, channel)
    return source


def main():
    try:
        source = discover()
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError,
            signer_pin.Stop) as error:
        print(f"No verified previous publication ({type(error).__name__}). Build clean.", file=sys.stderr)
        source = {}
    print("source=" + json.dumps(source, separators=(",", ":")))


if __name__ == "__main__":
    main()
