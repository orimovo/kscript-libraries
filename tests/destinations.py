"""Compare `deploy(to: provider(...))` in a run environment with the provider's own registration."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib


# Provider settings shared by both spellings. The run block supplies the name and site port.
SETTINGS = {
    "docker": 'image: "registry.example.org/acme/shop@sha256:" + "a"->repeat(64)',
    "fly": 'app: "acme-shop-stage", region: "lhr", image: "registry.fly.io/acme-shop-stage@sha256:" + "a"->repeat(64), health: "/up", volume: "shop_data", secrets: ["APP_KEY"]',
    "kubernetes": 'context: "test-cluster", namespace: "acme-stage", app: "shop", image: "ghcr.io/acme/shop@sha256:" + "b"->repeat(64), host: "shop.example.org", tlsSecret: "shop-tls", health: "/up", secrets: ["APP_KEY"]',
    "server": 'host: "stage.example.org", folder: "/srv/shop", image: "registry.example.org/acme/shop@sha256:" + "a"->repeat(64), health: "/health", secrets: ["APP_KEY"]',
    "systemd": 'host: "stage.example.org", folder: "/srv/shop", release: "0123456789ab", unit: "shop", health: "/health", secrets: ["APP_KEY"]',
}
# Values of the run block that a registration spells itself. Every character reaches the app as written.
VALUE = "tea \"cup\" \\ $HOME ${HOME} $(HOME)\n\té"
VARIABLES = {"GREETING": VALUE}
CARRIES = {"docker", "fly", "kubernetes"}
# Docker reads the restart policy and the required names from the run setup.
EXTRA = {"docker": ', restart: "unless-stopped", require: ["APP_KEY"]'}
PORT = {"docker": "port", "fly": "port", "kubernetes": "port", "server": "sitePort", "systemd": "sitePort"}
PROGRAMS = {"server": "ssh", "systemd": "ssh", "fly": "flyctl", "kubernetes": "kubectl", "docker": "docker"}


def text(value):
    """A KScript string without interpolation."""
    return json.dumps(value, ensure_ascii=False).replace("{", "\\{")


def carried(slug, document):
    """What the app would find in its environment, read the way the provider's tool reads it."""
    if slug == "docker":
        env = json.loads(document)["services"]["worker"]["environment"]
        assert env["APP_KEY"] == "${APP_KEY:?required}", env
        return {key: value.replace("$$", "$") for key, value in env.items() if key != "APP_KEY"}
    if slug == "fly":
        return tomllib.loads(document)["env"]
    [app] = [item for item in json.loads(document)["items"] if item["kind"] == "Deployment"]
    env = app["spec"]["template"]["spec"]["containers"][0]["env"]
    assert [item["name"] for item in env if "valueFrom" in item] == ["APP_KEY"], env
    return {item["name"]: item["value"].replace("$$", "$") for item in env if "value" in item}


def check(cli, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci")

    def run(folder, *args, error=None, names=None):
        proc = subprocess.run([cli, *args], cwd=folder, env=env, capture_output=True, timeout=60)
        assert (proc.returncode == 0) == (error is None), proc
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, proc
            assert names is None or names in proc.stdout.decode(), proc
            return None
        return doc["result"]

    def project(name, packages, source):
        folder = root / name
        folder.mkdir()
        (folder / "kscript.json").write_text('{"schemaVersion":1,"dependencies":{}}', encoding="utf-8")
        for package in packages:
            run(folder, "lib", "add", package)
        (folder / "web.kscript").write_text("echo 'site'\n", encoding="utf-8")
        (folder / "environments.kscript").write_text(source, encoding="utf-8")
        run(folder, "deploy", "--lock")
        return folder

    for slug, settings in SETTINGS.items():
        package = "kscript/" + slug
        given = f'variables: {{GREETING: {text(VALUE)}}}' if slug in CARRIES else ""
        values = f'set: {{GREETING: {text(VALUE)}}}, ' if slug in CARRIES else ""
        old = project(f"{slug}-registered", [package], (
            f'import "{package}" as environment\n'
            f'environment {{ name: "staging", {settings}, {PORT[slug]}: 8081{EXTRA.get(slug, "")}{given and ", " + given} }}\n'))
        new = project(f"{slug}-listed", ["kscript/run", package], (
            'import "kscript/run" as environment\n'
            f'import "{package}" as target\n'
            'environment staging {\n'
            '    run(as: site, entry: "web.kscript", port: 8081, restart: "unless-stopped")\n'
            f'    env({values}require: ["APP_KEY"])\n'
            f'    deploy(to: target({settings}))\n'
            '}\n'))
        plan = run(new, "deploy", "--env", "staging", "--plan")
        assert plan == run(old, "deploy", "--env", "staging", "--plan"), slug
        assert plan["program"] == PROGRAMS[slug], slug
        if slug in CARRIES:
            assert carried(slug, plan["input"]) == {"KSCRIPT_ENV": "prod", **VARIABLES}, plan
        [target] = run(new, "deploy", "--list")["targets"]
        assert target["provider"] == "kscript/run", target
        # The launch preview still accepts a block that also deploys.
        run(new, "run", "--env", "staging", "--plan")
        # Execution keeps the exact executable and per-variable grants.
        mock = root / slug / PROGRAMS[slug]
        mock.parent.mkdir()
        mock.write_text("#!/usr/bin/python3 -I\nimport sys\nsys.stdin.read()\n", encoding="utf-8")
        mock.chmod(0o700)
        grants = [arg for key in plan["required"] for arg in ("--pass-env", key)]
        if plan["required"]:
            run(new, "deploy", "--env", "staging", "--exec", str(mock), error="KS_GRANT")
        env.update(dict.fromkeys(plan["required"], "fixture"))
        assert run(new, "deploy", "--env", "staging", "--exec", str(mock), *grants)["code"] == 0
        # Editing the destination drifts the command lock.
        source = (new / "environments.kscript").read_text(encoding="utf-8")
        (new / "environments.kscript").write_text(source + "// changed\n", encoding="utf-8")
        run(new, "deploy", "--env", "staging", "--exec", str(mock), *grants, error="KS_LOCK_DRIFT")
    # A value or a required name that a target cannot send stops the plan and is named.
    for slug, declared in (
            ("fly", 'require: ["LOST_KEY"]'), ("kubernetes", 'require: ["LOST_KEY"]'),
            ("systemd", 'require: ["LOST_KEY"]'), ("systemd", 'set: {LOST_KEY: "one"}'), ("server", 'set: {LOST_KEY: "one"}')):
        folder = root / f"{slug}-listed"
        before = (folder / "environments.kscript").read_text(encoding="utf-8")
        cases = before.split("    env(", 1)
        (folder / "environments.kscript").write_text(
            f"{cases[0]}    env({declared})\n{cases[1].split(chr(10), 1)[1]}", encoding="utf-8")
        run(folder, "deploy", "--lock")
        run(folder, "deploy", "--env", "staging", "--plan", error="KS_THROW", names="LOST_KEY" if slug != "server" else None)
        (folder / "environments.kscript").write_text(before, encoding="utf-8")
    print(f"{len(SETTINGS)} destinations matched their registrations and dispatched to mocks.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]).resolve(strict=True), Path(tmp).resolve())
