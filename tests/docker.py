"""Run with python3 -B tests/docker.py /path/to/kscript. No Docker required."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
WORKER = "registry.example.org/acme/worker@sha256:" + "1" * 64
CACHE = "registry.example.org/acme/cache@sha256:" + "a" * 64
ARGS = ["docker", "compose", "-f", "compose.json"]
ACTIONS = {
    "config": ["config", "--quiet"], "up": ["up", "--detach", "--no-build"],
    "ps": ["ps"], "logs": ["logs"], "stop": ["stop"], "down": ["down"],
}
BASE = {
    "image": WORKER, "pull_policy": "never", "restart": "no",
    "environment": {"KSCRIPT_ENV": "prod"},
    "read_only": True, "user": "65532:65532", "cap_drop": ["ALL"],
    "security_opt": ["no-new-privileges:true"],
}
SITE = {
    **BASE, "restart": "on-failure", "depends_on": ["cache"],
    "ports": ["127.0.0.1:8080:8080"],
    "environment": {"KSCRIPT_ENV": "prod", "TOKEN": "${TOKEN:?required}"},
    "healthcheck": {
        "test": ["CMD", "curl", "-q", "--noproxy", "*", "--fail", "--silent",
                 "http://127.0.0.1:8080/health"],
        "interval": "30s", "timeout": "5s", "retries": 3,
    },
}
EXPECTED = [
    {"name": "production", "services": {
        "worker": SITE, "cache": {"image": CACHE, "pull_policy": "never"},
    }},
    {"name": "job", "services": {"worker": BASE}},
    {"name": "queue", "services": {"worker": {**BASE, "restart": "always"}}},
    {"name": "boundary", "services": {"worker": {
        **BASE, "restart": "unless-stopped", "ports": ["127.0.0.1:65535:65535"],
    }}},
    {"name": "joined", "services": {"worker": {
        **BASE, "restart": "on-failure", "ports": ["127.0.0.1:8080:8080"],
        "container_name": "shop-web", "mem_limit": "512m",
        "networks": ["default", "shared-0", "shared-1"],
        "volumes": [{"type": "volume", "source": "data-0", "target": "/data"}],
    }}, "networks": {"default": {}, "shared-0": {"external": True, "name": "edge"},
                     "shared-1": {"external": True, "name": "db_net"}},
     "volumes": {"data-0": {"external": True, "name": "shop_data"}}},
    # Built on this machine: a dollar sign stays one, and the volume is made with it.
    {"name": "built", "services": {"worker": {
        **BASE, "restart": "on-failure", "ports": ["127.0.0.1:8080:8080"], "image": "built:local", "pull_policy": "build",
        "build": {"context": "${DEPLOY_ROOT:?required}", "dockerfile_inline": 'FROM base\nCMD ["a\\\\b", "$$HOME"]\n'},
        "volumes": [{"type": "volume", "source": "data-0", "target": "/data"}],
    }}, "volumes": {"data-0": {"name": "shop_data"}}},
    # A secret is a file of this machine: its value is in no variable, no command and not in this document.
    {"name": "beside", "services": {
        "worker": {
            **BASE, "restart": "on-failure", "ports": ["127.0.0.1:8080:8080"], "secrets": ["STORE_PASSWORD"],
            "environment": {"KSCRIPT_ENV": "prod", "TOKEN": "${TOKEN:?required}", "STORE_PASSWORD_FILE": "/run/secrets/STORE_PASSWORD"},
            "depends_on": {"store": {"condition": "service_healthy"}, "own": {"condition": "service_started"}},
        },
        "store": {
            "image": WORKER, "pull_policy": "missing", "restart": "unless-stopped", "security_opt": ["no-new-privileges:true"],
            "user": "70:70", "cap_drop": ["ALL"], "read_only": True, "tmpfs": ["/run/store"], "mem_limit": "64m",
            "environment": {"NAME": "a$$b", "STORE_PASSWORD_FILE": "/run/secrets/STORE_PASSWORD"}, "secrets": ["STORE_PASSWORD"],
            "command": ["run", "$$X"], "volumes": [{"type": "volume", "source": "service-store", "target": "/data"}],
            "healthcheck": {"test": ["CMD", "ask", "$$Y"], "interval": "2s", "timeout": "5s", "retries": 60},
        },
        "own": {"image": CACHE, "pull_policy": "missing", "restart": "unless-stopped",
                "security_opt": ["no-new-privileges:true"], "ports": ["127.0.0.1:90:80"]},
    }, "volumes": {"service-store": {}},
     "secrets": {"STORE_PASSWORD": {"file": "${DEPLOY_ROOT:?required}/.secrets/STORE_PASSWORD"}}},
    # Values of env(set:) are written as they are. A dollar sign stays one.
    {"name": "filled", "services": {"worker": {
        **BASE, "restart": "on-failure", "ports": ["127.0.0.1:8080:8080"],
        "environment": {"KSCRIPT_ENV": "prod", "TOKEN": "${TOKEN:?required}", "EMPTY": "${EMPTY:?required}",
                        "PLAIN": "x", "REGION": 'a$$b\t"c"'},
    }}},
]


def check(kscript, root):
    deps = {}
    for name in ("docker", "providers"):
        source = LIBRARIES.parent / "providers" if name == "docker" else LIBRARIES
        package = source / ("kscript-" + name)
        shutil.copytree(package, root / package.name)
        deps["kscript/" + name] = {"path": package.name, "labels": ["dev", "ci", "providers"]}
    manifest = {"schemaVersion": 1, "dependencies": deps}
    (root / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    entry = root / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="ci", TOKEN="never-emit")

    def probe(source):
        entry.write_text(source + "\n", encoding="utf-8", newline="\n")

    def cli(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        proc = subprocess.run([kscript, command, entry.name, *args, "--env", "ci", *flags], cwd=root,
                              capture_output=True, env=env, timeout=120)
        assert (proc.returncode == 0) == (error is None), (proc, entry.read_text())
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (doc, entry.read_text())
        else:
            return doc["result"]

    def native(name, expected=None):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", exe)
        proc = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)
        if expected is None:
            assert proc.returncode and b"KS_THROW" in proc.stderr, proc
        else:
            assert not proc.returncode and proc.stdout.decode() == expected + "\n", proc
            assert [json.loads(line) for line in proc.stdout.splitlines()] == EXPECTED

    readme = (root / "kscript-docker" / "README.md").read_text(encoding="utf-8")
    example = readme.split("```kscript\n", 1)[1].split("\n```", 1)[0]
    setup, output = example.split("echo docker.compose(plan, image)")
    assert not output
    checks = [f'assert(docker.argv("{key}") == {json.dumps(ARGS + args)})'
              for key, args in ACTIONS.items()]
    probe(example + """
