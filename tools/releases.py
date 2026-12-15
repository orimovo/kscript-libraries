"""Create only new package-version tags. No checkout, package execution or force updates."""
import argparse
import json
from pathlib import Path
import re
import subprocess

SLUG = re.compile("[a-z][a-z0-9-]*")
NUMBER = r"(?:0|[1-9][0-9]*)"
PRE = rf"(?:{NUMBER}|[A-Za-z0-9-]*[A-Za-z-][A-Za-z0-9-]*)"
SEMVER = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:-{PRE}(?:\.{PRE})*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?")


def package_version(name, data):
    version = data["version"]
    if (not SLUG.fullmatch(name) or data["name"] != f"kscript/{name}"
            or data["kind"] != "library" or not SEMVER.fullmatch(version)):
        raise ValueError(f"Invalid package identity or SemVer for {name}")
    return version


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def tags():
    existing = set(git("tag", "--list").splitlines())
    pending = []
    manifests = git("ls-files", "libraries/kscript-*/kscript.json").splitlines()
    if not manifests:
        raise ValueError("No packages found")
    for manifest in manifests:
        folder = Path(manifest).parent
        data = json.loads(git("show", "HEAD:" + manifest))
        name = folder.name.removeprefix("kscript-")
        version = package_version(name, data)
        tag = f"{name}/v{version}"
        if tag in existing:
            # Treat the full package directory as the unit of publication.
            if git("rev-parse", f"refs/tags/{tag}:{folder.as_posix()}") != git("rev-parse", f"HEAD:{folder.as_posix()}"):
                raise ValueError(f"{tag} already published with different files. Bump {manifest}")
        else:
            pending.append(tag)
    return pending


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    pending = tags()
    print("Pending package tags", pending)
    if parser.parse_args().publish and pending:
        git("push", "--atomic", "origin", *(f"HEAD:refs/tags/{tag}" for tag in pending))
