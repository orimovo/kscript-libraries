"""Check the locked deployment example without running Docker."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


EXAMPLE = Path(__file__).resolve().parent
LIBRARIES = EXAMPLE.parents[1] / "libraries"
sys.path.insert(0, str(EXAMPLE.parents[1] / "tests"))
from locks import committed  # noqa: E402


def check(kscript, root):
    app = shutil.copytree(EXAMPLE, root / "app")
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="ci")

    def cli(*args, error=None, profile="ci"):
        proc = subprocess.run([kscript, *args], cwd=app, env=dict(env, KSCRIPT_ENV=profile),
                              capture_output=True, timeout=120)
        assert (proc.returncode == 0) == (error is None), proc
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, proc
        else:
            return doc["result"]

    for name in ("kscript-docker", "kscript-providers"):
        source = LIBRARIES.parent / "providers" if name == "kscript-docker" else LIBRARIES
        shutil.copytree(source / name, app / "libraries" / name)
    committed(kscript, app, "lock", "environments.kscript", env=env, name="kscript.dev.lock")
    for package in ("kscript/docker", "kscript/providers"):
        graph = cli("tree", "environments.kscript", "--why", package, "--locked")
        assert graph["origin"] == "local" and graph["effectiveGrants"] == [], graph

    # A normal run constructs both targets. Discovery selects one for planning.
    targets = cli("deploy", "--list")["targets"]
    assert [(t["name"], t["provider"]) for t in targets] == [
        ("production", "kscript/docker"), ("staging", "kscript/docker")]
    cli("deploy", "--plan", error="KS_COMMAND_AMBIGUOUS")
    cli("check", "--locked")
    assert cli("run", "--locked")["output"] == ""
    exe = root / ("planner.exe" if os.name == "nt" else "planner")
    cli("build", "--out", exe, "--env", "ci", "--locked")
    proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)
    assert proc.returncode == 0 and not proc.stdout.strip(), proc

    for target, port in (("staging", 8081), ("production", 8080)):
        plan = cli("deploy", "--env", target, "--plan")
        assert plan["program"] == "docker" and plan["required"] == [], plan
        assert plan["args"] == ["compose", "--project-name", target, "--file", "-",
                                "up", "--detach", "--no-build", "--wait"], plan
        document = json.loads(plan["input"])
        assert document["name"] == target, document
        worker = document["services"]["worker"]
        assert worker["ports"] == [f"127.0.0.1:{port}:{port}"], worker
        assert worker["image"] == "registry.example.org/team/worker@sha256:" + "a" * 64, worker
        assert worker["pull_policy"] == "never" and worker["restart"] == "unless-stopped", worker

    cli("deploy", "--env", "../stage", "--plan", error="KS_COMMAND_USAGE")
    cli("deploy", "--env", "preview", "--plan", error="KS_COMMAND_TARGET")
    cli("deploy", "--env", "staging", "--plan", profile="prod", error="KS_TOOL_ENVIRONMENT")
    cli("run", "--locked", profile="prod", error="KS_IMPORT")
    with (app / "libraries/kscript-providers/src/index.kscript").open("a", encoding="utf-8") as src:
        src.write("\n// changed after lock\n")
    cli("run", "--locked", error="KS_LOCK_DRIFT")
    cli("deploy", "--env", "staging", "--plan", error="KS_LOCK_DRIFT")
    print("Staging and production passed on locked VM and standalone. "
          "Checked both command plans, invalid names, production exclusion and lock drift without Docker.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
