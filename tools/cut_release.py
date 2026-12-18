"""Describe what a catalogue release of HEAD would publish. Reads only; never tags or publishes."""
import argparse
import json
from pathlib import Path
import re

from catalog import channel, compatible
from releases import git, packages, tags

CATALOG_TAG = re.compile(r"catalog/([1-9][0-9]*)[.]([1-9][0-9]*)")
SHOWN = 50


def latest_catalog():
    found = (CATALOG_TAG.fullmatch(tag) for tag in git("tag", "--list", "catalog/*").splitlines())
    ordered = sorted((m for m in found if m), key=lambda m: (int(m[1]), int(m[2])))
    return ordered[-1][0] if ordered else None


def plan(root, compiler):
    """Return the release preview. Raises if a published package version changed."""
    pending = tags()
    versions, excluded = {}, {}
    for slug, folder in packages(root / "libraries").items():
        data = json.loads((folder / "kscript.json").read_text(encoding="utf-8"))
        if compatible(slug, data, compiler):
            versions[slug] = data["version"]
        else:
            excluded[slug] = data["kscript"]
    previous = latest_catalog()
    commits = []
    if previous:
        commits = git("log", "--format=%h %s", f"refs/tags/{previous}..HEAD").splitlines()
    return dict(sha=git("rev-parse", "HEAD"), compiler=compiler, previous=previous,
                commits=commits, tags=pending, excluded=excluded,
                channel=channel(versions.values()), packages=len(versions))


def block(lines):
    """Indent rather than fence: commit subjects cannot close an indented block."""
    return ["", *(f"    {line}" for line in lines or ["none"]), ""]


def markdown(result):
    commits = result["commits"]
    shown = commits[:SHOWN]
    if len(commits) > SHOWN:
        shown.append(f"... {len(commits) - SHOWN} more")
    return "\n".join([
        "## KScript libraries release preview",
        f"Source `{result['sha']}` · compiler `{result['compiler']}` · "
        f"**{result['channel']}** · {result['packages']} packages",
        "",
        f"### Commits since `{result['previous'] or 'no earlier catalogue'}`",
        *block(shown),
        "### New package tags",
        *block(result["tags"]),
        "### Left out: compiler range not met",
        *block([f"kscript/{slug} needs {need}" for slug, need in result["excluded"].items()]),
    ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, help="KScript version the catalogue would ship with")
    args = parser.parse_args()
    print(markdown(plan(Path.cwd(), args.compiler)))
