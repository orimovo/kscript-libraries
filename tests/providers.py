"""Run with python3 -B tests/providers.py /path/to/kscript. No Docker required."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "libraries" / "kscript-providers"
EXAMPLE = ROOT / "examples" / "providers"
NAME = "kscript/providers"
ENTRY = "plans.kscript"
IMAGE = "registry.example.org/acme/worker@sha256:" + "0123456789abcdef" * 4
SELECT = ["kscript", "lib", "get"]
LOCAL = ["kscript", "run", "job.kscript", "--env", "local", "--locked"]
PRODUCTION = [*SELECT, "--omit=dev,local,ci,web"]
BUILD = ["kscript", "build", "job.kscript", "--out", "worker", "--env", "prod", "--locked"]
DOCKER = [
    "docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
    "--user=65532:65532", "--cap-drop=ALL", "--security-opt=no-new-privileges",
    "--env", "KSCRIPT_ENV=prod", IMAGE,
]
EXPECTED = "\n".join("[" + ", ".join(args) + "]" for args in (SELECT, LOCAL, PRODUCTION, BUILD, DOCKER))


def check(kscript, root):
    planner = shutil.copytree(EXAMPLE, root / "planner")
    shutil.copytree(PACKAGE, planner / PACKAGE.name)
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"))
    env.pop("KSCRIPT_ENV", None)

    def cli(*args, cwd=planner, error=None, ambient=None):
        child_env = dict(env, KSCRIPT_ENV=ambient) if ambient else env
        proc = subprocess.run([kscript, *args], capture_output=True, cwd=cwd,
                              env=child_env, timeout=120)
        assert proc.returncode == (3 if error else 0), (args, proc)
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (args, doc)
        else:
            return doc["result"]

    def native(name, expected=None):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", ENTRY, "--out", exe, "--env", "ci", "--locked")
        proc = subprocess.run([exe], cwd=root, capture_output=True, env=env, timeout=10)
        if expected is None:
            assert proc.returncode and b"KS_ASSERT" in proc.stderr, proc
        else:
            assert proc.returncode == 0 and proc.stdout.decode() == expected + "\n", proc

    # Verify the committed development lock and the application's production boundary.
    graph = cli("tree", ENTRY, "--why", NAME, "--env", "local", "--locked")
    assert graph["effectiveGrants"] == [] and graph["origin"] == "local", graph
    cli("run", ENTRY, "--env", "prod", "--locked", error="KS_IMPORT")
    cli("run", ENTRY, "--env", "ci", "--locked", ambient="prod", error="KS_ENVIRONMENT")
    blocked = root / "blocked"
    cli("build", ENTRY, "--out", blocked, "--locked", ambient="dev", error="KS_IMPORT")
    for label in ("dev", "ci", "providers"):
        assert cli("lib", "get", "--omit=" + label)["omitted"] == [NAME]
        cli("run", ENTRY, "--env", "local", "--locked", error="KS_IMPORT")
        cli("build", ENTRY, "--out", blocked, "--env", "ci", "--locked", error="KS_IMPORT")
    assert not blocked.exists()
    assert cli("lib", "get", "--omit=local")["selected"] == [NAME]
    cli("check", ENTRY, "--env", "local", "--locked")
    assert cli("run", ENTRY, "--env", "local", "--locked")["output"] == EXPECTED
    native("plan", EXPECTED)

    # Exercise only the fixed KScript vectors above in a separate target project.
    # The test never dispatches generated text, a shell or a container runtime.
    target = root / "target"
    target.mkdir()
    shutil.copyfile(planner / "kscript.json", target / "kscript.json")
    shutil.copytree(PACKAGE, target / PACKAGE.name)
    (target / "job.kscript").write_text('echo "done"\n', encoding="utf-8")
    assert cli(*SELECT[1:], cwd=target)["selected"] == [NAME]
    cli("lock", "job.kscript", "--env", "local", cwd=target)
    assert cli(*LOCAL[1:], cwd=target)["output"] == "done"
    assert cli(*PRODUCTION[1:], cwd=target)["omitted"] == [NAME]
    cli("lock", "job.kscript", "--env", "prod", cwd=target)
    cli(*BUILD[1:], cwd=target)
    worker = target / "worker"
    if os.name == "nt":
        worker = worker.rename(target / "worker.exe")
    proc = subprocess.run([worker], cwd=root, env=env, capture_output=True, timeout=10)
    assert proc.returncode == 0 and proc.stdout == b"done\n", proc

    def probe(script):
        (planner / ENTRY).write_text(f'import "{NAME}" as providers\n' + script, encoding="utf-8")

    probe(f"""
let dev = providers.development("jobs/job-2.kscript", omit: ["web", "web"])
assert(dev.environment == "local" and dev.provider == "local")
assert(dev.select == ["kscript", "lib", "get", "--omit=web"])
let prod = providers.deployment("job.kscript", "{IMAGE}")
assert(prod.environment == "prod" and prod.provider == "docker")
assert(prod.select == ["kscript", "lib", "get", "--omit=dev,local,ci"])
assert(prod.build == {json.dumps(BUILD)})
assert(prod.argv == {json.dumps(DOCKER)})
assert(providers.development("job.kscript").argv == {json.dumps(LOCAL)})
let more = providers.deployment("job.kscript", "{IMAGE}", omit: ["dev", "batch"])
assert(more.select == ["kscript", "lib", "get", "--omit=dev,local,ci,batch"])
echo "ok"
""")
    assert cli("run", ENTRY, "--env", "dev", "--locked")["output"] == "ok"
    native("options", "ok")

    invalid = {
        "entry": [f"providers.development({json.dumps(path)})" for path in (
            "../job.kscript", "/job.kscript", "a//b.kscript", "job.kscript;id",
            "a\\b.kscript", "--env.kscript", "job.txt", ".kscript", "a" * 64 + ".kscript",
        )],
        "image": [f'providers.deployment("job.kscript", {json.dumps(image)})' for image in (
            "acme/worker:latest", IMAGE[:-1], IMAGE + "a", IMAGE[:-1] + "G",
            IMAGE.replace("worker", "worker:latest"), "user:secret@" + IMAGE,
            IMAGE.replace("registry.example.org", "localhost"), IMAGE.replace("acme", ".."),
            "--privileged " + IMAGE, IMAGE + "\n", IMAGE.replace("sha256", "sha1"),
        )],
        "label": [f'providers.deployment("job.kscript", "{IMAGE}", omit: {json.dumps(labels)})'
                  for labels in (["--env"], [""], ["x,y"], ["x "], ["DEV"], ["web"] * 33)],
    }
    for kind, calls in invalid.items():
        for index, call in enumerate(calls):
            probe("echo " + call)
            cli("run", ENTRY, "--env", "local", "--locked", error="KS_ASSERT")
            if index == 0:
                native("bad-" + kind)

    for call, code in (
        ('providers.development("job.kscript", omit: [42])', "KS_TYPE"),
        ('providers.development("job.kscript", before: "id")', "KS_LABEL"),
        (f'providers.deployment("job.kscript", "{IMAGE}", env: "dev")', "KS_LABEL"),
        ('providers.checkImage("x")', "KS_PRIVATE"),
        ('hostRead("job.kscript")', "KS_CALL"),
    ):
        probe("echo " + call)
        cli("check", ENTRY, "--env", "dev", "--locked", error=code)
    print("Local and production plans passed on VM and standalone with no grants. "
          f"Checked labels, locked target commands and {sum(map(len, invalid.values()))} "
          "invalid inputs (three also on standalone). Docker was not invoked.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
