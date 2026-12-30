"""Assemble the offline library catalogue and report its release channel."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import re
import sys
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZipInfo

from compiler_range import satisfies
from releases import package_version, packages


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
WEB = ("kscript.json", "kscript.lock", "web.kscript",
       "_components/home.kscript", "_components/hello-card.kscript")
# The starter's manifest and lock are kept in _starter so that libraries/kscript.json
# can be the environment library examples resolve against. An older tree has them
# beside the packages.
MOVED = ("kscript.json", "kscript.lock")
# `kscript make app DIR --issues` writes these files, then copies each package
# that the manifest names. They come from the tested example and from the
# package that owns the browser client, so no second copy can drift.
ISSUES = {
    **{name: f"examples/issues-web/{name}" for name in (
        "kscript.json", "main.kscript", "close.kscript", "store.kscript",
        "views.kscript", "migrate.kscript", "worker.kscript")},
    "README.md": "examples/issues-web/STARTER.md",
    "close.test.kscript": "tests/issue-contract.test.kscript",
}
# `kscript make auth` copies one of these into a project, with the browser's half
# of the package beside it. An older tree has no templates.
AUTH = {
    **{f"{kind}/{name}": f"libraries/_starter/auth/{kind}/{name}" for kind in ("password", "passkeys")
       for name in ("auth.kscript", "auth-views.kscript", "auth.test.kscript")},
    "passkeys/public/passkey.js": "libraries/kscript-auth/client/passkey.js",
}
CATALOG = "kscript-libraries-v1.json"
EDITOR = "kscript-ide.vsix"
RIGHTS = "kscript-rights-v1.json"
# What a line of a project's kscript.json can hand to a package.
DELEGATIONS = re.compile("service|listen|write|edit|handlers")
# The signer and KScript read 16 MiB. Raise this to that only when the pinned signer
# (KSCRIPT_REGISTRY_SIGNER_TAG) and the newest released KScript both do; 0.22.1 takes 4 MiB.
MAX_CATALOG = 4 * 1024 * 1024
WARN_CATALOG = MAX_CATALOG - 256 * 1024
MAX_EDITOR = 131072


def read(path, limit):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f"Expected a nonempty regular file of at most {limit} bytes: {path}")
    return path.read_bytes()


def warn_if_large(payload):
    """A GitHub annotation, so that the limit is raised before a release stops."""
    if len(payload) > WARN_CATALOG:
        print(f"::warning::The catalogue is {len(payload)} bytes of at most {MAX_CATALOG}", file=sys.stderr)


def source(name, libraries):
    path = libraries / name
    if any((libraries / parent).is_symlink() for parent in Path(name).parents):
        raise ValueError(f"Symlink in library path: {name}")
    # Preserve line endings as well as Unicode. Locks hash the original bytes.
    return read(path, MAX_CATALOG).decode("utf-8")


def released(root):
    """One "name version digest" line for each package version that has a tag.

    `kscript lib update` moves a copy without a pin, as `kscript make app`
    leaves it, only while it holds exactly the bytes of one of these.
    """
    if not (root / ".git").exists():
        return ""

    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args])

    tags = git("for-each-ref", "--format=%(refname:strip=2)", "refs/tags/*/v*").decode().split()
    if not tags:
        return ""
    lines = set()
    with subprocess.Popen(["git", "-C", str(root), "cat-file", "--batch"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as objects:
        def blob(name):
            objects.stdin.write(name.encode() + b"\n")
            objects.stdin.flush()
            header = objects.stdout.readline().split()
            if header[-1] == b"missing":
                return None
            return objects.stdout.read(int(header[2]) + 1)[:-1]

        for tag in tags:
            slug, _, version = tag.partition("/v")
            for base in ("libraries", "providers"):
                folder = f"{tag}:{base}/kscript-{slug}"
                manifest = blob(f"{folder}/kscript.json")
                if manifest is None:
                    continue
                code = [blob(f"{folder}/{name}") for name in
                        ["src/index.kscript", *json.loads(manifest).get("parts", [])]]
                if None in code:
                    continue
                # As `lib add` pins it: the manifest, then the source and its parts.
                digests = "".join(sha256(text).hexdigest() for text in code)
                source = digests if len(code) == 1 else sha256(digests.encode()).hexdigest()
                both = sha256(manifest).hexdigest() + source
                lines.add(f"kscript/{slug} {version} {sha256(both.encode()).hexdigest()}\n")
                break
    return "".join(sorted(lines))


def package_build(folder):
    """Preserve a ready-made ZIP or bundle a package's build outputs."""
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError(f"Missing build: {folder}")
    paths = sorted(folder.rglob("*"))
    if any(p.is_symlink() or p.name.startswith(".") or "\\" in p.name for p in paths):
        raise ValueError("Unsafe build output")
    files = [p for p in paths if not p.is_dir()]
    limit = 64 * 1024 * 1024
    if not files or len(files) > 1024 or sum(p.stat().st_size for p in files) > limit:
        raise ValueError("Missing or oversized build")
    if len(files) == 1 and files[0].suffix == ".zip":
        return read(files[0], limit)
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        for path in files:
            archive.writestr(ZipInfo(path.relative_to(folder).as_posix()), read(path, limit))
    return buf.getvalue()


