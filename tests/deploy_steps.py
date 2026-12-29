"""Run a container deployment of kscript/server end to end with disposable stand-ins for Docker, rsync and ssh.

Run with python3 -B tests/deploy_steps.py /path/to/kscript. It needs a compiler that runs plans with
several steps (the release after 0.13.0). An older one still plans, and refuses to run it."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


SECRETS = {"GHCR_TOKEN": "fixture-token-never-print", "DATABASE_URL": "fixture-database-never-print",
           "DEPLOY_SSH_KEY": "fixture-key-never-print\n"}
VALUES = {**SECRETS, "GHCR_USER": "acme-bot", "DEPLOY_HOST": "stage.example.org", "DEPLOY_RELEASE": "0123abcd",
          "DEPLOY_KNOWN_HOSTS": "stage.example.org ssh-ed25519 AAAA\n"}
DIGEST = "sha256:" + "d" * 64
SETTINGS = '''folder: "/srv/shop", access: server.Access(), health: "/health", networks: ["edge"],
        build: server.Build(
            repository: "ghcr.io/acme/shop", entry: "web.kscript",
            base: "docker.io/library/debian@sha256:" + "a"->repeat(64),
            compiler: {version: "0.14.0", sha256: "c"->repeat(64)}
        ),
        registry: server.Registry(pull: true), variables: ["DATABASE_URL"]'''
# Records what it was given, and the files that its arguments point to.
FAKE = '''#!/usr/bin/python3 -I
import json, os, sys
line = " ".join(sys.argv[1:])
files = {}
for word in line.replace('"', " ").replace("=", " ").split():
    if os.path.isfile(word) and "kscript" in word:
        files[word] = [open(word).read(), oct(os.stat(word).st_mode & 0o777)]
with open(LOG, "a") as out:
    out.write(json.dumps({"program": os.path.basename(sys.argv[0]), "args": sys.argv[1:],
        "input": sys.stdin.read(), "env": sorted(os.environ), "files": files}) + "\\n")
if os.path.exists(LOG + ".fail") and open(LOG + ".fail").read() in line:
    sys.exit(7)
if "inspect" in sys.argv:
    print(DIGEST)
'''


def check(cli, root):
    project, log = root / "project", root / "log"
    project.mkdir()
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci", **VALUES, DEPLOY_ROOT=str(project))

    def run(*args, error=None, **changes):
        done = subprocess.run([cli, *args], cwd=project, env={**env, **changes}, capture_output=True, timeout=60)
        for secret in SECRETS.values():
            assert secret.strip().encode() not in done.stdout + done.stderr
        doc = json.loads(done.stdout)
        if error:
            assert done.returncode and doc["diagnostics"][0]["code"] == error, done
            return None
        assert done.returncode == 0, done
        return doc["result"]

    def calls():
        lines = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        log.unlink(missing_ok=True)
        return lines

    (project / "kscript.json").write_text('{"schemaVersion":1,"dependencies":{}}', encoding="utf-8")
    (project / "web.kscript").write_text("echo 'site'\n", encoding="utf-8")
    for package in ("kscript/run", "kscript/server"):
        run("lib", "add", package)
    (project / "environments.kscript").write_text(
        'import "kscript/run" as environment\nimport "kscript/server" as server\n'
        'environment staging {\n'
        '    run(as: site, entry: "web.kscript", port: 8080)\n'
        '    env(require: ["DATABASE_URL"])\n'
        f'    deploy(to: server(project: "shop", {SETTINGS}))\n'
        '}\n', encoding="utf-8")
    run("deploy", "--lock")
    plan = run("deploy", "--env", "staging", "--plan")
    assert [step["program"] for step in plan["steps"]] == ["docker", "docker", "docker", "docker", "ssh"]
    if "exec" not in plan:
        print("::warning title=Skipped test::Skipped execution: this compiler does not run plans with several steps yet.")
        return
    assert plan["exec"] == ["docker", "ssh"] and set(plan["passEnv"]) == {*VALUES, "DEPLOY_ROOT"}
    grants = []
    for name in plan["exec"]:
        fake = root / name
        fake.write_text(FAKE.replace("LOG", json.dumps(str(log))).replace("DIGEST", json.dumps(DIGEST)), encoding="utf-8")
        fake.chmod(0o700)
        grants += ["--exec", str(fake)]
    names = [arg for name in plan["passEnv"] for arg in ("--pass-env", name)]
    command = ["deploy", "--env", "staging"]
    # Every grant is needed before anything starts, and production has no such command.
    run(*command, *grants[:2], *names, error="KS_GRANT")
    run(*command, *grants, *names[2:], error="KS_GRANT")
    run(*command, *grants, *names, error="KS_TOOL_ENVIRONMENT", KSCRIPT_ENV="prod")
    assert calls() == []

    result = run(*command, *grants, *names)
    assert result["code"] == 0 and len(result["steps"]) == 5
    login, build, push, inspect, ssh = calls()
    assert login["input"] == SECRETS["GHCR_TOKEN"] and "--password-stdin" in login["args"]
    assert build["args"][-1] == str(project) and "kscript" in build["input"]
    assert "ghcr.io/acme/shop:0123abcd" in build["args"] and "ghcr.io/acme/shop:0123abcd" in push["args"]
    # One private folder for all Docker commands, gone afterwards.
    configs = {call["args"][1] for call in (login, build, push, inspect)}
    assert len(configs) == 1 and not Path(configs.pop()).exists()
    request = json.loads(ssh["input"])
    assert request["name"] == "shop" and request["images"] == {"worker": "ghcr.io/acme/shop@" + DIGEST}
    assert request["values"] == {"DATABASE_URL": SECRETS["DATABASE_URL"]}
    assert request["registry"] == {"host": "ghcr.io", "user": "acme-bot", "token": SECRETS["GHCR_TOKEN"]}
    assert ssh["args"][-2] == VALUES["DEPLOY_HOST"]
    assert sorted(content for content, _ in ssh["files"].values()) == sorted([VALUES["DEPLOY_SSH_KEY"], VALUES["DEPLOY_KNOWN_HOSTS"]])
    assert {mode for _, mode in ssh["files"].values()} == {"0o600"} and not any(Path(name).exists() for name in ssh["files"])
    for call in (login, build, push, inspect, ssh):
        assert not set(VALUES) & set(call["env"])
        assert not any(secret.strip() in arg for secret in SECRETS.values() for arg in call["args"])
    # A push that fails never reaches the server.
    Path(str(log) + ".fail").write_text("push")
    run(*command, *grants, *names, error="KS_COMMAND_EXIT")
    assert [call["program"] for call in calls()] == ["docker", "docker", "docker"]
    print("A container deployment ran 5 steps with stand-ins and stopped at a failed push.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    if os.name != "posix":
        raise SystemExit("The stand-ins need Linux or macOS")
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]).resolve(strict=True), Path(tmp).resolve())
