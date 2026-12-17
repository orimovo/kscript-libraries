"""Locked plans, missing and invalid variables, denied grants and the deploy executable.
A fake `ssh` stands in for the connection. No host, key or secret is real."""

import argparse
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
from contextlib import redirect_stderr


PACKAGE = Path(__file__).resolve().parents[1]
SERVER = PACKAGE.parent / "kscript-server"
EXECUTABLE = PACKAGE / "deploy/kscript-docs-deploy"
NAMES = ["KSCRIPT_DOCS_DIGEST", "KSCRIPT_DOCS_FOLDER", "KSCRIPT_DOCS_HOST",
         "KSCRIPT_DOCS_IMAGE", "KSCRIPT_DOCS_REGISTRY", "KSCRIPT_DOCS_USER"]
# Distinct, recognisable fake values so a leak is easy to find.
VALUES = {
    "KSCRIPT_DOCS_HOST": "needle-host.example.org", "KSCRIPT_DOCS_USER": "needle-user",
    "KSCRIPT_DOCS_FOLDER": "/srv/needle-folder", "KSCRIPT_DOCS_REGISTRY": "needle-registry.example.org",
    "KSCRIPT_DOCS_IMAGE": "needle/site", "KSCRIPT_DOCS_DIGEST": "sha256:" + "a" * 64,
}