let target: docker.Environment = docker.target(plan, image)
let deployment = docker.deploy("production", target)
assert(deployment->keys()->sortBy(fn(key) => key) == ["args", "input", "program", "required"])
assert(deployment.program == "docker" and deployment.required == ["TOKEN"])
assert(deployment.args == ["compose", "--project-name", "production", "--file", "-", "up", "--detach", "--no-build", "--wait"])
assert(deployment.input == docker.compose(plan, image))
assert(docker.deploy("production", docker { name: "production", image: image, setup: plan }) == deployment)
let simple = docker { name: "site", image: image, health: "/health", require: ["TOKEN"] }
assert(simple.setup.port == 8080 and simple.setup.restart == "on-failure")
assert(docker.deploy("site", simple).required == ["TOKEN"])
let job = providers.config(providers.setup("job"), {secret: "never-emit"})
echo docker.compose(job, image)
let queue = providers.run(providers.setup("queue"), "service", "jobs/job.kscript", restart: "always")
echo docker.compose(queue, image)
let high: docker.Setup = {
    name: "boundary", entry: "web.kscript", kind: "site", port: 65535,
    restart: "unless-stopped", services: {}, required: [], health: {}
}
echo docker.compose(high, image)
echo docker.deploy("joined", docker {
    name: "joined", image: image, networks: ["edge", "db_net"], volumes: {shop_data: "/data"},
    memory: "512m", container: "shop-web"
}).input
let recipe = "FROM base\\nCMD [\\"a\\\\\\\\b\\", \\"$HOME\\"]\\n"
let own = docker.destination(simple.setup->merge({name: "built", required: [], health: {}}), volumes: {shop_data: "/data"}, build: recipe)
assert(own.args == ["compose", "--project-name", "built", "--file", "-", "up", "--detach", "--build", "--wait"])
assert(own.required == [docker.root])
echo own.input
// The project as it is: mounted read-only, not said to be production, and started again each time.
let dev = docker.destination(simple.setup->merge({name: "dev", required: [], health: {}}), build: recipe, develop: true)
assert(dev.args->last() == "--force-recreate" and dev.required == [docker.root])
let worker: map = dev.input->parseJson().services.worker
assert(worker.volumes == [{type: "bind", source: '${DEPLOY_ROOT:?required}', target: "/app/source", read_only: true}])
assert(worker.tmpfs == ["/tmp", "/app/source/.secrets"] and not worker.environment->has("KSCRIPT_ENV") and worker.read_only)
let secretFile = {image: image, ports: ["5432:5432"], user: "70:70", readOnly: true, temp: ["/run/store"], data: "/data",
    memory: "64m", variables: {NAME: "a$b"}, secretFiles: {STORE_PASSWORD_FILE: "STORE_PASSWORD"}, command: ["run", "$X"], ready: ["ask", "$Y"]}
