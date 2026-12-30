"""The signer that releases use: registry/signer.json.

    signer_pin.py verify --base REF [--only]
    signer_pin.py propose RELEASE_TAG

`verify` checks a change of the pin, without any key, and says in GITHUB_OUTPUT
whether there is one and which commit has to be rebuilt. `propose` opens the
pull request that moves the pin, after a release with a changed signer.
"""
import argparse
import base64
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
BRANCH = "ci/signer-pin"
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


def api(repository, path, method="GET", **body):
    args = ["gh", "api", "-X", method, f"repos/{repository}/{path}"]
    if body:
        args += ["--input", "-"]
    said = run(*args, data=json.dumps(body).encode() if body else None)
    return json.loads(said) if said.strip() else None


def propose(repository, tag, commit, root=ROOT, fetch=download, call=api):
    """One branch with one changed file, and a pull request for it. Nothing is merged."""
    pin = load(root)
    same = subprocess.run(["git", "diff", "--quiet", f"refs/tags/{pin['tag']}", commit, "--", *SOURCES],
                          cwd=root, capture_output=True, timeout=60).returncode
    if same == 0:
        return f"The signer is the one of {pin['tag']}"
    if same != 1:
        raise Stop(f"Cannot compare with {pin['tag']}")
    if number(tag) <= number(pin["tag"]):
        return f"{pin['tag']} is pinned already"
    sums, program = released(repository, tag, fetch)
    content = json.dumps(dict(tag=tag, sumsSha256=sums, linuxX64Sha256=program), indent=2) + "\n"
    head = call(repository, "git/ref/heads/main")["object"]["sha"]
    base = call(repository, f"git/commits/{head}")["tree"]["sha"]
    blob = call(repository, "git/blobs", "POST", content=base64.b64encode(content.encode()).decode(),
                encoding="base64")["sha"]
    tree = call(repository, "git/trees", "POST", base_tree=base,
                tree=[dict(path=PIN, mode="100644", type="blob", sha=blob)])["sha"]
    title = f"Pin the signer of {tag}"
    new = call(repository, "git/commits", "POST", message=title, tree=tree, parents=[head])["sha"]
    if any(ref["ref"] == f"refs/heads/{BRANCH}" for ref in call(repository, f"git/matching-refs/heads/{BRANCH}")):
        call(repository, f"git/refs/heads/{BRANCH}", "PATCH", sha=new, force=True)
    else:
        call(repository, "git/refs", "POST", ref=f"refs/heads/{BRANCH}", sha=new)
    owner = repository.split("/")[0]
    if call(repository, f"pulls?state=open&head={owner}:{BRANCH}"):
        return f"Moved {BRANCH} to {tag}"
    body = (f"The signer's source changed since {pin['tag']}. This moves the pin to {tag}.\n\n"
            f"| {PIN} | |\n| --- | --- |\n| tag | `{tag}` |\n| SHA256SUMS | `{sums}` |\n"
            f"| {PROGRAM} | `{program}` |\n\n"
            "The checks rebuild the program from the tagged commit and compare it byte for byte.")
    call(repository, "pulls", "POST", title=title, head=BRANCH, base="main", body=body)
    return f"Opened the pull request for {tag}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("verify", "propose"))
    parser.add_argument("tag", nargs="?")
    parser.add_argument("--base")
    parser.add_argument("--only", action="store_true")
    args = parser.parse_args()
    try:
        repository = os.environ["GITHUB_REPOSITORY"]
        if args.command == "propose":
            print(propose(repository, args.tag, os.environ["GITHUB_SHA"]))
            return
        commit = verify(repository, args.base, args.only)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"rebuild={commit or ''}\nsha256={load()['linuxX64Sha256']}\n")
    except (Stop, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"::error::{error}")


if __name__ == "__main__":
    main()