def load():
    loader = importlib.machinery.SourceFileLoader("docs_deploy", str(EXECUTABLE))
    spec = importlib.util.spec_from_loader("docs_deploy", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def project(root, binary):
    app = root / "app"
    app.mkdir()
    readme = (PACKAGE / "README.md").read_text()
    source = readme.split("```kscript\n", 1)[1].split("\n```", 1)[0]
    block = ('fn staging(): environment.Site => environment.block(name: "staging", sitePort: 8081)\n'
             'environment { name: "staging", sitePort: 8081 }\nenvironment { name: "production", parent: staging() }\n')
    (app / "environments.kscript").write_text('import "kscript/docs-site" as environment\n' + block)
    (app / "main.test.kscript").write_text(source + "\necho plan.program\necho plan.args->join('|')\necho plan.input\n")
    return app


def check(binary, root):
    module = load()
    app = project(root, binary)
    base = {k: v for k, v in os.environ.items() if not k.startswith("KSCRIPT_") or k == "KSCRIPT_CATALOG"}
    env = dict(base, KSCRIPT_ENV="ci", KSCRIPT_HOME=str(root / "config"))
    secret = {**env, **VALUES}

    def cli(*args, error=None, variables=env, **kwargs):
        proc = subprocess.run([binary, *args], cwd=app, env=variables, timeout=120, capture_output=True, **kwargs)
        out = proc.stdout + proc.stderr
        # No value of any variable may ever appear in output, a plan or a lock.
        assert not any(v.encode() in out for v in VALUES.values()), out
        assert (proc.returncode == 0) == (error is None), proc
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, doc
        else:
            return doc["result"]

    for name in ("kscript/server", "kscript/docs-site"):
        cli("lib", "add", name)
    # Planning. The values are set in the environment, and still never appear.
    cli("deploy", "--lock", variables=secret)
    lock = (app / "kscript.command-deploy.lock").read_bytes()
    assert not any(v.encode() in lock for v in VALUES.values())
    plan = cli("deploy", "--env", "staging", "--plan", variables=secret)
    assert plan["program"] == "kscript-docs-deploy" and plan["required"] == NAMES and set(plan) == {"args", "input", "program", "required"}
    assert plan["args"] == module.template("staging"), "the executable and the server plan must agree"
    request = json.loads(plan["input"])
    assert request["folder"] == module.FOLDER and request["image"] == module.IMAGE
    assert request["action"] == "deploy" and request["secrets"] == [] and request["name"] == "staging"
    production = cli("deploy", "--env", "production", "--plan")
    assert production["args"] == module.template("production")
    assert json.loads(production["input"])["sitePort"] == 8081, "a child keeps its parent's port"
    for bad in ('name: "../x"', 'name: "staging", sitePort: 70000', 'name: "staging", health: "/x;id"',
                'name: "staging", keep: 0', 'name: "root user"'):
        (app / "bad.kscript").write_text('import "kscript/docs-site" as environment\nlet t = environment { %s }\n' % bad)
        proc = subprocess.run([binary, "check", "bad.kscript", "--env", "ci"], cwd=app, env=env,
                              capture_output=True, timeout=120)
        assert proc.returncode != 0 or subprocess.run([binary, "run", "bad.kscript", "--env", "ci"], cwd=app, env=env,
                                                      capture_output=True, timeout=120).returncode != 0, bad
    (app / "bad.kscript").unlink()

    # Denied grants and missing variables, with the real host command and a mock executable.
    mock = root / "kscript-docs-deploy"
    mock.write_text('#!/usr/bin/python3 -I\nimport sys\nopen("received.txt", "x").write("ran")\n')
    mock.chmod(0o700)
    grants = [arg for key in NAMES for arg in ("--pass-env", key)]
    execute = ["deploy", "--env", "staging", "--exec", str(mock)]
    cli(*execute, error="KS_GRANT", variables=secret)
    cli(*execute, *grants[:-2], error="KS_GRANT", variables=secret)
    cli(*execute, *grants, "--pass-env", "KSCRIPT_DOCS_DOMAIN", error="KS_GRANT", variables=secret)
    wrong = root / "other-program"
    wrong.write_bytes(mock.read_bytes())
    wrong.chmod(0o700)
    cli("deploy", "--env", "staging", "--exec", str(wrong), *grants, error="KS_GRANT", variables=secret)
    for key in NAMES:
        cli(*execute, *grants, error="KS_ENV_MISSING", variables={**secret, key: ""})
        without = dict(secret)
        del without[key]
        cli(*execute, *grants, error="KS_ENV_MISSING", variables=without)
    assert not (app / "received.txt").exists()
    assert cli(*execute, *grants, variables=secret)["code"] == 0

    # The executable. A recording runner stands in for ssh.
    argv = module.template("staging")
    body = plan["input"]
    calls = []

    def runner(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    def go(args=argv, request=body, environ=VALUES, run=runner):
        err = io.StringIO()
        with redirect_stderr(err):
            code = module.main(args, dict(environ), request, run)
        return code, err.getvalue()

    code, err = go()
    assert code == 0 and err == "" and len(calls) == 1
    command, kwargs = calls[0]
    assert command[0] == "/usr/bin/ssh" and kwargs["env"] == {} and kwargs["check"] is False
    assert command[-2:] == ["needle-host.example.org", module.RECEIVER]
    assert "needle-user" in command and "docs-host.invalid" not in command and "docs-user" not in command
    assert "StrictHostKeyChecking=yes" in command and "GlobalKnownHostsFile=/dev/null" in command
    assert "UpdateHostKeys=no" in command and "ForwardAgent=no" in command
    assert not any("StrictHostKeyChecking=no" in a for a in command)
    sent = json.loads(kwargs["input"])
    assert sent["folder"] == "/srv/needle-folder"
    assert sent["image"] == "needle-registry.example.org/needle/site@sha256:" + "a" * 64
    assert sent["secrets"] == [] and sent["action"] == "deploy"

    def refused(code_name, **kwargs):
        before = len(calls)
        code, err = go(**kwargs)
        assert code == 2 and len(calls) == before, (code_name, kwargs)
        assert json.loads(err)["diagnostics"] == [{"code": code_name}], (code_name, kwargs.get("environ"), err)
        assert not any(v in err for v in VALUES.values())

    for key in NAMES:
        refused("KS_DOCS_ENV_MISSING", environ={k: v for k, v in VALUES.items() if k != key})
        refused("KS_DOCS_ENV_MISSING", environ={**VALUES, key: ""})
    invalid = {
        "KSCRIPT_DOCS_HOST": ["a", "-oProxyCommand=id", "a..b", "a@b.example.org", "a b.example.org", "A.example.org",
                              "x" * 254 + ".org", "a.b\n"],
        "KSCRIPT_DOCS_USER": ["root", "x@y", "-R", "A", "a b"],
        "KSCRIPT_DOCS_FOLDER": ["srv", "/", "/a/../b", "/a//b", "/a b", "/a;id", "/x\n"],
        "KSCRIPT_DOCS_REGISTRY": ["localhost", "a b.example.org", "-x.example.org", "r.example.org/x"],
        "KSCRIPT_DOCS_IMAGE": ["Site", "a/../b", "a:b", "a b", "../x", "a//b"],
        "KSCRIPT_DOCS_DIGEST": ["sha256:" + "a" * 63, "sha256:" + "A" * 64, "md5:" + "a" * 32, "a" * 64, "sha256:" + "a" * 64 + "\n"],
    }
    for key, values in invalid.items():
        for value in values:
            refused("KS_DOCS_ENV_INVALID", environ={**VALUES, key: value})
    # Any other plan is refused before the variables are read.
    refused("KS_DOCS_PLAN", args=[*argv, "-oProxyCommand=id"])
    refused("KS_DOCS_PLAN", args=[a.replace("StrictHostKeyChecking=yes", "StrictHostKeyChecking=no") for a in argv])
    refused("KS_DOCS_PLAN", args=[a.replace("UpdateHostKeys=no", "UpdateHostKeys=yes") for a in argv])
    refused("KS_DOCS_PLAN", args=[a.replace("/etc/kscript/ssh/staging", "/tmp/x") for a in argv])
    refused("KS_DOCS_PLAN", args=[a.replace("docs-host.invalid", "evil.example.org") for a in argv])
    refused("KS_DOCS_PLAN", args=[])
    for change in ({"action": "rollback"}, {"secrets": ["X"]}, {"folder": "/x"}, {"image": "x"}, {"name": "other"}, {"version": 2}):
        refused("KS_DOCS_PLAN", request=json.dumps({**json.loads(body), **change}))
    refused("KS_DOCS_PLAN", request="{")
    refused("KS_DOCS_PLAN", request="[]")
    # The connection failing is a failure, and no output is printed.
    code, err = go(run=lambda command, **kw: subprocess.CompletedProcess(command, 255))
    assert code == 1 and err == ""

    def hang(command, **kw):
        raise subprocess.TimeoutExpired(command, 300)

    code, err = go(run=hang)
    assert code == 1 and json.loads(err)["diagnostics"] == [{"code": "KS_DOCS_SSH"}]
    assert not any(v in err for v in VALUES.values())
    # A host-key mismatch makes ssh fail the same way. Strict checking is in the command, shown above.
    print(f"docs-site passed locked plans, {len(NAMES) * 4 + sum(map(len, invalid.values()))} refused values, "
          "denied grants and the executable against a fake ssh.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check(args.kscript.resolve(strict=True), Path(tmp).resolve())