def compatible(slug, data, compiler):
    """Keep a package only if the bundled compiler meets its "kscript" range."""
    if "kscript" not in data:
        return True
    if compiler is None:
        raise ValueError(f"kscript/{slug} declares a compiler range. Pass --compiler")
    return satisfies(compiler, data["kscript"])


def rights(libraries, files, versions, tag):
    """The rights of the first-party packages that need one, as rights.json
    declares them, with the digest of every file that such a package consists of."""
    # An older tree declares none, and its release lists none.
    declared = json.loads(source("rights.json", libraries)) if (libraries / "rights.json").is_file() else {}
    packages = {}
    for name, wanted in declared.items():
        slug = name.removeprefix("kscript/")
        if name != f"kscript/{slug}" or not wanted or wanted != sorted(set(wanted)) \
                or not all(DELEGATIONS.fullmatch(right) for right in wanted):
            raise ValueError(f"Invalid rights of {name}")
        if slug not in versions:
            # Left out for this compiler. A name that no folder has is a mistake.
            if not (libraries / f"kscript-{slug}").is_dir() and not (libraries.parent / f"providers/kscript-{slug}").is_dir():
                raise ValueError(f"Rights of a package that does not exist: {name}")
            continue
        folder = f"kscript-{slug}"
        manifest = json.loads(files[f"{folder}/kscript.json"])
        paths = ["kscript.json", "src/index.kscript", *manifest.get("parts", [])]
        packages[name] = dict(version=versions[slug], rights=wanted, files={
            path: sha256(files[f"{folder}/{path}"].encode("utf-8")).hexdigest() for path in paths})
    return json.dumps(dict(schemaVersion=1, tag=tag, packages=packages), sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def channel(versions):
    """A hyphen inside SemVer build metadata does not indicate a prerelease."""
    if any("-" in version.partition("+")[0] for version in versions):
        return "prerelease"
    return "stable"


def build(editor, output, libraries=LIBRARIES, builds=None, tag=None, compiler=None, tested=None):
    def starter(name):
        moved = f"_starter/{name}"
        return moved if name in MOVED and (libraries / moved).is_file() else name

    files = {name: source(starter(name), libraries) for name in WEB}
    versions, needs, waiting = {}, {}, {}
    folders = packages(libraries)
    for slug, folder in list(folders.items()):
        manifest = f"{folder.name}/kscript.json"
        entry = f"{folder.name}/src/index.kscript"
        data = json.loads(source(manifest, folder.parent))
        if not compatible(slug, data, compiler):
            if slug == "ide":
                raise ValueError("kscript/ide must support the bundled compiler")
            print(f"Excluded kscript/{slug}: needs kscript {data['kscript']}", file=sys.stderr)
            waiting[f"kscript/{slug}"] = data["kscript"]
            del folders[slug]
            continue
        needs[slug] = data.get("dependencies", {})
        files[manifest] = source(manifest, folder.parent)
        versions[slug] = package_version(slug, data)
        if data["schemaVersion"] != 1 or data["exports"] != {".": "src/index.kscript"}:
            raise ValueError(f"Unsupported manifest or entry point: {manifest}")
        files[entry] = source(entry, folder.parent)
        if re.search(r'^import "\.', files[entry], re.M):
            # The compiler allows it in a path dependency only.
            raise ValueError(f"A catalogue package imports packages, not files: {entry}")
        parts = data.get("parts", [])
        if not isinstance(parts, list) or not (int("parts" in data) <= len(parts) <= 32):
            raise ValueError(f"Invalid parts in {manifest}")
        for part in parts:
            if not isinstance(part, str) or not re.fullmatch(r"src/[a-z0-9]+(?:-+[a-z0-9]+)*[.]kscript", part):
                raise ValueError(f"Invalid contract path in {manifest}")
            key = f"{folder.name}/{part}"
            if key in files:
                raise ValueError(f"Duplicate contract in {manifest}")
            files[key] = source(key, folder.parent)

    # `kscript lib add` could not install such a package.
    for slug, names in needs.items():
        for name in sorted(waiting.keys() & names):
            raise ValueError(f"kscript/{slug} needs {name}, which waits for kscript {waiting[name]}. "
                             "Give it that range too")

    # An older tree has no such example. A package this compiler cannot use
    # leaves the starter out too.
    root = libraries.parent
    if (root / ISSUES["kscript.json"]).is_file():
        wanted = json.loads(source(ISSUES["kscript.json"], root))["dependencies"]
        if all(name.removeprefix("kscript/") in versions for name in wanted):
            for name, path in ISSUES.items():
                files[f"_starter/issues/{name}"] = source(path, root)
        else:
            print("Excluded the issues starter: a package is not in this catalogue", file=sys.stderr)
    if (libraries / "_starter/auth").is_dir():
        sources = {f"_starter/auth/{name}": source(path, root) for name, path in AUTH.items()}
        wanted = set(re.findall(r'^import "kscript/([a-z-]+)"', "\n".join(sources.values()), re.M))
        if wanted <= versions.keys():
            files |= sources
        else:
            print("Excluded the sign-in pages: a package is not in this catalogue", file=sys.stderr)

    if history := released(root):
        files["released.txt"] = history

    vsix = read(editor, MAX_EDITOR)
    with ZipFile(BytesIO(vsix)) as archive:
        info = archive.getinfo("extension/package.json")
        if info.file_size > MAX_EDITOR:
            raise ValueError("Oversized editor manifest")
        metadata = json.loads(archive.read(info))
        if (metadata["publisher"], metadata["name"], metadata["version"]) != (
                "orimovo", "kscript-ide", versions["ide"]):
            raise ValueError("Editor identity or version does not match kscript/ide")

    digest = sha256(vsix).hexdigest()
    catalog = dict(schemaVersion=1, ideSha256=digest, files=files)
    if tested is not None:
        # The commit of kscript-lang that the libraries are tested with.
        if not re.fullmatch(r"[0-9a-f]{40}", tested):
            raise ValueError("Expected the full commit of the tested compiler")
        catalog["testedCompiler"] = tested
    assets = {}
    if builds is not None:
        if not tag or not re.fullmatch(r"catalog/[1-9][0-9]*[.][1-9][0-9]*", tag):
            raise ValueError("Invalid catalogue release tag")
        catalog["artifacts"] = {}
        for slug, version in versions.items():
            if slug == "ide" or not (folders[slug] / "ci/build.sh").is_file():
                continue
            name = f"library-{slug}.zip"
            data = package_build(builds / f"library-{slug}")
            assets[name] = data
            catalog["artifacts"][slug] = dict(name=name, version=version, tag=tag,
                                               size=len(data), sha256=sha256(data).hexdigest())
    payload = json.dumps(catalog, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    if len(payload) >= MAX_CATALOG:
        raise ValueError("Catalogue must be smaller than 4 MiB")
    warn_if_large(payload)
    checksums = f"{sha256(payload).hexdigest()}  {CATALOG}\n{digest}  {EDITOR}\n"
    # A release has a tag, and its rights are of that release alone.
    if tag:
        assets[RIGHTS] = rights(libraries, files, versions, tag)
    output.mkdir(parents=True)
    for name, data in assets.items():
        (output / name).write_bytes(data)
        checksums += f"{sha256(data).hexdigest()}  {name}\n"
    (output / CATALOG).write_bytes(payload)
    (output / EDITOR).write_bytes(vsix)
    (output / "SHA256SUMS").write_bytes(checksums.encode("ascii"))
    return channel(versions.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editor", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--builds", type=Path)
    parser.add_argument("--tag")
    parser.add_argument("--compiler", help="KScript version the catalogue ships with")
    parser.add_argument("--tested-compiler", help="Full kscript-lang commit that this run tests with")
    args = parser.parse_args()
    print(build(args.editor, args.output, builds=args.builds, tag=args.tag, compiler=args.compiler,
                tested=args.tested_compiler))
