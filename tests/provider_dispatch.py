"""Exercise all command providers together using only disposable Linux executables."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


PROVIDER_ROOT = Path(__file__).resolve().parents[1] / "providers"
PROVIDERS = """docker server docs-site systemd fly kubernetes backups caddy lets-encrypt nginx
static-site mailpit mariadb meilisearch mysql postgres redis-provider rustfs valkey""".split()
PROGRAMS = {"docs-site": "kscript-docs-deploy", "server": "ssh", "systemd": "ssh", "fly": "flyctl", "static-site": "rsync", "kubernetes": "kubectl"}
SECRET = "fixture-value-never-print"


def registration(slug):
    doc = (PROVIDER_ROOT / f"kscript-{slug}" / "README.md").read_text(encoding="utf-8")
    start = f'import "kscript/{slug}" as environment'
    block = doc.split(start, 1)[1].split("= environment {", 1)[1].split("\n```", 1)[0]
    block = block.split("\nlet ", 1)[0]
    return start + "\n" + "environment {" + block.replace('name: "staging"', f'name: "{slug}"') + "\n"


def check(cli, root):
    available = {path.name.removeprefix("kscript-") for path in PROVIDER_ROOT.glob("kscript-*")}
    assert available == set(PROVIDERS), available.symmetric_difference(PROVIDERS)
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci", NEVER_PASS=SECRET)
    receipt = root / "received.json"

    def run(*args, error=None, **variables):
        proc = subprocess.run([cli, *args], cwd=root, env={**env, **variables},
                              capture_output=True, timeout=60)
        assert SECRET.encode() not in proc.stdout + proc.stderr
        assert (proc.returncode == 0) == (error is None), proc
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, proc
            assert not receipt.exists()
        else:
            return doc["result"]

    folder = root / "environments"
    folder.mkdir()
    run("lib", "add", "kscript/service-plan")
    for slug in PROVIDERS:
        run("lib", "add", "kscript/" + slug)
        path = root / "environments.kscript" if slug == "docker" else folder / f"{slug}.kscript"
        path.write_text(registration(slug), encoding="utf-8")
    targets = run("deploy", "--list")["targets"]
    assert [(t["name"], t["provider"]) for t in targets] == [
        (name, "kscript/" + name) for name in sorted(PROVIDERS)]
    run("deploy", "--plan", error="KS_COMMAND_AMBIGUOUS")
    run("deploy", "--env", "unknown", error="KS_COMMAND_TARGET")
    run("deploy", "--list", error="KS_TOOL_ENVIRONMENT", KSCRIPT_ENV="prod")
    run("deploy", "--lock")
    for slug in PROVIDERS:
        command = ["deploy", "--env", slug]
        plan = run(*command, "--plan")
        program = PROGRAMS.get(slug, "docker")
        assert plan["program"] == program and plan["args"], slug
        if slug == "static-site":
            # No input, and its variables are filled into the arguments. Its own check runs it.
            continue
        assert plan["input"], slug
        mock = root / program
        mock.write_text("""#!/usr/bin/python3 -I
import json, os, sys
assert "NEVER_PASS" not in os.environ
with open("received.json", "x") as out:
    json.dump([sys.argv[1:], sys.stdin.read(), sorted(k for k, v in os.environ.items()
               if v == "fixture-value-never-print")], out)
""", encoding="utf-8")
        mock.chmod(0o700)
        execute = [*command, "--exec", mock]
        needed = plan["required"]
        grants = [arg for key in needed for arg in ("--pass-env", key)]
        variables = dict.fromkeys(needed, SECRET)
        run(*execute, *grants, "--pass-env", "EXTRA", error="KS_GRANT", **variables)
        wrong = root / "wrong-program"
        wrong.write_bytes(mock.read_bytes())
        wrong.chmod(0o700)
        run(*command, "--exec", wrong, *grants, error="KS_GRANT", **variables)
        if needed:
            run(*execute, error="KS_GRANT", **variables)
            run(*execute, *grants, error="KS_ENV_MISSING", **dict.fromkeys(needed, ""))
        assert run(*execute, *grants, **variables)["code"] == 0
        assert json.loads(receipt.read_text()) == [plan["args"], plan["input"], sorted(needed)]
        receipt.unlink()
    path.write_text(registration(slug) + "// modified\n", encoding="utf-8")
    run("deploy", "docker", "--plan", error="KS_LOCK_DRIFT")
    path.write_text(registration("docker"), encoding="utf-8")
    run("deploy", "--list", error="KS_COMMAND_CONFLICT")
    print(f"Checked discovery, locks, plans, grants and mock dispatch for {len(targets)} providers.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]).resolve(strict=True), Path(tmp).resolve())
