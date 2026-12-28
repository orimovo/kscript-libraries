"""Choose the KScript that a run tests the libraries with.

`gate` decides: libraries.yml tags and publishes only what passes with it. It is
the newest release of KScript. `other` is kscript-lang main, which
other-kscript.yml reports on and which stops nothing.

needs-newer-kscript.txt is one line, a release and why it is not enough:
`0.17.0 orm needs the new date type`. While that is the newest release, main of
the libraries needs something that came after it, and the two change places. A
newer release ends that by itself.

Writes sha, version and ref as GitHub step outputs. `version` is always the
release, which the catalogue is built for. In reusable jobs, `checkout` verifies
the discovery artifact and checks out that exact revision without step outputs.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import quote

from compiler_range import parse, satisfies
from releases import git, packages

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "orimovo/kscript-lang"
MARKER = "needs-newer-kscript.txt"
VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


def gh(*args):
    return subprocess.check_output(["gh", *args], encoding="utf-8").strip()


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


def commit(ref, ask):
    # The ref is also written to GITHUB_OUTPUT. Keep it to one printable
    # line and encode it as a path, never a query or a relative path.
    if not ref.isprintable() or any(part in ("", ".", "..") for part in ref.split("/")):
        raise ValueError("Expected a compiler branch or commit")
    sha = ask("api", f"repos/{REPOSITORY}/commits/{quote(ref)}", "--jq", ".sha")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"GitHub gave no commit for {ref}")
    return sha


def resolve(side, asked, root, tags, ask=gh):
    """The commit of kscript-lang for one side, resolved once for a whole run."""
    release = newest(ask("release", "list", "--repo", REPOSITORY, "--exclude-drafts", "--limit", "100",
                         "--json", "tagName", "--jq", ".[].tagName").split())
    main = waits(release, root) == (side == "gate")
    if side == "gate" and (lost := left_out(release, root, tags)):
        raise ValueError(f"A catalogue for KScript {release} would lose published libraries: {', '.join(lost)}")
    # By its full name: a branch can have the name of a tag.
    ref = asked or ("heads/main" if main else f"tags/v{release}")
    return dict(sha=commit(ref, ask), version=release, ref=ref)


def read_pin(temp):
    """Require the fixed-size pin and allow only its optional Git pack."""
    folder = temp / "compiler-pin"
    pin = folder / "compiler.sha"
    pack = folder / "compiler.pack"
    if (folder.is_symlink() or set(folder.iterdir()) - {pin, pack} or pin.is_symlink()
            or pack.is_symlink() or (pack.exists() and not pack.is_file())
            or not pin.is_file() or pin.stat().st_size != 40):
        raise ValueError("Invalid compiler discovery artifact")
    return pin.read_bytes().decode("ascii")


def verify_pin(pin, ref, event, payload, root, ask=gh):
    """Bind reusable workers to the gate. Never silently advance discovery's pin."""
    if not re.fullmatch(r"[0-9a-f]{40}", pin):
        raise ValueError("Expected a full compiler commit")
    # Use the original dispatch event, never the reusable workflow's inputs,
    # to identify a test-only branch with an explicit compiler override.
    if event == "workflow_dispatch":
        inputs = payload.get("inputs") or {}
        if inputs.get("compiler"):
            default = payload["repository"]["default_branch"]
            if (not ref.startswith("refs/heads/") or ref in ("refs/heads/main", f"refs/heads/{default}")
                    or inputs.get("release_sha") or inputs.get("stable_editor") not in (None, False, "false")):
                raise ValueError("Only a test branch may select another compiler")
            requested = commit(inputs["compiler"], ask)
            if requested != pin:
                raise ValueError("Discovered compiler does not match the requested revision")
            return requested

    # Discovery already checked catalogue eligibility with the full tag history.
    # Workers independently verify the release/main selection on shallow clones.
    trusted = resolve("gate", "", root, [], ask)
    if trusted["sha"] == pin:
        return trusted["sha"]
    if trusted["ref"] == "heads/main":
        # Upstream may have advanced while a worker was queued. Require the
        # discovered commit itself to be the merge base of the two exact SHAs.
        comparison = json.loads(ask("api", f"repos/{REPOSITORY}/compare/{pin}...{trusted['sha']}?per_page=1"))
        if (comparison["status"] == "ahead" and comparison["base_commit"]["sha"] == pin
                and comparison["merge_base_commit"]["sha"] == pin):
            return comparison["merge_base_commit"]["sha"]
    raise ValueError("Discovered compiler does not match the trusted KScript gate")


def checkout(root, temp, ref, event, payload, ask=gh, *, host_sha=None):
    """Fetch only the verified public commit into a new, detached worktree."""
    sha = verify_pin(read_pin(temp), ref, event, payload, root, ask)
    if host_sha is not None and host_sha != sha:
        raise ValueError("Host artifact does not match the verified compiler")
    target = root / "toolchain"
    target.mkdir()  # Refuse existing trees, including symlinks and dangling links.
    with tempfile.TemporaryDirectory(dir=temp) as home:
        # Never forward the API token, Git overrides, credential helpers or
        # runner .netrc to the anonymous HTTPS fetch.
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ}
        env.update(HOME=home, USERPROFILE=home, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                   GIT_ALLOW_PROTOCOL="https", GIT_CONFIG_GLOBAL=str(Path(home) / "empty.gitconfig"))
        options = ["-c", f"core.hooksPath={Path(home) / 'no-hooks'}", "-c", "credential.helper=",
                   "-c", "http.followRedirects=false"]
        if os.name == "nt":
            options += ["-c", "http.sslBackend=schannel", "-c", "core.longpaths=true"]

        def run(*args, stdin=subprocess.DEVNULL):
            return subprocess.check_output(["git", *options, *args], cwd=target, env=env,
                                           stdin=stdin, encoding="utf-8").strip()

        run("init", "--quiet", "--template=")
        pack = temp / "compiler-pin" / "compiler.pack"
        if pack.is_file():
            # The pack carries objects only, never hooks, refs, config or a
            # working tree. Its single commit intentionally omits its parents.
            (target / ".git" / "shallow").write_bytes((sha + "\n").encode("ascii"))
            with pack.open("rb") as source:
                run("index-pack", "--strict", "--stdin", stdin=source)
            revision = sha
        else:
            run("fetch", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules",
                "https://github.com/orimovo/kscript-lang.git", sha)
            revision = "FETCH_HEAD"
        if run("rev-parse", "--verify", revision + "^{commit}") != sha:
            raise ValueError("Fetched KScript revision differs from discovery")
        run("checkout", "--quiet", "--detach", "--no-recurse-submodules", sha, "--")
        if run("rev-parse", "--verify", "HEAD") != sha:
            raise ValueError("Checked out KScript revision differs from discovery")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("side", choices=("gate", "other", "checkout"))
    parser.add_argument("--compiler", default="", help="A branch or commit of kscript-lang, in place of the chosen one")
    args = parser.parse_args()
    if args.side == "checkout":
        if args.compiler:
            parser.error("checkout accepts only the discovery pin")
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        checkout(ROOT, Path(os.environ["RUNNER_TEMP"]), os.environ["GITHUB_REF"], os.environ["GITHUB_EVENT_NAME"],
                 event, host_sha=os.environ.get("HOST_SHA"))
        raise SystemExit
    result = resolve(args.side, args.compiler, ROOT, git("tag", "--list").splitlines())
    print("\n".join(f"{name}={value}" for name, value in result.items()))
