"""Write the lists of a catalogue release, from those of the last signed one.

    publish.py FOLDER --output LISTS --public-key HEX --range '>=X' [--dry-run]

It runs without any key, in a job of its own. The publishing job signs what
`sign.tsv` names with the pinned signer, which works each digest out again,
and publishes the releases: see the steps of `publish` in libraries.yml.
"""
import argparse
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unicodedata
from zipfile import ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CATALOG = "kscript-libraries-v1.json"
INDEX = "kscript-registry-v1.json"
SIGNATURE = "kscript-registry-v1.sig"
PACKAGES = "kscript-packages-v1.json"
WITHDRAWN = "kscript-withdrawn-v1.json"
RIGHTS = "kscript-rights-v2.json"
BUNDLE = "kscript-bundle-v1.zip"
LISTS = (PACKAGES, WITHDRAWN, RIGHTS, BUNDLE)
# What readers hold to, which is tighter than what the signer takes.
LIMITS = {PACKAGES: 3 << 20, WITHDRAWN: 256 << 10, RIGHTS: 256 << 10}
# Listed rights hold per version (decided 30 December 2026): a version keeps the
# rights it was published with. False would list the newest of each only.
EVERY_VERSION = True
RANGE = re.compile(r">=?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
TAG = re.compile(r"catalog/([1-9][0-9]*)\.([1-9][0-9]*)")
DIGEST = re.compile(r"[0-9a-f]{64}")
# What every released KScript takes. An entry is never rewritten once it is out,
# so anything else is refused before it gets there.
RIGHT_NAMES = ("edit", "handlers", "listen", "service", "write")
REASON_BYTES = 500
# Control, format and line characters, and halves of a surrogate pair.
UNREADABLE = ("Cc", "Cf", "Cs", "Zl", "Zp")
# The DER prefix of an Ed25519 public key, before its 32 bytes.
ED25519_DER = bytes.fromhex("302a300506032b6570032100")


class Stop(Exception):
    """Nothing more is published."""


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def number(tag):
    return tuple(map(int, TAG.fullmatch(tag).groups()))


def version_order(version):
    """Sorts versions as SemVer does: 1.9.0, 1.10.0-rc.2, 1.10.0."""
    core, _, early = version.partition("+")[0].partition("-")
    parts = tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in early.split(".")) if early else ()
    return tuple(map(int, core.split("."))), not early, parts


