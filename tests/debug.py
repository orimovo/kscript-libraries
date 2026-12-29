"""Exercise the checked KScript DAP handler on both language backends."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-debug"
PROBE = '''import "kscript/debug" as dap
let init = dap.reply(1, 7, "initialize", null, null)
assert(init.success and init.type == "response" and init.request_seq == 7)
assert(init.body.supportsConfigurationDoneRequest)
let bad = dap.reply(2, 8, "launch", null, "KS_INPUT")
assert(not bad.success and bad.message == "KS_INPUT")
let stop = dap.reply(3, null, "stopped", "breakpoint", null)
assert(stop.type == "event" and stop.event == "stopped")
assert(stop.body.reason == "breakpoint" and stop.body.threadId == 1)
let scopes = dap.reply(4, 9, "scopes", 41, null)
assert(scopes.body.scopes[0].variablesReference == 41)
let text = '"); assert(false); // {secret}'
let out = dap.reply(5, null, "output", {category: "stdout", text: text}, null)
assert(out.body.output == text)
assert(dap.reply(6, null, "exited", 3, null).body.exitCode == 3)
echo "ok"
'''


def check(cli, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"))
    env.pop("KSCRIPT_ENV", None)
    package = shutil.copytree(PACKAGE, root / "debug")
    (root / "kscript.json").write_text(json.dumps({
        "schemaVersion": 1,
        "devDependencies": {"kscript/debug": {"path": "debug"}},
    }), encoding="utf-8")
    script = root / "probe.test.kscript"
    script.write_text(PROBE, encoding="utf-8")

    def invoke(*args, error=None):
        proc = subprocess.run([cli, *args], cwd=root, env=env, timeout=120, capture_output=True)
        # A newer `check` ends with 1 for mistakes, where it ended with 3.
        refused = (1, 3) if args[0] == "check" else (3,)
        assert proc.returncode in (refused if error else (0,)), (args, proc)
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (args, doc)
        else:
            return doc["result"]

    invoke("lock", script, "--env", "dev")
    flags = ["--env", "dev", "--locked"]
    assert invoke("run", script, *flags)["output"] == "ok"
    invoke("run", script, "--env", "prod", error="KS_IMPORT")
    exe = root / ("probe.exe" if os.name == "nt" else "probe")
    invoke("build", script, "--out", exe, *flags)
    native = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=10, check=True)
    assert native.stdout.strip() == b"ok", native
    script.write_text(PROBE.replace("dap.reply(1,", 'dap.reply("invalid",'), encoding="utf-8")
    invoke("run", script, *flags, error="KS_TYPE")
    script.write_text(PROBE, encoding="utf-8")
    source = package / "src" / "index.kscript"
    source.write_text(source.read_text(encoding="utf-8") + "\n// changed\n", encoding="utf-8")
    invoke("run", script, *flags, error="KS_LOCK_DRIFT")
    manifest = package / "kscript.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["capabilities"] = ["file.read"]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    invoke("lock", script, "--env", "dev", error="KS_MANIFEST")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="kscript-debug-") as directory:
        check(args.cli.resolve(strict=True), Path(directory))
    print("KScript debugger library checks passed")
