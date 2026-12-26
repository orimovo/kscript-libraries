"""Hashes and sealed values on the locked VM and standalone."""

import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
SCRIPT = Path(__file__).with_suffix(".test.kscript").read_text(encoding="utf-8")


def quoted(pem):
    """A PEM as a settings file holds it, on one line."""
    return "'" + pem.strip().replace("\n", "\\n") + "'"


def check(kscript, service, root):
    app = root / "app"
    app.mkdir()
    provider = root / "provider"
    provider.mkdir(mode=0o700)
    binary = Path(shutil.copy2(service, provider / service.name))
    config = provider / "kscript-services.json"
    config.write_text('{"crypto":true}', encoding="utf-8")
    config.chmod(0o600)
    for name in ("service", "crypto"):
        shutil.copytree(LIBRARIES / ("kscript-" + name), app / ("kscript-" + name))
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": {
        "kscript/service": {"path": "kscript-service"},
        "kscript/crypto": {"path": "kscript-crypto", "service": True}}}), encoding="utf-8")
    source = app / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_ENV="prod", KSCRIPT_HOME=str(root / "config"))

    def run(*args):
        proc = subprocess.run(args, cwd=app, capture_output=True, env=env, timeout=120)
        assert proc.returncode == 0, proc
        return proc.stdout.decode()

    def script(text):
        source.write_text(text, encoding="utf-8", newline="\n")
        run(kscript, "lock", source.name)
        result = run(kscript, "run", source.name, "--service", binary, "--locked")
        return json.loads(result)["result"]["output"]

    assert script(SCRIPT) == "crypto passed"
    executable = app / ("crypto.exe" if os.name == "nt" else "crypto")
    run(kscript, "build", source.name, "--out", executable, "--locked")
    assert run(executable, "--service", binary) == "crypto passed\n"

    # An error that nobody catches shows no key and no sealed value.
    marker = "SYNTHETICKEYMATERIAL"
    held = base64.urlsafe_b64encode(marker.encode().ljust(32, b"A")).decode().rstrip("=")
    for call in (f'crypto.decrypt("{held}", "v1.AAAA")',
                 f'crypto.decrypt(["{held}", "{marker}"], "v1.AAAA")',
                 f'crypto.encrypt("{marker}", "text")'):
        source.write_text(f'import "kscript/crypto" as crypto\necho {call}\n', encoding="utf-8")
        run(kscript, "lock", source.name)
        proc = subprocess.run([kscript, "run", source.name, "--service", binary, "--locked"],
                              cwd=app, capture_output=True, env=env, timeout=120)
        said = proc.stdout + proc.stderr
        assert proc.returncode != 0 and marker.encode() not in said and held.encode() not in said, proc


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("service", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check(options.kscript.resolve(), options.service.resolve(), Path(tmp).resolve())
    print("Hashes and sealed values passed on locked VM and standalone.")
