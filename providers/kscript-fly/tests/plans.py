"""Check Fly plans offline with Python 3.11+ and a developer KScript CLI."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib


PACKAGE = Path(__file__).resolve().parents[1]


def check(cli, root):
    manifest = json.loads((PACKAGE / "kscript.json").read_text(encoding="utf-8"))
    deps = {manifest["name"]: {"path": PACKAGE.name, "labels": ["dev", "ci"]}}
    shutil.copytree(PACKAGE, root / PACKAGE.name)
    # The package builds images with `kscript/server`, which the app declares beside it.
    shutil.copytree(PACKAGE.parent / "kscript-server", root / "kscript-server")
    deps["kscript/server"] = {"path": "kscript-server"}
    (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci", FLY_API_TOKEN="never-emit")
    entry = root / "main.test.kscript"
    example = (PACKAGE / "README.md").read_text(encoding="utf-8").split("```kscript\n")[1].split("\n```")[0]

    def invoke(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        result = subprocess.run([cli, command, entry.name, *args, "--env", "ci", *flags], cwd=root,
                                env=env, capture_output=True, timeout=120)
        assert (result.returncode == 0) == (error is None), (result, entry.read_text())
        assert b"never-emit" not in result.stdout
        data = json.loads(result.stdout)
        if error:
            assert data["diagnostics"][0]["code"] == error, (data, entry.read_text())
        else:
            return data["result"]

    def native(name):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        invoke("build", "--out", exe)
        return subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)

    entry.write_text(example + '''
assert(plan.program == "flyctl" and plan.required == ["FLY_API_TOKEN", "FLY_CONFIG_DIR"])
assert(plan.input == environment.config(target))
assert(plan->keys()->sortBy(fn(key) => key) == ["args", "input", "program", "required"])
assert(plan.args == [
    "deploy", "--app", "acme-shop-stage", "--config", "/dev/stdin", "--image", target.image,
    "--strategy", "rolling", "--wait-timeout", "120s", "--no-public-ips", "--skip-release-command", "--ha=false"
])
echo plan.input
let idle: environment.Environment = environment {
    name: "stage", app: "shop", image: target.image, stopWhenIdle: true,
    cpus: 2, memory: "1gb", health: "/_health", every: 20, timeout: 3,
    strategy: environment.Strategy.canary, port: 9090, machines: 2, https: false, wait: 60
}
let second = environment.deploy("stage", idle)
assert(second.args == [
    "deploy", "--app", "shop", "--config", "/dev/stdin", "--image", idle.image,
    "--strategy", "canary", "--wait-timeout", "60s", "--no-public-ips", "--skip-release-command"
])
echo second.input
let job = environment {name: "job", app: "jobs", image: target.image, port: null, action: environment.Action.rollback}
let rollback = environment.deploy("job", job)
assert(rollback.args->last() == "--rollback")
echo rollback.input
''', encoding="utf-8")
    invoke("lock")
    assert invoke("tree", "--why", manifest["name"])["effectiveGrants"] == []
    invoke("check")
    output = invoke("run")["output"]
    standalone = native("valid")
    assert standalone.returncode == 0 and standalone.stdout.decode() == output + "\n", standalone
    live, idle, job = [tomllib.loads("app = " + part) for part in output.split("app = ")[1:]]
    assert live == {
        "app": "acme-shop-stage", "primary_region": "lhr", "env": {"KSCRIPT_ENV": "prod"},
        "http_service": {
            "internal_port": 8080, "force_https": True, "auto_stop_machines": "off",
            "auto_start_machines": True, "min_machines_running": 1,
            "checks": [{"grace_period": "10s", "interval": "30s", "timeout": "5s",
                        "method": "GET", "path": "/up"}],
        },
        "mounts": [{"source": "shop_data", "destination": "/var/lib/kscript", "initial_size": 1}],
        "vm": [{"memory": "512mb", "cpu_kind": "shared", "cpus": 1}],
    }
    assert idle["vm"] == [{"memory": "1gb", "cpu_kind": "shared", "cpus": 2}]
    assert idle["http_service"] == {
        "internal_port": 9090, "force_https": False, "auto_stop_machines": "stop",
        "auto_start_machines": True, "min_machines_running": 0,
        "checks": [{"grace_period": "10s", "interval": "20s", "timeout": "3s",
                    "method": "GET", "path": "/_health"}],
    }
    assert job == {"app": "jobs", "env": live["env"], "vm": live["vm"]}

    bad = [
        'environment.deploy("other", target)',
        'environment.config(target->set("app", "--help"))',
        'environment.block("stage", "shop", "registry.fly.io/shop:latest")',
        'environment.deploy("staging", target->set("image", target.image->replace("a", "G")))',
        'environment.deploy("staging", target->set("image", target.image->replace("registry", "user@registry")))',
        'environment.deploy("staging", target->set("image", target.image->replace("/acme", "/../acme")))',
    ]
    errors = {}
    for key, values in {
        "app": ["--help", "a" * 64, 'a"\n[deploy]', "x;id"],
        "region": ["", "uk", "LHR", "a,b"], "strategy": ["canary", "bluegreen", "--help"],
        "wait": [0, 301], "memory": ["-1gb", "0mb", "512mb\n", "12MB", "1m"],
        "cpus": [0, 3], "machines": [0, 33], "port": [0, -1, 65536],
        "health": ["//host", "/../x", "/ok\n", "/ok?x=1", "/ok/"],
        "every": [0, 3601], "timeout": [0, 31], "volume": ["a-b", "/mnt", "x" * 31],
        "volumeSize": [0, 501], "action": ["destroy"],
    }.items():
        for value in values:
            code = "KS_REFINEMENT" if key in ("wait", "cpus", "machines", "volumeSize", "every") else "KS_THROW"
            if key == "action":
                code = "KS_ENUM"
            if key == "port" and value != 0:
                code = "KS_REFINEMENT"
            if key == "strategy" and value == "--help":
                code = "KS_ENUM"
            errors[len(bad)] = code
            bad.append(f'environment.deploy("staging", target->set("{key}", {json.dumps(value)}))')
    for index, call in enumerate(bad):
        entry.write_text(example + "\necho " + call + "\n", encoding="utf-8")
        invoke("run", error=errors.get(index, "KS_THROW"))
        if index == 0:
            rejected = native("invalid")
            assert rejected.returncode and b"KS_THROW" in rejected.stderr, rejected
    # An undeclared key is rejected by 0.7.0 and dropped by later compilers; it must never reach the plan.
    for key, value in [("token", "inline"), ("services", {"db": "postgres"}), ("files", {"x": "y"})]:
        entry.write_text(example + f'''
let extra = environment.deploy("staging", target->set("{key}", {json.dumps(value)})) catch Deployment => plan
assert(extra == plan)
echo "dropped"
''', encoding="utf-8")
        assert invoke("run")["output"].splitlines()[-1] == "dropped"

    for call, error in [
        ('environment.deploy("staging", {})', "KS_FIELD"),
        ('environment.checked(target)', "KS_PRIVATE"),
        ('environment { name: "stage", token: "value" }', "KS_LABEL"),
        ('hostProcess(["flyctl"])', "KS_CALL"),
    ]:
        entry.write_text(example + "\necho " + call + "\n", encoding="utf-8")
        invoke("check", error=error)
    print(f'{manifest["name"]} passed on the locked VM and standalone. '
          f'Rejected {len(bad)} malformed plans and 4 invalid calls. No flyctl invocation.')


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as directory:
        check(parser.parse_args().kscript.resolve(strict=True), Path(directory).resolve())
