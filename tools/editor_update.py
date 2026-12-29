"""Assemble a stable editor update while other libraries are in preview."""
import argparse
from pathlib import Path
import shutil
import tempfile

import catalog


def build(base, editor, output, tag=None):
    current = catalog.LIBRARIES
    with tempfile.TemporaryDirectory() as temp:
        stable = Path(temp) / "libraries"
        shutil.copytree(base, stable, symlinks=True)
        providers = base.parent / "providers"
        if providers.is_symlink():
            raise ValueError("Linked provider tree")
        if providers.is_dir():
            shutil.copytree(providers, stable.parent / "providers", symlinks=True)
        for package in ("kscript-ide", "kscript-lsp"):
            shutil.rmtree(stable / package)
            shutil.copytree(current / package, stable / package, symlinks=True)
        if catalog.build(editor, output, stable, tag=tag) != "stable":
            raise ValueError("The editor update must contain only stable versions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("--editor", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tag")
    args = parser.parse_args()
    build(args.base, args.editor, args.output, args.tag)
