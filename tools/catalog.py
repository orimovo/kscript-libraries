"""Assemble the offline library catalogue and report its release channel."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import re
from pathlib import Path
from zipfile import ZipFile

from releases import package_version


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
WEB = ("kscript.json", "kscript.lock", "web.kscript",
       "_components/home.kscript", "_components/hello-card.kscript")
CATALOG = "kscript-libraries-v1.json"
EDITOR = "kscript-ide.vsix"
MAX_CATALOG = 4 * 1024 * 1024
MAX_EDITOR = 131072


def read(path, limit):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f"Expected a nonempty regular file of at most {limit} bytes: {path}")
    return path.read_bytes()


def source(name, libraries):
    path = libraries / name
    if any((libraries / parent).is_symlink() for parent in Path(name).parents):
        raise ValueError(f"Symlink in library path: {name}")
    # Preserve line endings as well as Unicode. Locks hash the original bytes.
    return read(path, MAX_CATALOG).decode("utf-8")


def build(editor, output, libraries=LIBRARIES):
    files = {name: source(name, libraries) for name in WEB}
    versions = {}
    for folder in sorted(libraries.glob("kscript-*")):
        slug = folder.name.removeprefix("kscript-")
        manifest = f"{folder.name}/kscript.json"
        entry = f"{folder.name}/src/index.kscript"
        files[manifest] = source(manifest, libraries)
        data = json.loads(files[manifest])
        versions[slug] = package_version(slug, data)
        if data["schemaVersion"] != 1 or data["exports"] != {".": "src/index.kscript"}:
            raise ValueError(f"Unsupported manifest or entry point: {manifest}")
        files[entry] = source(entry, libraries)
        parts = data.get("parts", [])
        if not isinstance(parts, list) or not (int("parts" in data) <= len(parts) <= 32):
            raise ValueError(f"Invalid parts in {manifest}")
        for part in parts:
            if not isinstance(part, str) or not re.fullmatch(r"src/[a-z0-9]+(?:-+[a-z0-9]+)*[.]kscript", part):
                raise ValueError(f"Invalid contract path in {manifest}")
            key = f"{folder.name}/{part}"
            if key in files:
                raise ValueError(f"Duplicate contract in {manifest}")
            files[key] = source(key, libraries)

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
    payload = json.dumps(catalog, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    if len(payload) >= MAX_CATALOG:
        raise ValueError("Catalogue must be smaller than 4 MiB")
    checksums = f"{sha256(payload).hexdigest()}  {CATALOG}\n{digest}  {EDITOR}\n"
    output.mkdir(parents=True)
    (output / CATALOG).write_bytes(payload)
    (output / EDITOR).write_bytes(vsix)
    (output / "SHA256SUMS").write_bytes(checksums.encode("ascii"))
    # A hyphen inside SemVer build metadata does not indicate a prerelease.
    if any("-" in version.partition("+")[0] for version in versions.values()):
        return "prerelease"
    return "stable"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editor", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.editor, args.output))
