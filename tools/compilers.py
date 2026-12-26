"""Choose the KScript that a run tests the libraries with. Reads only.

`gate` decides: libraries.yml tags and publishes only what passes with it. It is
the newest release of KScript. `other` is kscript-lang main, which
other-kscript.yml reports on and which stops nothing.

needs-newer-kscript.txt is one line, a release and why it is not enough:
`0.17.0 orm needs the new date type`. While that is the newest release, main of
the libraries needs something that came after it, and the two change places. A
newer release ends that by itself.

Writes sha, version and ref as GitHub step outputs. `version` is always the
release, which the catalogue is built for.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess

from compiler_range import parse, satisfies
from releases import git, packages

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "orimovo/kscript-lang"
MARKER = "needs-newer-kscript.txt"
VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True).strip()


def number(version):
    return parse(version)[0]


def newest(tags):
    """The highest released version. A catalogue tag or a release candidate is none."""
    found = [match[1] for tag in tags if (match := re.fullmatch(f"v({VERSION})", tag))]
    if not found:
        raise ValueError("There is no KScript release to test with")
    return max(found, key=number)


def waits(release, root):
    """True while the libraries need something newer than the newest release."""
    marker = root / MARKER
    if not marker.is_file():
        return False
    line = marker.read_text(encoding="utf-8").strip()
    named, _, why = line.partition(" ")
    if "\n" in line or not why.strip() or not re.fullmatch(VERSION, named) or number(named) > number(release):
        raise ValueError(f"{MARKER} is one line, the newest release that is not enough and why, "
                         f"such as '{release} orm needs the new date type', not {line!r}")
    return named == release


def left_out(release, root, tags):
    """Published libraries that a catalogue for this release would no longer hold."""
    lost = []
    for slug, folder in packages(root / "libraries").items():
        data = json.loads((folder / "kscript.json").read_text(encoding="utf-8"))
        if ("kscript" in data and not satisfies(release, data["kscript"])
                and any(tag.startswith(f"{slug}/v") for tag in tags)):
            lost.append(f"kscript/{slug} needs KScript {data['kscript']}")
    return lost


def resolve(side, asked, root, tags, ask=gh):
    """The commit of kscript-lang for one side, resolved once for a whole run."""
    release = newest(ask("release", "list", "--repo", REPOSITORY, "--exclude-drafts", "--limit", "100",
                         "--json", "tagName", "--jq", ".[].tagName").split())
    main = waits(release, root) == (side == "gate")
    if side == "gate" and (lost := left_out(release, root, tags)):
        raise ValueError(f"A catalogue for KScript {release} would lose published libraries: {', '.join(lost)}")
    # By its full name: a branch can have the name of a tag.
    ref = asked or ("heads/main" if main else f"tags/v{release}")
    sha = ask("api", f"repos/{REPOSITORY}/commits/{ref}", "--jq", ".sha")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"GitHub gave no commit for {ref}")
    return dict(sha=sha, version=release, ref=ref)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("side", choices=("gate", "other"))
    parser.add_argument("--compiler", default="", help="A branch or commit of kscript-lang, in place of the chosen one")
    args = parser.parse_args()
    result = resolve(args.side, args.compiler, ROOT, git("tag", "--list").splitlines())
    print("\n".join(f"{name}={value}" for name, value in result.items()))
