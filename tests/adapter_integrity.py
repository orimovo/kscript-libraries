"""Check the installer contract against the staged catalogue and editor."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def verify(cli, catalogue):
    with tempfile.TemporaryDirectory() as root:
        directory = Path(root)
        binary = shutil.copy2(cli, directory / cli.name)
        shutil.copyfile(catalogue.with_name("kscript-ide.vsix"), directory / "kscript-ide.vsix")
        target = directory / "kscript-libraries-v1.json"

        def check(data, accepted):
            target.write_text(json.dumps(data), encoding="utf-8")
            run = subprocess.run([binary, "--verify-libraries"], cwd=directory, capture_output=True, timeout=15)
            assert (run.returncode == 0) == accepted, (run.returncode, run.stdout, run.stderr)
            if not accepted:
                assert b"KS_CATALOG" in run.stdout + run.stderr

        data = json.loads(catalogue.read_bytes())
        check(data, True)
        for adapter in ["service", "http"]:
            for part in (["types", "index", "status"] if adapter == "http" else ["types", "index"]):
                key = f"kscript-{adapter}/src/{part}.kscript"
                original = data["files"].pop(key)
                check(data, False)
                data["files"][key] = original + "\n"
                check(data, False)
                data["files"][key] = original
        print("Verified the preview catalogue and rejected ten missing or altered adapter files")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
