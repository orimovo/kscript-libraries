#!/usr/bin/env bash
set -euo pipefail

# VS Code packages must be reproducible on the pinned release builder.
archive="$KSCRIPT_OUTPUT_DIR/kscript-ide.vsix"
python3 -B build.py --output "$archive"
python3 -B build.py --output "$TMPDIR/second.vsix"
cmp "$archive" "$TMPDIR/second.vsix"
unzip -tq "$archive"
sha256sum "$archive"
