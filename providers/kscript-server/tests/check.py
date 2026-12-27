"""Locked server plans and local recovery tests. No SSH connection or real command grant."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch


PACKAGE = Path(__file__).resolve().parents[1]


def planner(binary, app, native):
    package = "kscript/server"
    shutil.copytree(PACKAGE, app / PACKAGE.name)
    dep = {package: {"path": PACKAGE.name, "labels": ["dev", "ci"]}}
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": dep}))
    entry = app / "main.test.kscript"
    source = (PACKAGE / "README.md").read_text().split("```kscript\n", 1)[1].split("\n```", 1)[0]
    env = dict(os.environ, KSCRIPT_ENV="ci", KSCRIPT_HOME=str(app / "config"), APP_KEY="never-emit")

    def cli(cmd, *args, code=None):
        lock = [] if cmd == "lock" else ["--locked"]
        p = subprocess.run([binary, cmd, entry.name, *args, "--env", "ci", *lock], cwd=app, env=env,
                           timeout=120, capture_output=True)
        assert b"never-emit" not in p.stdout + p.stderr
        result = json.loads(p.stdout)
        if code:
            assert p.returncode and result["diagnostics"][0]["code"] == code, (result, entry.read_text())
        else:
            assert p.returncode == 0, result
            return result["result"]

    entry.write_text(source + '''
assert(plan.program == "ssh" and plan.required == [])
assert(plan->keys()->sortBy(fn(key) => key) == ["args", "input", "program", "required"])
echo plan.args->join("|")
echo plan.input
let prior = environment {
    name: "staging", host: "stage.example.org", folder: "/srv/shop",
    port: 2222, user: "deploy", action: "rollback"
}
let rollback = environment.deploy("staging", prior)
assert(rollback.args->contains("2222") and rollback.args->contains("deploy"))
echo rollback.input
''')
    cli("lock")
    cli("check")
    assert cli("tree", "--why", package)["effectiveGrants"] == []
    out = cli("run")["output"]
    argv, request, rollback = out.splitlines()
    assert argv.split("|") == [
        "-F", "/dev/null", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
        "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "PreferredAuthentications=publickey",
        "-o", "IdentityFile=/etc/kscript/ssh/staging/identity",
        "-o", "StrictHostKeyChecking=yes", "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", "UserKnownHostsFile=/etc/kscript/ssh/staging/known_hosts", "-o", "UpdateHostKeys=no",
        "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes", "-p", "22", "-l", "ubuntu",
        "--", "stage.example.org", "/usr/local/libexec/kscript-server",
    ]
    assert json.loads(rollback)["action"] == "rollback" and json.loads(rollback)["image"] == ""
    data = json.loads(request)
    assert data == {
        "name": "staging", "folder": "/srv/shop", "version": 1, "action": "deploy",
        "sitePort": 8080, "health": "/health", "keep": 3, "wait": 60, "secrets": ["APP_KEY"],
        "restart": "unless-stopped", "image": "registry.example.org/acme/shop@sha256:" + "a" * 64,
    }
    if native:
        exe = app / ("probe.exe" if os.name == "nt" else "probe")
        cli("build", "--out", exe)
        p = subprocess.run([exe], cwd=app, env=env, timeout=30, capture_output=True)
        assert p.returncode == 0 and p.stdout.decode().splitlines() == out.splitlines(), p

    invalid = {
        "name": ["../wrong", "-o"], "host": ["", "-oProxyCommand=id", "a..b", "a@b", "a\nb", "x" * 254],
        "user": ["root", "x@y", "-R"], "port": [0, 65536], "sitePort": [-1, 0, 65536],
        "folder": ["", "/", "a/b", "/../etc", "/a;id", "/a//b", "/foo%H", "/x\n"],
        "health": ["//host", "/../a", "/x?q=y", "/x;id"], "restart": ["always;id"],
        "secrets": [["APP_KEY=bad"], ["PATH"], ["a"], ["1APP"], ["A", "A"], ["K" * 129]],
        "keep": [0, 33], "wait": [0, 91], "action": ["rollback", "deploy;id"],
        "image": ["", "repo:latest", "site@sha256:" + "1" * 64, data["image"] + "f",
                  data["image"].replace("shop", "../shop"), data["image"].replace("shop", "shop:dev")],
    }
    for field, values in invalid.items():
        for value in values:
            val = json.dumps(value)
            entry.write_text(source + f'\necho environment.deploy("staging", target->set("{field}", {val}))')
            code = {"port": "KS_PORT", "keep": "KS_REFINEMENT", "wait": "KS_REFINEMENT"}.get(field, "KS_THROW")
            if field == "sitePort" and value != 0:
                code = "KS_REFINEMENT"
            if field == "action" and value != "rollback":
                code = "KS_ENUM"
            cli("run", code=code)
    installing(cli, entry, source, data)
    # An undeclared key is rejected by 0.7.0 and dropped by later compilers; it must never reach the plan.
    entry.write_text(source + '''
let extra = environment.deploy("staging", target->set("command", "id")) catch Deployment => plan
assert(extra == plan)
echo "dropped"
''')
    assert cli("run")["output"].splitlines()[-1] == "dropped"
    for call, code in [
        ('environment.deploy("other", target)', "KS_THROW"),
        ('environment.block("x", "example.org", "/srv/shop")', "KS_THROW"),
        ('environment.request(target)', "KS_PRIVATE"),
        ('hostProcess(["ssh"])', "KS_CALL"),
    ]:
        entry.write_text(source + "\necho " + call)
        cli("run" if code == "KS_THROW" else "check", code=code)
    print(f"server passed locked VM{' and standalone' if native else ''}, "
          f"rejected {4 + sum(map(len, invalid.values()))} invalid inputs.")
    return data


def installing(cli, entry, source, request):
    """The printed steps that install the receiver. Only their first checks run here, in a folder."""
    def printed(more):
        entry.write_text(source + "\n" + more + "\n")
        return cli("run")["output"]

    def policy_of(text):
        return json.loads(text.split("<<'KSCRIPT_POLICY'\n", 1)[1].split("\nKSCRIPT_POLICY\n", 1)[0])

    sys.path.insert(0, str(PACKAGE / "remote"))
    if os.name != "nt":
        import receiver
    version = json.loads((PACKAGE / "kscript.json").read_text())["version"]
    single = printed('echo environment.receiver(target)')
    containers = printed('let many = environment { name: "shop", folder: "/srv/shop", access: environment.Access(), '
                         'image: target.image, sitePort: 8080, health: "/health", secrets: ["APP_KEY"] }\n'
                         'echo environment.receiver(many)\n'
                         'echo environment.policy(many)')
    containers, _, policy = containers.rstrip("\n").rpartition("\n")
    for text in (single, containers):
        first = text.splitlines()[0]
        assert first.startswith("#") and "read" in first.lower(), first
        # The release whose receiver to copy is this one.
        assert f"server/v{version}" in text, text
        lowered = text.lower()
        assert "private key" not in lowered and "password" not in lowered and "root@" not in lowered, text
        # The receiver beside the lines is used, wherever they are run from. No file is written over.
        assert '"$(dirname "$0")/receiver.py"' in text and " receiver.py /usr" not in text, text
        assert "sudo tee" not in text, text
        if os.name != "nt":
            subprocess.run(["sh", "-n"], input=text.encode(), check=True)
    # What the key may run names the application when there is one policy for each.
    assert "kscript-server --name shop" in containers
    assert "--name" not in single and "/etc/kscript/server.json" in single
    one = policy_of(single)
    assert one["approved"] == [request["image"]] and "/etc/kscript/server/shop.json" in containers
    assert policy_of(containers) == json.loads(policy)
    if os.name != "nt":
        receiver.validate(one)
        # The receiver takes what the deployment sends under this policy.
        assert all(one[key] == request[key] for key in receiver.FIELDS)
        receiver.validate_stack(policy_of(containers))
        stops_before_replacing(single, "/etc/kscript/server.json")
        stops_before_replacing(containers, "/etc/kscript/server/shop.json")
    for call, code in [
        ('environment.receiver(target->set("action", "rollback")->set("image", ""))', "KS_THROW"),
        ('environment.receiver(target->set("user", "root"))', "KS_THROW"),
        ('environment.receiver(target->set("folder", "/srv/$(id)"))', "KS_THROW"),
        ('environment.receiver(target->set("name", "a;id"))', "KS_THROW"),
    ]:
        entry.write_text(source + "\necho " + call + "\n")
        cli("run", code=code)


def stops_before_replacing(text, policy):
    """The lines up to the first change, with the folders of the server moved into a disposable one."""
    checks = text.split("\n# 1.", 1)[0]
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        beside, elsewhere = root / "beside", root / "elsewhere"
        for folder in (beside, elsewhere):
            folder.mkdir()
        installed, rules = root / "usr/local/libexec/kscript-server", root / policy.lstrip("/")
        for path in (installed, rules):
            path.parent.mkdir(parents=True, exist_ok=True)
        moved = checks.replace("/etc/kscript", f"{root}/etc/kscript").replace("/usr/local/libexec", f"{root}/usr/local/libexec")
        lines = [line for line in moved.splitlines() if not line.startswith("/usr/bin/")]
        # `sudo` runs the command as this account.
        stands = 'sudo() { [ "$1" = -v ] || "$@"; }\n'
        (beside / "steps.sh").write_text(stands + "\n".join(lines) + "\n")
        wanted = policy_text(text)
        (beside / "receiver.py").write_text("the receiver\n")
        (elsewhere / "receiver.py").write_text("another file\n")

        def run():
            return subprocess.run(["sh", str(beside / "steps.sh")], cwd=elsewhere, capture_output=True, timeout=30)

        assert run().returncode == 0, run()
        assert not installed.exists() and not rules.exists()
        # A sudo that fails stops the lines, so it never reads as "no file there".
        (beside / "steps.sh").write_text('sudo() { return 1; }\n' + "\n".join(lines) + "\n")
        assert run().returncode != 0
        (beside / "steps.sh").write_text(stands + "\n".join(lines) + "\n")
        installed.write_text("the receiver\n")
        rules.write_text(wanted)
        assert run().returncode == 0, run()
        for path, content in ((installed, "an older receiver\n"), (rules, "{}\n")):
            before = path.read_text()
            path.write_text(content)
            done = run()
            assert done.returncode != 0 and str(path).encode() in done.stderr, done
            assert path.read_text() == content
            path.write_text(before)
        (beside / "receiver.py").unlink()
        assert run().returncode != 0


def policy_text(text):
    return text.split("<<'KSCRIPT_POLICY'\n", 1)[1].split("\nKSCRIPT_POLICY\n", 1)[0] + "\n"


def refused(call, *args, **kwargs):
    try:
        call(*args, **kwargs)
    except (ValueError, OSError, subprocess.SubprocessError):
        return
    raise AssertionError("Expected refusal")


def recovery(folder, request):
    sys.path.insert(0, str(PACKAGE / "remote"))
    import receiver

    folder.mkdir(mode=0o750)
    sample = (PACKAGE / "README.md").read_text().split("```json\n", 1)[1].split("\n```", 1)[0]
    policy_file = folder / "policy.json"
    policy_file.write_text(sample)
    policy_file.chmod(0o666)
    with patch.object(receiver, "POLICY", policy_file):
        refused(receiver.read_policy)
    policy_file.unlink()
    documented = receiver.parse(sample.encode())
    receiver.validate(documented)
    assert all(documented[key] == request[key] for key in receiver.FIELDS)
    request = dict(request, keep=2)
    policy = {k: request[k] for k in receiver.FIELDS}
    first = request["image"]
    second = first.replace("a" * 64, "b" * 64)
    third = first.replace("a" * 64, "c" * 64)
    unknown = first.replace("a" * 64, "d" * 64)
    policy["approved"] = [first, second, third]
    history = folder / receiver.HISTORY
    secret = folder / ".secret"
    rollback = dict(request, action="rollback", image="")
    refused(receiver.parse, b'{"action":1,"action":2}')
    refused(receiver.parse, b" " * 16384 + b"0")
    read, write = os.pipe()
    with os.fdopen(read, "rb") as stream, os.fdopen(write, "wb", buffering=0) as sender:
        sender.write(b"{")
        refused(receiver.read_request, stream, 0.05)
        sender.write(b"{}")
        sender.close()
        assert receiver.read_request(stream) == {}
    oversized = folder / "oversized"
    oversized.write_bytes(b"x" * 16385)
    refused(receiver.state_lines, oversized)
    oversized.unlink()
    with patch.object(receiver, "Path", side_effect=lambda p: folder if p == "/srv/shop" else Path(p)), \
            patch.object(receiver.subprocess, "run") as run:
        def deploy(**changes):
            receiver.receive(policy, dict(request, **changes))

        for changes in [
            {"action": "upload"}, {"version": True}, {"folder": "/"}, {"command": "id"},
            {"secrets": ["BAD"]}, {"image": "../bad"}, {"image": unknown}, rollback,
        ]:
            refused(deploy, **changes)
        run.assert_not_called()
        assert not list(folder.iterdir())
        refused(receiver.validate, dict(policy, approved=["app:latest"]))
        secret.symlink_to(folder / "missing")
        refused(deploy)
        secret.unlink()
        run.assert_not_called()
        failure = subprocess.CalledProcessError(1, ["mock-compose"])
        run.side_effect = [None, failure, None]
        refused(deploy)
        assert "stop" in run.call_args.args[0] and not history.exists()
        run.side_effect = None
        deploy()
        saved = secret.read_text()
        argv = run.call_args.args[0]
        assert argv == ["/usr/bin/docker", "compose", "--project-name", "staging", "--env-file",
                        "/dev/null", "--file", "-", "up", "--detach", "--no-build", "--pull", "never",
                        "--wait", "--wait-timeout", "60"]
        worker = json.loads(run.call_args.kwargs["input"])["services"]["worker"]
        assert worker["ports"] == ["127.0.0.1:8080:8080"] and worker["image"] == first
        assert worker["healthcheck"]["test"][-1] == "http://127.0.0.1:8080/health"
        assert worker["env_file"] == [str(secret)] and saved not in str(worker)
        run.reset_mock()
        run.side_effect = failure
        refused(deploy, image=second)
        assert run.call_count == 1 and "pull" in run.call_args.args[0]
        run.side_effect = [None, failure, None]
        refused(deploy, image=second)
        assert json.loads(run.call_args.kwargs["input"])["services"]["worker"]["image"] == first
        assert history.read_text().splitlines() == [first]
        run.side_effect = None
        deploy(image=third)
        deploy()
        deploy(image=second)
        assert history.read_text().splitlines() == [second, first]
        receiver.receive(policy, rollback)
        assert json.loads(run.call_args.kwargs["input"])["services"]["worker"]["image"] == first
        assert history.read_text().splitlines() == [first, second]
        assert secret.read_text() == saved and secret.stat().st_mode & 0o777 == 0o600
        run.reset_mock()
        secret.write_text("UNEXPECTED=" + "f" * 64 + "\n")
        refused(deploy)
        secret.write_text(saved)
        history.write_text("../corrupt\n")
        refused(deploy)
        run.assert_not_called()
    print("server receiver passed policy, health failure, history and manual rollback checks with mock commands.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        data = planner(args.kscript.resolve(strict=True), root, args.native)
        if sys.platform.startswith("linux"):
            recovery(root / "fixture", data)
        else:
            print("Linux-only receiver tests skipped.")
