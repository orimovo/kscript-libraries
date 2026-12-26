"""Run nested text fixtures against local package sources, offline."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

package = Path(__file__).resolve().parents[1]
cli = Path(sys.argv[1]).resolve()
for fixture in ("convert", "decode-limit"):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        dependencies = {}
        for name in ("csv", "convert"):
            source = package.parent / f"kscript-{name}"
            shutil.copytree(source, root / source.name)
            dependencies[f"kscript/{name}"] = {"path": source.name}
        (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}))
        shutil.copy(package.parents[1] / f"tests/fixtures/convert/{fixture}.test.kscript", root / "main.test.kscript")
        for command in ([cli, "lock", "main.test.kscript"], [cli, "run", "main.test.kscript", "--locked"],
                        [cli, "build", "main.test.kscript", "--out", "convert", "--locked"], [root / "convert"]):
            subprocess.run(command, cwd=root, timeout=180, check=True)
