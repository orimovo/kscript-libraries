"""Compare `deploy(to: provider(...))` in a run environment with the provider's own registration."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


# Provider settings shared by both spellings. The run block supplies the name and site port.
SETTINGS = {
    "docker": 'image: "registry.example.org/acme/shop@sha256:" + "a"->repeat(64)',
    "fly": 'app: "acme-shop-stage", region: "lhr", image: "registry.fly.io/acme-shop-stage@sha256:" + "a"->repeat(64), health: "/up", volume: "shop_data"',
    "kubernetes": 'context: "test-cluster", namespace: "acme-stage", app: "shop", image: "ghcr.io/acme/shop@sha256:" + "b"->repeat(64), host: "shop.example.org", tlsSecret: "shop-tls", health: "/up", secrets: ["APP_KEY"]',
    "server": 'host: "stage.example.org", folder: "/srv/shop", image: "registry.example.org/acme/shop@sha256:" + "a"->repeat(64), health: "/health", secrets: ["APP_KEY"]',
    "systemd": 'host: "stage.example.org", folder: "/srv/shop", release: "0123456789ab", unit: "shop", health: "/health", secrets: ["APP_KEY"]',
}
# Docker reads the restart policy from the run setup.
EXTRA = {"docker": ', restart: "unless-stopped"'}
PORT = {"docker": "port", "fly": "port", "kubernetes": "port", "server": "sitePort", "systemd": "sitePort"}
PROGRAMS = {"server": "ssh", "systemd": "ssh", "fly": "flyctl", "kubernetes": "kubectl", "docker": "docker"}


def check(cli, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci")

    def run(folder, *args, error=None):
        proc = subprocess.run([cli, *args], cwd=folder, env=env, capture_output=True, timeout=60)
        assert (proc.returncode == 0) == (error is None), proc
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, proc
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
        old = project(f"{slug}-registered", [package], (
            f'import "{package}" as environment\n'
            f'environment {{ name: "staging", {settings}, {PORT[slug]}: 8081{EXTRA.get(slug, "")} }}\n'))
        new = project(f"{slug}-listed", ["kscript/run", package], (
            'import "kscript/run" as environment\n'
            f'import "{package}" as target\n'
            'environment staging {\n'
            '    run(as: site, entry: "web.kscript", port: 8081, restart: "unless-stopped")\n'
            f'    deploy(to: target({settings}))\n'
            '}\n'))
        plan = run(new, "deploy", "--env", "staging", "--plan")
        assert plan == run(old, "deploy", "--env", "staging", "--plan"), slug
        assert plan["program"] == PROGRAMS[slug], slug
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
    print(f"{len(SETTINGS)} destinations matched their registrations and dispatched to mocks.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]).resolve(strict=True), Path(tmp).resolve())
