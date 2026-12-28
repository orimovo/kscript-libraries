"""Run with python3 -B tests/alert.py /path/to/kscript. The client is faked, so nothing is sent."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
cli = Path(sys.argv[1]).resolve()
names = ("alert", "client", "http", "io", "service")
with tempfile.TemporaryDirectory() as folder:
    work = Path(folder)
    for name in names:
        shutil.copytree(root / f"libraries/kscript-{name}", work / f"kscript-{name}")
    dependencies = {f"kscript/{name}": {"path": f"kscript-{name}"} for name in names}
    for name in ("alert", "client"):
        dependencies[f"kscript/{name}"]["service"] = True
    (work / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dependencies}))
    shutil.copy(root / "tests/alert.test.kscript", work / "alert.test.kscript")
    for command in ([cli, "lock", "alert.test.kscript"], [cli, "test", "alert.test.kscript"]):
        subprocess.run(command, cwd=work, timeout=180, check=True)
print("Errors and log lines went to the faked web address and Sentry.")
