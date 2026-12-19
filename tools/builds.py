"""Discover and run one reviewed library's optional CI build. Never used by the CLI."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from releases import package_version, packages, SLUG


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"


def package(slug, folders):
    if not SLUG.fullmatch(slug) or slug not in folders:
        raise ValueError("Invalid package slug")
    root = folders[slug]
    manifest = root / "kscript.json"
    script = root / "ci" / "build.sh"
    if any(path.is_symlink() for path in (root, manifest, script.parent, script)):
        raise ValueError("Expected a regular package directory and build script")
    if not script.is_file():
        raise ValueError(f"Missing build script for {slug}")
    version = package_version(slug, json.loads(manifest.read_text(encoding="utf-8")))
    return root, version


def discover():
    slugs = []
    folders = packages(LIBRARIES)
    for slug, root in folders.items():
        script = root / "ci" / "build.sh"
        if script.exists() or script.is_symlink():
            package(slug, folders)
            slugs.append(slug)
    return slugs


def build(slug, output):
    root, version = package(slug, packages(LIBRARIES))
    if output.exists() or output.is_symlink():
        raise ValueError("Choose an unused output directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp).resolve()
        stage = work / "files"
        stage.mkdir()
        # The script is trusted builder code. Keep workflow credentials and
        # runner command files out of its environment, even on local reruns.
        env = dict(PATH=os.environ["PATH"], HOME=str(work), TMPDIR=str(work),
                   CI="true", KSCRIPT_PACKAGE=f"kscript/{slug}", KSCRIPT_VERSION=version,
                   KSCRIPT_OUTPUT_DIR=str(stage))
        # Resolve through PATH: Windows would start a bare "bash" from System32,
        # which is the WSL launcher, before looking at PATH.
        bash = shutil.which("bash")
        if not bash:
            raise ValueError("bash is not on PATH")
        subprocess.run([bash, "-eu", "-o", "pipefail", "ci/build.sh"],
                       cwd=root, env=env, check=True)
        if stage.is_symlink() or not stage.is_dir():
            raise ValueError("Build replaced the output directory")
        files = 0
        for item in stage.rglob("*"):
            if item.is_symlink() or item.name.startswith("."):
                raise ValueError("Links and hidden outputs are unsupported")
            if item.is_dir():
                continue
            if not item.is_file() or item.stat().st_nlink != 1:
                raise ValueError("Only regular output files are supported")
            files += 1
        if not files:
            raise ValueError("Build produced no files")
        stage.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("slug", nargs="?")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.list and not args.slug and not args.output:
        print(json.dumps(discover()))
    elif args.slug and args.output and not args.list:
        build(args.slug, args.output.absolute())
    else:
        parser.error("Use --list or SLUG --output DIRECTORY")