let beside = docker.destination(simple.setup->merge({name: "beside", health: {}, providers: ["store"],
    required: ["TOKEN", "STORE_PASSWORD"], services: {store: secretFile, own: {image: cache, ports: ["90:80"]}}}), image: image)
assert(beside.required == ["TOKEN", docker.root])
echo beside.input
let filled = docker.destination(simple.setup->merge({name: "filled", health: {}, required: ["TOKEN", "REGION", "EMPTY"],
    variables: {REGION: "a$b\\t\\"c\\"", PLAIN: "x", EMPTY: ""}}), image: image)
// A name with a value needs none from the caller. An empty value does.
assert(filled.required == ["TOKEN", "EMPTY"])
echo filled.input
assert(docker { name: "short", image: image, variables: {PLAIN: "x"} }.setup.variables == {PLAIN: "x"})
""" + "\n".join(checks))
    cli("lock")
    graph = cli("tree", "--why", "kscript/docker")
    assert graph["effectiveGrants"] == [] and graph["origin"] == "local", graph
    cli("check")
    vm = cli("run")["output"]
    assert [json.loads(line) for line in vm.splitlines()] == EXPECTED, vm
    native("valid", vm)

    bad = [
        'docker { name: "other", image: image, setup: plan }',
        'docker.destination(plan, image: image, build: "FROM base")',
        'docker.destination(plan)',
        'docker.destination(plan, image: image, develop: true)',
        'docker.destination(plan, build: "RUN id")',
        'docker { name: "production", image: image, setup: plan, port: 8090 }',
        'docker { name: "production", image: "acme/job:latest" }',
        'docker.compose(plan, "acme/job:latest")',
        'docker.argv("up --privileged")',
        'docker.deploy("other", docker.target(plan, image))',
        'docker.deploy("production", {setup: plan, image: "acme/job:latest"})',
        'docker.target(plan, "--help")',
        """docker.compose(plan->set("name", '${HOME}'), image)""",
        'docker.compose(plan, image + "x")',
        'docker.compose(plan, image->replace("worker", "worker:latest"))',
        'docker.compose(plan, image->replace("registry", "bad@registry"))',
        'docker.compose(plan, image->replace("worker", "../worker"))',
        'docker.compose(plan, image->replace("1", "G"))',
    ]
    for field, values in {
        "name": ["--help", "a\nvolumes", "x" * 64],
        "entry": ["../job.kscript", "job;id.kscript", "/job.kscript"],
        "kind": ["daemon"], "restart": ["always; id", "on-failure:2"],
        "port": [0, -1, 65536],
        "required": [["KSCRIPT_ENV"], ["TOKEN", "TOKEN"], ["1VAR"], ["lower"], ["X:-y}"],
                     ["PATH"], ["HOME"], ["LD_PRELOAD"], ["DYLD_INSERT_LIBRARIES"],
                     ["DOCKER_HOST"], ["COMPOSE_FILE"], ["A=B"], [42], ["A" * 129], [f"K{i}" for i in range(65)]],
        "services": [{"worker": {"image": CACHE}}, {"db": {"image": "db:latest"}},
                     {"db": {"image": CACHE, "privileged": True}}, {"db:bad": {"image": CACHE}},
                     {"db": {"image": CACHE, "variables": {"DB_PASSWORD": "x"}}}, {"db": {"image": CACHE, "variables": {"A": 1}}},
                     {"db": {"image": CACHE, "secretFiles": {"A": "../b"}}}, {"db": {"image": CACHE, "secretFiles": {"A": "B"}, "variables": {"A": "c"}}},
                     {"db": {"image": CACHE, "user": "0:0"}}, {"db": {"image": CACHE, "user": "root"}},
                     {"db": {"image": CACHE, "temp": ["/a:exec"]}}, {"db": {"image": CACHE, "data": "/a/../b"}},
                     {"db": {"image": CACHE, "ports": ["0.0.0.0:90:80"]}}, {"db": {"image": CACHE, "ports": ["90"]}},
                     {"db": {"image": CACHE, "memory": "lots"}}],
        "health": [{"path": "/"}],
        "variables": [{"PATH": "x"}, {"LD_PRELOAD": "x"}, {"DOCKER_HOST": "x"}, {"KSCRIPT_ENV": "x"}, {"lower": "x"},
                      {"A=B": "x"}, {"A": 1}, {"A": "x" * 4097}, {f"K{i}": "x" for i in range(65)}],
    }.items():
        for value in values:
            bad.append(f'docker.compose(plan->set("{field}", {json.dumps(value)}), image)')
    for field, value in [("path", "//host"), ("path", "/../x"), ("path", "/x;id"),
                         ("path", "/x?q=1"), ("every", 3601), ("timeout", 0),
                         ("tries", 101), ("tries", "3")]:
        bad.append(f'docker.compose(plan->set("health", plan.health->set("{field}", '
                   f'{json.dumps(value)})), image)')
    bad.extend([
        'docker.compose(plan->merge({kind: "script", health: {}}), image)',
        'docker.compose(plan->merge({kind: "service", port: 0}), image)',
    ])
    bad.extend(f'docker.deploy("x", docker {{ name: "x", image: image, {setting} }})' for setting in [
        'networks: ["host"]', 'networks: ["edge", "edge"]', 'networks: ["-x"]', "networks: ['${NET}']",
        'volumes: {"/etc": "/data"}', 'volumes: {data: "data"}', 'volumes: {data: "/"}', 'volumes: {data: "/a/../b"}',
        'volumes: {data: "/a:rw"}', 'memory: "0m"', 'memory: "lots"', 'container: "a b"'])
    bad.extend([
        # A value and a secret file for one name.
        'docker.compose(plan->merge({services: {db: {image: cache, secretFiles: {DB_FILE: "DB_KEY"}}}, variables: {DB_KEY: "x"}}), image)',
        'docker { name: "production", image: image, setup: plan, variables: {A: "b"} }',
    ])
    for index, call in enumerate(bad):
        probe(setup + "echo " + call)
        cli("run", error="KS_THROW")
        if index < 2:
            native("bad-" + str(index))

    for call, error in [('docker.compose({}, image)', "KS_FIELD"), ('docker.argv(1)', "KS_TYPE"),
                        ('docker.encode(plan)', "KS_PRIVATE"), ('hostProcess(["docker"])', "KS_CALL")]:
        probe(setup + "echo " + call)
        cli("check", error=error)
    print(f"Compose JSON and {len(ACTIONS)} actions passed on locked VM and standalone. "
          f"Rejected {len(bad)} invalid inputs on VM, two also on standalone. Docker was not run.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
