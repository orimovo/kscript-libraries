"""Keep downloaded .debs only. APT owns dependency resolution and installation."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote

ARCHIVES = Path("/var/cache/apt/archives")


def restore(cache, name, metadata):
    # The runner's signed indexes determine the package, version and digest.
    # Never use a filename, checksum or package index supplied by the cache.
    path = cache / name
    if not path.is_file() or path.is_symlink():
        return
    data = path.read_bytes()
    if "SHA256: " + hashlib.sha256(data).hexdigest() not in metadata.splitlines():
        print(f"Discarding invalid {name}")
        return
    # Pass the bytes we checked, never a user-writable path, to root.
    subprocess.run(["sudo", "tee", str(ARCHIVES / name)], input=data,
                   stdout=subprocess.DEVNULL, check=True)


def download(package, cache, *, probe=False):
    args = ["apt-get", "install", "--download-only", "--no-install-recommends", "-y", package]
    plan = subprocess.check_output([*args, "--print-uris"], text=True)
    names = re.findall(r"^'[^']+' ([a-z0-9+.-]+_[^/\s_]+_[a-z0-9-]+\.deb) ", plan, re.M)
    for name in names:
        if (cache / name).is_file():
            pkg, version, arch = unquote(name[:-4]).split("_")
            spec = pkg if arch == "all" else f"{pkg}:{arch}"
            metadata = subprocess.check_output(["apt-cache", "show", f"{spec}={version}"], text=True)
            restore(cache, name, metadata)
    # The hosted index can point at a retired package. Bound only this
    # speculative download, never the refresh, retry or actual installation.
    limit = ["timeout", "--kill-after=5s", "30s"] if probe else []
    subprocess.run(["sudo", *limit, *args], check=True)
    cache.mkdir(exist_ok=True)
    for name in names:
        source = ARCHIVES / name
        if source.is_file() and not (cache / name).exists():
            with (cache / name).open("xb") as copy:
                copy.write(source.read_bytes())


def install(package):
    if package not in ("valgrind", "redis-server"):
        raise ValueError("Unexpected CI dependency")
    cache = Path(os.environ["RUNNER_TEMP"]) / ("apt-" + package)
    try:
        # Prefer the authenticated indexes shipped with the hosted image.
        download(package, cache, probe=True)
    except (OSError, subprocess.CalledProcessError):
        # Missing or stale indexes. Only refresh Ubuntu on hosted Noble.
        sources = Path("/etc/apt/sources.list.d/ubuntu.sources")
        options = ["-o", f"Dir::Etc::sourcelist={sources}", "-o", "Dir::Etc::sourceparts=-"] if sources.is_file() else []
        subprocess.run(["sudo", "apt-get", *options, "-o", "Acquire::Languages=none", "update", "-qq"], check=True)
        try:
            download(package, cache)
        except (OSError, subprocess.CalledProcessError):
            print("Download cache unavailable. Installing directly with APT.")
    subprocess.run(["sudo", "apt-get", "install", "-y", "--no-install-recommends", package], check=True)


if __name__ == "__main__":
    install(sys.argv[1])
