"""Name the programs that `kscript` starts or packs in a finished catalogue.

    python3 -B tools/programs.py CATALOGUE_FOLDER PROGRAM_FOLDER --tag catalog/RUN.ATTEMPT

A command gets such a program from the release of that tag and starts it only
with this digest, so the signature of the catalogue covers it. The programs
stay where they are. Nothing is started here."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from catalog import CATALOG, MAX_CATALOG, read, warn_if_large

NAMES = ("desktop", "services")
SYSTEMS = tuple(f"{system}-{chip}" for system in ("linux", "macos", "windows") for chip in ("arm64", "x64"))
LIMIT = 64 * 1024 * 1024
# How a program of each system begins. A swapped file is refused here, and not
# on the computer of a person.
HEAD = {"linux": b"\x7fELF", "macos": b"\xcf\xfa\xed\xfe", "windows": b"MZ"}


def entry(folder, name, system, tag):
    file = f"kscript-{name}-{system}" + (".exe" if system.startswith("windows") else "")
    data = read(folder / file, LIMIT)
    if not data.startswith(HEAD[system.partition("-")[0]]):
        raise ValueError(f"Not a program for {system}: {file}")
    return dict(name=file, tag=tag, size=len(data), sha256=sha256(data).hexdigest())


def add(folder, native, tag):
    if not re.fullmatch(r"catalog/[1-9][0-9]*[.][1-9][0-9]*", tag):
        raise ValueError("Invalid catalogue release tag")
    path, sums = folder / CATALOG, folder / "SHA256SUMS"
    data = read(path, MAX_CATALOG)
    lines = read(sums, 65536).decode("ascii").splitlines()
    old = f"{sha256(data).hexdigest()}  {CATALOG}"
    if lines.count(old) != 1:
        raise ValueError("SHA256SUMS does not name this catalogue")
    catalog = json.loads(data)
    if catalog["schemaVersion"] != 1 or "programs" in catalog:
        raise ValueError("Expected a catalogue without programs")
    catalog["programs"] = {name: {system: entry(native, name, system, tag) for system in SYSTEMS} for name in NAMES}
    payload = json.dumps(catalog, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(payload) >= MAX_CATALOG:
        raise ValueError("Catalogue must be smaller than 4 MiB")
    warn_if_large(payload)
    lines[lines.index(old)] = f"{sha256(payload).hexdigest()}  {CATALOG}"
    path.write_bytes(payload)
    sums.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("catalogue", type=Path)
    parser.add_argument("programs", type=Path)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    add(args.catalogue, args.programs, args.tag)