class GitHub:
    """What is read of this repository's releases. Nothing here writes."""

    def __init__(self, repository):
        self.repository = repository

    def gh(self, *args):
        done = subprocess.run(["gh", *args], capture_output=True, timeout=300)
        if done.returncode:
            raise Stop(f"gh {args[0]} {args[1]} failed: {done.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return done.stdout

    def releases(self):
        """The asset names of each published release, by its tag."""
        said = self.gh("api", "--paginate", f"repos/{self.repository}/releases?per_page=100", "--jq",
                       ".[] | select(.draft == false) | [.tag_name] + [.assets[].name] | @tsv").decode()
        return {tag: assets for tag, *assets in (line.split("\t") for line in said.splitlines())}

    def download(self, tag, asset):
        """By the public address, which is what readers use and costs no API call."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "asset"
            done = subprocess.run(["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--retry", "3",
                                   "--max-time", "120", "--max-filesize", str(32 << 20), "-o", path,
                                   f"https://github.com/{self.repository}/releases/download/{tag}/{asset}"],
                                  capture_output=True, timeout=300)
            if done.returncode:
                raise Stop(f"Cannot get {asset} of {tag}: {done.stderr.decode('utf-8', 'replace').strip()[:200]}")
            return path.read_bytes()


def signed_by(index, signature, key):
    """Whether the publisher signed these bytes. OpenSSL 3 checks it."""
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        for name, data in (("key", ED25519_DER + bytes.fromhex(key)), ("index", index), ("signature", signature)):
            (folder / name).write_bytes(data)
        done = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-keyform", "DER", "-inkey",
                               folder / "key", "-rawin", "-in", folder / "index", "-sigfile", folder / "signature"],
                              capture_output=True, timeout=60)
    return done.returncode == 0


def last_signed(github, releases, key, replaced):
    """The lists of the last signed catalogue release, by name, and the newest
    release that there was: its tag and the SHA-256 of its index, or two empty
    texts before the first. The job publishes only while that one is the newest.

    After a key replacement, a reviewed file names the last trusted index and the
    old key: the lists are taken from exactly that one."""
    published = sorted((tag for tag in releases if TAG.fullmatch(tag)), key=number)
    if not published:
        if replaced:
            raise Stop("registry/replaced-key.json names a release, and there is none")
        return {}, ("", "")
    newest = published[-1]
    index, signature = github.download(newest, INDEX), github.download(newest, SIGNATURE)
    base = newest, sha256(index).hexdigest()
    tag = newest
    if replaced:
        # Only while the newest release is one that the old key signed.
        if signed_by(index, signature, key):
            raise Stop(f"{newest} is signed with the current key: remove registry/replaced-key.json")
        tag, key = replaced["tag"], replaced["publicKey"]
        if not TAG.fullmatch(tag) or not DIGEST.fullmatch(replaced["sha256"]):
            raise Stop("registry/replaced-key.json is not valid")
        index, signature = github.download(tag, INDEX), github.download(tag, SIGNATURE)
        if sha256(index).hexdigest() != replaced["sha256"]:
            raise Stop(f"The index of {tag} is not the one that registry/replaced-key.json names")
    if not signed_by(index, signature, key):
        raise Stop(f"The index of {tag} is not signed with the publisher key. After a key replacement, "
                   "name it in registry/replaced-key.json")
    data = json.loads(index)
    if data["tag"] != tag:
        raise Stop(f"The index of {tag} names another release")
    # Nothing starts empty again once a release had the lists.
    had = [other for other in published if number(other) <= number(tag) and set(LISTS) & set(releases[other])]
    if had and not set(LISTS) <= set(data["sha256"]):
        raise Stop(f"{had[-1]} has lists, and the index of {tag} does not name them all")
    lists = {}
    for name in LISTS:
        if name in data["sha256"]:
            content = github.download(tag, name)
            if sha256(content).hexdigest() != data["sha256"][name]:
                raise Stop(f"{name} of {tag} does not match its signed index")
            lists[name] = content
    # A list that this program does not write would be lost.
    later = [name for name in data["sha256"]
             if re.fullmatch(r"kscript-[a-z0-9-]+-v[0-9]+\.(json|zip)", name)
             and name not in (CATALOG, "kscript-rights-v1.json", *LISTS)
             and not re.match(r"kscript-(services|registry|desktop)-", name)]
    if later:
        raise Stop(f"{tag} has lists that this run does not write: {', '.join(later)}")
    return lists, base


def library(files, folder, root):
    """What the lists say of one library of the catalogue."""
    manifest = json.loads(files[f"{folder}/kscript.json"])
    needs = {name: {} for name, spec in manifest.get("dependencies", {}).items()
             if isinstance(spec, dict) and spec.get("shared")}
    readme = root / "libraries" / folder / "README.md"
    if not readme.is_file():
        readme = root / "providers" / folder / "README.md"
    lines = readme.read_text(encoding="utf-8").splitlines() if readme.is_file() else []
    said = next((line.strip() for line in lines if line.strip() and not line.startswith(("#", "`", "|", "[", "!"))), "")
    # The first sentence, with the text of each link alone.
    said = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", said).split(". ")[0].rstrip(".")
    entry = dict(description=f"{said[:199]}." if said else "", needs=needs)
    if "kscript" in manifest:
        entry["kscript"] = manifest["kscript"]
    return manifest["name"], manifest["version"], entry


def quote(text):
    """One text as a package writes it: UTF-8, with these escapes and no others."""
    short = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}
    return '"' + "".join(short.get(c, f"\\u{ord(c):04x}" if c < " " else c) for c in text) + '"'


def package_bytes(catalogue, folder, name, version):
    """The files of a version and the package that holds them."""
    manifest = json.loads(catalogue[f"{folder}/kscript.json"])
    paths = sorted(["kscript.json", "src/index.kscript", *manifest.get("parts", [])], key=str.encode)
    texts = {path: catalogue[f"{folder}/{path}"] for path in paths}
    body = ",".join(f"{quote(path)}:{quote(texts[path])}" for path in paths)
    return texts, f'{{"files":{{{body}}},"format":1,"name":{quote(name)},"version":{quote(version)}}}'.encode()


def sealed(catalogue, folder, name, version):
    """The digest, size and file hash of a version, without any key.

    The signer works them out again from the catalogue, and the job compares."""
    texts, package = package_bytes(catalogue, folder, name, version)
    listed = "".join(f"{sha256(texts[p].encode()).hexdigest()}  {len(texts[p].encode())}  {p}\n" for p in texts)
    return dict(digest="k1:" + sha256(listed.encode()).hexdigest(),
                size=sum(len(text.encode()) for text in texts.values()), file=sha256(package).hexdigest())


def bundle_plan(packages, withdrawn, current, previous):
    """The newest version of every package: those to sign now, and the signed
    files of the last bundle for packages that this catalogue no longer holds."""
    held = {}
    if previous:
        with ZipFile(io.BytesIO(previous)) as archive:
            held = {entry: archive.read(entry) for entry in archive.namelist()
                    if re.fullmatch(r"kscript-[a-z0-9-]+-[0-9a-z.-]+[.]kspkg", entry)}
    gone = {(item["name"], item["version"]) for item in withdrawn}
    extra = {}
    for name, versions in packages.items():
        if current.get(name) in versions and (name, current[name]) not in gone:
            continue
        for version in sorted(versions, key=version_order, reverse=True):
            entry = f"{name.replace('/', '-')}-{version}.kspkg"
            if (name, version) not in gone and entry in held:
                extra[entry] = held[entry]
                break
    return extra


def rights_list(previous, declared, packages, withdrawn, new):
    """The rights of each version: those it was published with, or none for good.

    Only the versions in `new` are given any, so that a right that is declared
    later does not reach a version that is out already."""
    old = json.loads(previous)["packages"] if previous else {}
    result = {name: dict(versions) for name, versions in old.items()}
    for name, version in new:
        result.setdefault(name, {}).setdefault(
            version, dict(digest=packages[name][version]["digest"], rights=declared.get(name, [])))
    for item in withdrawn:
        result.setdefault(item["name"], {})[item["version"]] = dict(
            digest=item["digest"], rights=[], reason=item["reason"])
    if not EVERY_VERSION:
        for name, versions in result.items():
            newest = sorted(packages.get(name, {}), key=version_order)[-1:]
            result[name] = {v: e for v, e in versions.items() if v in newest or "reason" in e}
    check_rights(old, result, withdrawn)
    return result


def check_rights(old, new, withdrawn):
    """A version that lost its rights for a reason never gets one again, and stays."""
    gone = {item["digest"] for item in withdrawn}
    for name, versions in old.items():
        for version, entry in versions.items():
            if "reason" not in entry:
                continue
            held = new.get(name, {}).get(version)
            if held is None or held["rights"] or "reason" not in held or held["digest"] != entry["digest"]:
                raise Stop(f"{name} {version} lost its rights for good, and the new list gives them back or drops it")
    for name, versions in new.items():
        for version, entry in versions.items():
            if entry["digest"] in gone and entry["rights"]:
                raise Stop(f"{name} {version} is withdrawn and cannot have rights")


def readable(reason):
    """One line of at most 500 bytes of UTF-8 that shows as it is written."""
    return (isinstance(reason, str) and bool(reason.strip())
            and not any(unicodedata.category(c) in UNREADABLE for c in reason)
            and len(reason.encode("utf-8")) <= REASON_BYTES)


def asked_withdrawals(root=ROOT):
    """libraries/withdrawn.json, or none."""
    path = root / "libraries/withdrawn.json"
    asked = json.loads(path.read_bytes()) if path.is_file() else []
    if not isinstance(asked, list):
        raise Stop("libraries/withdrawn.json is not a list")
    for item in asked:
        if not (isinstance(item, dict) and set(item) == {"name", "version", "reason"}
                and isinstance(item["name"], str) and isinstance(item["version"], str)):
            raise Stop("libraries/withdrawn.json: each entry has a name, a version and a reason")
        if not readable(item["reason"]):
            raise Stop(f"The reason for {item['name']} {item['version']} has to be one line of at most "
                       f"{REASON_BYTES} bytes, with no control, direction or invisible characters")
    return asked


def declared_rights(root=ROOT):
    """libraries/rights.json, or none."""
    path = root / "libraries/rights.json"
    declared = json.loads(path.read_bytes()) if path.is_file() else {}
    for name, wanted in declared.items():
        if not (isinstance(wanted, list) and all(right in RIGHT_NAMES for right in wanted)
                and len(set(wanted)) == len(wanted)):
            raise Stop(f"libraries/rights.json: {name} can have {', '.join(RIGHT_NAMES)}, each once")
    return declared


def withdrawals(previous, asked, packages):
    """Every entry of the last list, and each new one that this tree asks for."""
    result = json.loads(previous)["withdrawn"] if previous else []
    known = {(item["name"], item["version"]) for item in result}
    for item in asked:
        key = item["name"], item["version"]
        if key in known:
            continue
        if not item.get("reason") or key[1] not in packages.get(key[0], {}):
            raise Stop(f"Cannot withdraw {key[0]} {key[1]}: it needs a reason and a published version")
        result.append(dict(name=key[0], version=key[1], reason=item["reason"],
                           digest=packages[key[0]][key[1]]["digest"]))
        known.add(key)
    return result


def lists(github, key, folder, out, kscript, root=ROOT, carry=False):
    """Writes the lists of the catalogue in `folder`, and what the job has to sign."""
    replaced_file = root / "registry/replaced-key.json"
    replaced = json.loads(replaced_file.read_bytes()) if replaced_file.is_file() else None
    releases = github.releases()
    previous, base = last_signed(github, releases, key, replaced)
    out.mkdir(parents=True)
    (out / "base.tsv").write_text("\t".join(base) + "\n")
    if carry:
        # A maintenance release changes no library: it keeps what stands.
        for name, content in previous.items():
            (out / name).write_bytes(content)
        (out / "sign.tsv").write_text("")
        return
    if not RANGE.fullmatch(kscript):
        raise Stop(f"Not a KScript range: {kscript!r}")
    files = json.loads((folder / CATALOG).read_bytes())["files"]
    old = json.loads(previous[PACKAGES])["packages"] if PACKAGES in previous else {}
    packages = {name: dict(versions) for name, versions in old.items()}
    current, rows, new = {}, [], []
    for key_ in sorted(files):
        if not (key_.startswith("kscript-") and key_.endswith("/kscript.json")):
            continue
        place = key_.removesuffix("/kscript.json")
        name, version, entry = library(files, place, root)
        values = sealed(files, place, name, version)
        listed = old.get(name, {}).get(version)
        if listed and any(listed[part] != values[part] for part in values):
            raise Stop(f"{name} {version} is published with other files. Bump its version")
        if replaced and not listed and f"pkg/{name.replace('/', '-')}/{version}" in releases:
            print(f"::warning::{name} {version} was published after the trusted index and is not listed. "
                  "Release a checked one under a new version.")
            continue
        packages.setdefault(name, {})[version] = entry | values
        current[name] = version
        if not listed:
            new.append((name, version))
        # The last column says that the trusted list names it: a published file is
        # then taken also with the signature of a key that was replaced.
        rows.append(f"{name}\t{version}\t{values['digest']}\t{values['size']}\t{values['file']}\t"
                    f"{'listed' if listed else 'new'}\n")
    withdrawn = withdrawals(previous.get(WITHDRAWN), asked_withdrawals(root), packages)
    declared = declared_rights(root)
    written = {
        PACKAGES: encode(dict(schemaVersion=1, kscript=kscript, packages=packages)),
        WITHDRAWN: encode(dict(schemaVersion=1, withdrawn=withdrawn)),
        RIGHTS: encode(dict(schemaVersion=1, packages=rights_list(
            previous.get(RIGHTS), declared, packages, withdrawn, new))),
    }
    for name, content in written.items():
        if len(content) > LIMITS[name]:
            raise Stop(f"{name} is {len(content)} bytes, and readers take {LIMITS[name]}")
        (out / name).write_bytes(content)
    missing = sorted(set(previous) - set(written) - {BUNDLE})
    if missing:
        raise Stop(f"The last release had {', '.join(missing)}, and this one has not")
    gone = {(item["name"], item["version"]) for item in withdrawn}
    (out / "sign.tsv").write_text("".join(rows))
    bundled = [row for row in rows if tuple(row.split("\t")[:2]) not in gone]
    (out / "bundle.tsv").write_text("".join(bundled))
    # A key that was replaced signed the last bundle: nothing is taken from it.
    for entry, content in bundle_plan(packages, withdrawn, current, None if replaced else previous.get(BUNDLE)).items():
        (out / entry).write_bytes(content)


def plan(files, releases, folder, out, pace=8):
    """What the publishing job would do, for a person to read before it does."""
    rows = [line.split("\t") for line in (out / "sign.tsv").read_text().splitlines()]
    new = [row for row in rows if f"pkg/{row[0].replace('/', '-')}/{row[1]}" not in releases]
    places = {json.loads(files[key])["name"]: key.removesuffix("/kscript.json")
              for key in files if key.startswith("kscript-") and key.endswith("/kscript.json")}
    # The bundle as the job zips it, with a signature line of the right length.
    buffer = io.BytesIO()
    bundled = [line.split("\t") for line in (out / "bundle.tsv").read_text().splitlines()]
    with ZipFile(buffer, "w", ZIP_STORED) as archive:
        for name, version, *_ in bundled:
            body = package_bytes(files, places[name], name, version)[1]
            signature = sha256(body).hexdigest() * 2
            archive.writestr(f"{name.replace('/', '-')}-{version}.kspkg",
                             f"kscript-package-v1 {signature}\n".encode() + body)
    # One page of releases for each hundred, and for each new release the
    # listing of its upload: create, upload, publish. Downloads are not counted:
    # they do not use the API.
    pages = len(releases) // 100 + 1
    calls = pages + 3 * len(new)
    lines = ["### Publishing, dry run", "",
             f"{len(new)} package releases to create, {len(rows) - len(new)} there already.",
             f"About {calls} API calls and {len(new) * (pace + 3) // 60 + 1} minutes.", "",
             "| File | Bytes | Readers take |", "| --- | ---: | ---: |"]
    lines += [f"| {name} | {(out / name).stat().st_size:,} | {LIMITS[name]:,} |" for name in (PACKAGES, WITHDRAWN, RIGHTS)]
    lines += [f"| {BUNDLE}, about | {len(buffer.getvalue()):,} | {32 << 20:,} |", "",
              "A run that breaks off leaves the package releases that it published, which nothing lists yet, "
              "and at most one draft. No catalogue release and no newest file change. The next run keeps what "
              "is published, deletes the draft and completes the rest."]
    if new:
        lines += ["", "| New release | Bytes of files |", "| --- | ---: |"]
        lines += [f"| pkg/{row[0].replace('/', '-')}/{row[1]} | {int(row[3]):,} |" for row in new]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="the catalogue release")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--public-key", required=True)
    parser.add_argument("--range", default="")
    parser.add_argument("--carry", action="store_true", help="keep the last lists: a maintenance release")
    parser.add_argument("--dry-run", action="store_true", help="also say what the job would publish")
    args = parser.parse_args(argv)
    try:
        github = GitHub(os.environ["GITHUB_REPOSITORY"])
        lists(github, args.public_key, args.folder, args.output, args.range, carry=args.carry)
        if args.dry_run and not args.carry:
            files = json.loads((args.folder / CATALOG).read_bytes())["files"]
            said = plan(files, set(github.releases()), args.folder, args.output)
            print(said)
            if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
                with open(summary, "a", encoding="utf-8") as file:
                    file.write(said)
    except (Stop, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"::error::{error}")


if __name__ == "__main__":
    main()
