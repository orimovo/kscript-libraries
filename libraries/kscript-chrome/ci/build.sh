#!/usr/bin/env bash
set -euo pipefail
node ci/test.cjs
python3 -B - <<'PY'
import json
import os
from pathlib import Path
from zipfile import ZipFile, ZipInfo

root = Path("extension")
manifest = json.loads((root / "manifest.json").read_text())
assert manifest["version"] == os.environ["KSCRIPT_VERSION"]
scripts = manifest["content_scripts"][0]
with ZipFile(Path(os.environ["KSCRIPT_OUTPUT_DIR"]) / "kscript-chrome.zip", "w") as archive:
    for name in ["manifest.json", "syntax.json", manifest["background"]["service_worker"], *scripts["js"], *scripts["css"]]:
        archive.writestr(ZipInfo(name), (root / name).read_bytes())
PY
