"""Check Kubernetes plans offline with a developer KScript CLI."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]


def provided(fields="", name="mailpit"):
    """A service as a destination gets it, in a plan of its own."""
    spec = ('{image: "example.org/team/mail@sha256:" + "a"->repeat(64), user: "65532:65532", ports: ["1025:1025"]}'
            f'->merge({{{fields}}})')
    return ('environment.destination(setup: {name: "shop", kind: "site", port: 8080, runtime: "docker", '
            f'services: {{}}->set("{name}", {spec}), images: {{}}->set("{name}", "x")}}, image: target.image, context: "lab", namespace: "shop")')


def check(cli, root):
    manifest = json.loads((PACKAGE / "kscript.json").read_text(encoding="utf-8"))
    deps = {manifest["name"]: {"path": PACKAGE.name, "labels": ["dev", "ci"]}}
    shutil.copytree(PACKAGE, root / PACKAGE.name)
    # The package builds images with `kscript/server`, which the app declares beside it.
    shutil.copytree(PACKAGE.parent / "kscript-server", root / "kscript-server")
    deps["kscript/server"] = {"path": "kscript-server"}
    (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci", KUBECONFIG="never-emit")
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
assert(plan.program == "kubectl" and plan.required == ["KUBECONFIG"])
assert(environment.manifests(target).items.length == 3)
assert(plan->keys()->sortBy(fn(key) => key) == ["args", "input", "program", "required"])
let options = ["--context", "test-cluster", "--namespace", "acme-stage"]
assert(plan.args == options->push("apply", "--filename")->push("-"))
echo plan.input
let cache = "registry.example.org/team/cache@sha256:" + "1"->repeat(64)
let extended: environment.Environment = environment {
    name: "stage", context: "dev@local.test", image: target.image, replicas: 3, keep: 5, wait: 90,
    port: 9000, health: "/_health", every: 10, timeout: 2, tries: 4, memory: "256m", cpu: "2",
    host: "stage.example.org", ingressClass: "nginx", pullSecret: "registry",
    services: {
        cache: {image: cache, port: 6379},
        postgres: {image: cache, port: 5432, memory: "1Gi", data: "/var/lib/postgresql/data"}
    }
}
echo environment.deploy("stage", extended).input
let minimal = environment {name: "shop", image: target.image, context: "lab"}
echo environment.deploy("shop", minimal).input
let status = environment.deploy("staging", target->set("action", environment.Action.status))
assert(status.args == options->push("rollout", "status")->push("deployment/shop", "--timeout=120s"))
assert(status.program == "kubectl" and status.input == "" and status.required == ["KUBECONFIG"])
let undo = environment.deploy("staging", target->set("action", environment.Action.rollback))
assert(undo.args == options->push("rollout", "undo")->push("deployment/shop"))
assert(undo.input == "" and undo.required == status.required and undo.program == status.program)
''' + "assert(" + provided() + ".program == \"kubectl\")\n", encoding="utf-8")
    invoke("lock")
    assert invoke("tree", "--why", manifest["name"])["effectiveGrants"] == []
    invoke("check")
    output = invoke("run")["output"]
    standalone = native("valid")
    assert standalone.returncode == 0 and standalone.stdout.decode() == output + "\n", standalone
    live, extended, minimal = map(json.loads, output.splitlines())
    for document, namespace in [(live, "acme-stage"), (extended, "default"), (minimal, "default")]:
        assert document["apiVersion"] == "v1" and document["kind"] == "List"
        assert all(item["metadata"]["namespace"] == namespace for item in document["items"])
        for item in document["items"]:
            if item["kind"] == "Deployment":
                pod = item["spec"]["template"]["spec"]
                assert pod["automountServiceAccountToken"] is False
                worker = pod["containers"][0]
                assert "args" not in worker and "command" not in worker
                assert worker["securityContext"] == {
                    "readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False,
                    "runAsNonRoot": True, "capabilities": {"drop": ["ALL"]},
                    "seccompProfile": {"type": "RuntimeDefault"},
                }
    assert [item["kind"] for item in live["items"]] == ["Deployment", "Service", "Ingress"]
    app, service, ingress = [item["spec"] for item in live["items"]]
    assert app["replicas"] == 2 and app["revisionHistoryLimit"] == 3 and app["progressDeadlineSeconds"] == 120
    assert app["strategy"] == {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}}
    worker = app["template"]["spec"]["containers"][0]
    assert worker["image"] == "ghcr.io/acme/shop@sha256:" + "b" * 64
    assert worker["env"] == [
        {"name": "KSCRIPT_ENV", "value": "prod"},
        {"name": "APP_KEY", "valueFrom": {"secretKeyRef": {"name": "shop-secrets", "key": "APP_KEY"}}},
    ]
    assert worker["resources"]["limits"] == {"cpu": "500m", "memory": "256Mi"}
    assert worker["readinessProbe"]["httpGet"] == {"path": "/up", "port": 8080}
    assert worker["livenessProbe"] == {**worker["readinessProbe"], "initialDelaySeconds": 10}
    assert service["selector"] == app["selector"]["matchLabels"] == app["template"]["metadata"]["labels"]
    assert service["ports"] == [{"name": "port-80", "port": 80, "targetPort": 8080}]
    backend = ingress["rules"][0]["http"]["paths"][0]["backend"]
    assert backend == {"service": {"name": "shop", "port": {"number": 80}}}
    assert ingress["tls"] == [{"hosts": ["shop.example.org"], "secretName": "shop-tls"}]
    assert [(item["kind"], item["metadata"]["name"]) for item in extended["items"]] == [
        ("Deployment", "stage"), ("Service", "stage"), ("Ingress", "stage"),
        ("Deployment", "cache"), ("Service", "cache"), ("PersistentVolumeClaim", "postgres-data"),
        ("Deployment", "postgres"), ("Service", "postgres"),
    ]
    app, _, ingress, cache, _, claim, db, db_service = [item["spec"] for item in extended["items"]]
    assert app["replicas"] == 3 and app["revisionHistoryLimit"] == 5 and app["progressDeadlineSeconds"] == 90
    assert ingress["ingressClassName"] == "nginx" and "tls" not in ingress
    pod = app["template"]["spec"]
    assert pod["imagePullSecrets"] == [{"name": "registry"}]
    worker = pod["containers"][0]
    assert worker["resources"]["limits"] == {"cpu": "2", "memory": "256Mi"}
    assert worker["readinessProbe"] == {
        "httpGet": {"path": "/_health", "port": 9000}, "periodSeconds": 10,
        "timeoutSeconds": 2, "failureThreshold": 4,
    }
    assert not cache["template"]["spec"]["volumes"]
    assert db["replicas"] == 1 and db["strategy"] == {"type": "Recreate"}
    assert claim == {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "1Gi"}}}
    database = db["template"]["spec"]
    assert database["volumes"] == [{"name": "data", "persistentVolumeClaim": {"claimName": "postgres-data"}}]
    assert database["containers"][0]["volumeMounts"][0]["mountPath"] == "/var/lib/postgresql/data"
    assert database["containers"][0]["readinessProbe"]["tcpSocket"] == {"port": 5432}
    assert db_service["ports"][0]["targetPort"] == 5432
    assert len(minimal["items"]) == 2
    worker = minimal["items"][0]["spec"]["template"]["spec"]["containers"][0]
    assert "resources" not in worker and "readinessProbe" not in worker

    bad = [
        'environment.deploy("other", target)',
        'environment.block("stage", "postgres:17", "local")',
        'environment.manifests(target->set("image", target.image->replace("ghcr", "a@ghcr")))',
        'environment.manifests(target->set("image", target.image->replace("/acme", "/../acme")))',
        'environment.deploy("staging", target->merge({context: "--help", action: "rollback"}))',
    ]
    companion = {"image": "example.org/team/db@sha256:" + "a" * 64, "port": 5432}
    services = [{"shop": companion}, {"--help": companion}, {"db": "wrong"}, {"db": {}}]
    for key, value in [("files", {}), ("command", "id"), ("ready", "id"), ("env", {}), ("port", 0),
                       ("image", "db:latest"), ("port", "80"), ("data", "/etc"), ("data", "/var/lib/../etc"),
                       ("memory", "1.2Gi")]:
        services.append({"db": {**companion, key: value}})
    # A service of `provide(..)` reaches the cluster only in the closed shape that kscript/run makes.
    for fields in ['command: "id"', 'command: [1]', 'ready: [""]', 'user: "0:0"', 'user: "app"', 'ports: ["1025"]',
                   'ports: ["0:0"]', 'ports: []', 'data: "data"', 'data: "/var/../etc"', 'temp: ["tmp"]', 'memory: "1.5m"',
                   'variables: {API_TOKEN: "x"}', 'variables: {NAME: 1}', 'secretFiles: {A_FILE: "a b"}',
                   'variables: {A: "x"}, secretFiles: {A: "B"}', 'privileged: true', 'readOnly: "yes"',
                   'image: "db:latest"']:
        bad.append(provided(fields))
    bad.append(provided(name="--help"))
    errors = {}
    for key, values in {
        "app": ["--help", "1abc", "x" * 64, "k;id"],
        "namespace": ["--help", "/etc", ""], "context": ["", "--server", "a b", "a\nb"],
        "host": ["", "*.example.org", "x..com", "shop.example.org/path", "1.2.3.4\n"],
        "ingressClass": ["a b"], "tlsSecret": ["--help"], "pullSecret": ["a/b"],
        "replicas": [0, 101], "keep": [0, 101], "wait": [0, 301], "port": [0, -1, 65536],
        "memory": ["256Mi\n", "0Gi", "1.1Gi", "-1g"], "cpu": ["-1", "0", "2cpu", "300m;"],
        "health": ["//host", "/../x", "/ok/", "/ok\n", "/ok?x=1"],
        "every": [0, 3601], "timeout": [0, 3601], "tries": [0, 101],
        "services": services, "secrets": [["KSCRIPT_ENV"], ["TOKEN", "TOKEN"], ["1KEY"], ["NAME=value"]],
        "action": ["delete"],
    }.items():
        for value in values:
            code = "KS_REFINEMENT" if key in ("replicas", "keep", "wait", "port", "every", "timeout", "tries") else "KS_THROW"
            if key == "action":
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
    for key, value in [("registry", {"password": "literal"}), ("kubeconfig", "plain-text")]:
        entry.write_text(example + f'''
let extra = environment.deploy("staging", target->set("{key}", {json.dumps(value)})) catch Deployment => plan
assert(extra == plan)
echo "dropped"
''', encoding="utf-8")
        assert invoke("run")["output"].splitlines()[-1] == "dropped"

    for call, error in [
        ('environment.deploy("staging", {})', "KS_FIELD"),
        ('environment.checked(target)', "KS_PRIVATE"),
        ('environment { name: "stage", kubeconfig: "value" }', "KS_LABEL"),
        ('hostProcess(["kubectl"])', "KS_CALL"),
    ]:
        entry.write_text(example + "\necho " + call + "\n", encoding="utf-8")
        invoke("check", error=error)
    print(f'{manifest["name"]} passed on the locked VM and standalone. '
          f'Rejected {len(bad)} malformed plans and 4 invalid calls. No kubectl invocation.')


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as directory:
        check(parser.parse_args().kscript.resolve(strict=True), Path(directory).resolve())
