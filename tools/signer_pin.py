"""The signer that releases use: registry/signer.json.

    signer_pin.py write catalog/N.M
    signer_pin.py verify --base REF [--only]
    signer_pin.py drift

`write` moves the pin to a release. `verify` checks a change of the pin, without
any key, and says in GITHUB_OUTPUT whether there is one and which commit has to
be rebuilt. `drift` says when releases use a signer older than the source.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PIN = "registry/signer.json"
SOURCES = ("registry/src", "registry/Cargo.toml", "registry/Cargo.lock")
PROGRAM = "kscript-registry-linux-x64"
FIELDS = {"tag": r"catalog/([1-9][0-9]*)\.([1-9][0-9]*)", "sumsSha256": r"[0-9a-f]{64}",
          "linuxX64Sha256": r"[0-9a-f]{64}"}


class Stop(Exception):
    pass


def parse(content):
    try:
        pin = json.loads(content)
        if set(pin) - {"goesBackFrom"} != set(FIELDS) or not all(
                re.fullmatch(form, pin[name]) for name, form in FIELDS.items()):
            raise ValueError
    except (ValueError, TypeError):
        raise Stop(f"{PIN} is not valid: it holds {', '.join(FIELDS)}") from None
    return pin


def load(root=ROOT):
    try:
        return parse((Path(root) / PIN).read_bytes())
    except OSError:
        raise Stop(f"{PIN} is missing") from None


def number(tag):
    return tuple(map(int, re.fullmatch(FIELDS["tag"], tag).groups()))


def run(*args, cwd=ROOT, data=None):
    done = subprocess.run(args, cwd=cwd, input=data, capture_output=True, timeout=300)
    if done.returncode:
        raise Stop(f"{' '.join(args[:3])} failed: {done.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return done.stdout


def download(repository, tag, asset):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "asset"
        run("curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--retry", "3", "--max-time", "120",
            "--max-filesize", str(32 << 20), "-o", str(path),
            f"https://github.com/{repository}/releases/download/{tag}/{asset}")
        return path.read_bytes()


def released(repository, tag, fetch=download):
    """The two digests of a released signer, the program's own checked against them."""
    sums = fetch(repository, tag, "SHA256SUMS")
    listed = re.findall(rf"(?m)^([0-9a-f]{{64}})  {PROGRAM}$", sums.decode("utf-8", "replace"))
    if len(listed) != 1 or sha256(fetch(repository, tag, PROGRAM)).hexdigest() != listed[0]:
        raise Stop(f"{PROGRAM} of {tag} is not the one that its SHA256SUMS lists")
    return sha256(sums).hexdigest(), listed[0]


def verify(repository, base, only, root=ROOT, fetch=download):
    """The commit to rebuild when the pin differs from `base`, or None."""
    pin = load(root)
    changed = run("git", "diff", "--no-renames", "--name-only", base, "HEAD", cwd=root).decode().split()
    if PIN not in changed:
        return None
    try:
        old = parse(run("git", "show", f"{base}:{PIN}", cwd=root))
    except Stop:
        old = None  # The change that adds the file.
    if old:
        if only and changed != [PIN]:
            raise Stop(f"A change of {PIN} changes nothing else")
        if number(pin["tag"]) < number(old["tag"]) and pin.get("goesBackFrom") != old["tag"]:
            raise Stop(f"{pin['tag']} is older than {old['tag']}. To go back, say \"goesBackFrom\": \"{old['tag']}\"")
    commit = run("git", "rev-parse", "--verify", f"refs/tags/{pin['tag']}^{{commit}}", cwd=root).decode().strip()
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", commit, "refs/remotes/origin/main"],
                              cwd=root, capture_output=True, timeout=60)
    if ancestor.returncode:
        raise Stop(f"The commit of {pin['tag']} is not on main")
    if (pin["sumsSha256"], pin["linuxX64Sha256"]) != released(repository, pin["tag"], fetch):
        raise Stop(f"{PIN} does not hold the digests of {pin['tag']}")
    return commit


def drift(root=ROOT):
    """Says when the signer's source is no longer that of the pinned release."""
    pin = load(root)
    same = subprocess.run(["git", "diff", "--quiet", f"refs/tags/{pin['tag']}", "HEAD", "--", *SOURCES],
                          cwd=root, capture_output=True, timeout=60).returncode
    if same == 0:
        return ""
    if same != 1:
        raise Stop(f"Cannot compare with {pin['tag']}")
    return (f"The signer's source differs from that of {pin['tag']}, which releases use. After a release "
            f"with the new one: python3 -B tools/signer_pin.py write catalog/N.M, and open a pull request.")


def write(repository, tag, root=ROOT, fetch=download):
    """Writes the pin from a release, for a pull request like any other."""
    if not re.fullmatch(FIELDS["tag"], tag):
        raise Stop(f"Not a catalogue release: {tag}")
    old = load(root)
    sums, program = released(repository, tag, fetch)
    pin = dict(tag=tag, sumsSha256=sums, linuxX64Sha256=program)
    if number(tag) < number(old["tag"]):
        pin["goesBackFrom"] = old["tag"]
    (Path(root) / PIN).write_text(json.dumps(pin, indent=2) + "\n", encoding="utf-8")
    return f"{PIN} names {tag}. Commit it alone and open a pull request."


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("write", "verify", "drift"))
    parser.add_argument("tag", nargs="?")
    parser.add_argument("--base")
    parser.add_argument("--root", type=Path, default=ROOT, help="the checkout to check")
    parser.add_argument("--only", action="store_true")
    args = parser.parse_args()
    try:
        repository = os.environ.get("GITHUB_REPOSITORY", "orimovo/kscript-libraries")
        if args.command == "write":
            print(write(repository, args.tag or ""))
            return
        if args.command == "drift":
            if said := drift():
                print(f"::warning::{said}")
                if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
                    with open(summary, "a", encoding="utf-8") as file:
                        file.write(said + "\n")
            return
        commit = verify(repository, args.base, args.only, args.root)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"rebuild={commit or ''}\nsha256={load(args.root)['linuxX64Sha256']}\n")
    except (Stop, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"::error::{error}")


if __name__ == "__main__":
    main()
