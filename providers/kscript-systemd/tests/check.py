"""Locked systemd plans and local recovery tests. No SSH connection or real command grant."""

import argparse
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import Mock, patch


PACKAGE = Path(__file__).resolve().parents[1]


def planner(binary, app, native):
    package = "kscript/systemd"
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
        "--", "stage.example.org", "/usr/local/libexec/kscript-systemd",
    ]
    assert json.loads(rollback)["action"] == "rollback" and json.loads(rollback)["release"] == ""
    data = json.loads(request)
    assert data == {
        "name": "staging", "folder": "/srv/shop", "version": 1, "action": "deploy",
        "sitePort": 8080, "health": "/health", "keep": 3, "wait": 60, "secrets": ["APP_KEY"],
        "restart": "on-failure", "release": "0123456789ab", "unit": "shop", "runAs": "kscript",
        "memory": "256M",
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
        "secrets": [["APP_KEY=bad"], ["PATH"], ["a"], ["1APP"], ["A", "A"], ["K" * 129],
                    [f"KEY_{number}" for number in range(17)]],
        "variables": [["DATABASE_URL=bad"], ["HOME"], ["a"], ["B", "B"], ["APP_KEY"]],
        "keep": [0, 33], "wait": [0, 91], "action": ["rollback", "deploy;id"],
        "release": ["", "HEAD", "../release", "1" * 11, "A" * 40], "unit": ["../tmp", "shop.service", "-h"],
        "memory": ["256", "0M", "-1M", "128M\\nExecStart=id"], "runAs": ["root", "ubuntu", "-R"],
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
    # A password change takes no release, one database and a page that tells whether it works.
    held = ('target->set("action", "rotate")->set("release", "")->set("health", "/health")'
            '->set("secrets", ["DATABASE_PASSWORD"])')
    database = ('->set("services", \'{"postgres": {"image": "registry.example.org/db@sha256:' + "a" * 64
                + '", "user": "70:70"}}\'->parseJson())')
    entry.write_text(source + f'\necho environment.deploy("staging", {held}{database}).input')
    assert json.loads(cli("run")["output"].splitlines()[-1])["action"] == "rotate"
    for wrong in (held, held + database + '->set("health", "")', held + database + '->set("release", "0123456789ab")',
                  held + database + '->set("secrets", ["APP_KEY"])'):
        entry.write_text(source + f'\necho environment.deploy("staging", {wrong})')
        cli("run", code="KS_THROW")
    # What `provide` starts goes into the request, and only with values that are no secret.
    store = {"image": "registry.example.org/store@sha256:" + "a" * 64, "user": "999:999", "ports": ["5432:5432"],
             "secretFiles": {"STORE_PASSWORD_FILE": "APP_KEY"}, "variables": {"STORE_USER": "app"}}
    literal = lambda spec: json.dumps({"store": spec})
    entry.write_text(source + f"""
let beside: map = '{literal(store)}'->parseJson()
echo environment.deploy("staging", target->set("services", beside)).input
""")
    assert json.loads(cli("run")["output"].splitlines()[-1])["services"] == {"store": store}
    broken = [
        {"image": "store:latest"}, {"user": "0:0"}, {"user": "root"}, {"ports": ["0.0.0.0:1:1"]}, {"data": "data"},
        {"variables": {"STORE_PASSWORD": "open"}}, {"secretFiles": {"STORE_PASSWORD_FILE": "OTHER"}},
        {"privileged": True}, {"volumes": ["/:/host"]}, {"data": "/run/secrets"},
        {"variables": {"STORE_URL": "postgres://app:open@db/shop"}}, {"variables": {"STORE_URL": "db?password=open"}},
        {"variables": {"STORE_URL": "postgres://app@corp:open@db/shop"}},
        {"variables": {"STORE_USER": "app\r"}},
    ]
    for change in broken:
        entry.write_text(source + f"""
let beside: map = '{literal(dict(store, **change))}'->parseJson()
echo environment.deploy("staging", target->set("services", beside))
""")
        cli("run", code="KS_THROW")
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
    print(f"systemd passed locked VM{' and standalone' if native else ''}, "
          f"rejected {4 + sum(map(len, invalid.values()))} invalid inputs.")
    return data


def refused(call, *args, **kwargs):
    try:
        call(*args, **kwargs)
    except (ValueError, OSError, subprocess.SubprocessError):
        return
    raise AssertionError("Expected refusal")


def beside(receiver, folder, policy):
    """Services run from the policy, with their secrets in files and never in a command."""
    app = folder / "beside"
    app.mkdir()
    value = "f" * 64
    (app / ".secret").write_text(f"APP_KEY={value}\n")
    store = {"image": "registry.example.org/store@sha256:" + "a" * 64, "user": "999:999", "ports": ["5432:5432"],
             "data": "/var/lib/store", "temp": ["/tmp"], "secretFiles": {"STORE_PASSWORD_FILE": "APP_KEY"},
             "variables": {"STORE_USER": "app"}, "command": ["serve", "$HOME;id"], "ready": ["ask"]}
    named = dict(policy, services={"store": store})
    receiver.validate(named)
    for change in [{"image": "store:latest"}, {"user": "0:0"}, {"ports": ["8080:1"]}, {"data": "/a/../b"},
                   {"variables": {"STORE_TOKEN": "x"}}, {"secretFiles": {"F": "OTHER"}}, {"privileged": True},
                   {"data": "/run/secrets"}, {"data": "/run"}, {"variables": {"STORE_URL": "postgres://app:open@db/shop"}},
                   {"variables": {"STORE_URL": "postgres://app@corp:open@db/shop"}},
                   {"variables": {"STORE_URL": "db?Password=open"}}, {"variables": {"A": "x\r"}}, {"command": ["a\r"]}]:
        refused(receiver.validate, dict(policy, services={"store": dict(store, **change)}))
    refused(receiver.validate, dict(policy, services={"--privileged": store}))
    receiver.validate(dict(policy, services={"store": dict(store, variables={"STORE_URL": "http://app@db:80/a?b=c"})}))
    # The application's own network is made when it is missing, and kept when it is there.
    for answers, made in (([1, 0], ["inspect", "create"]), ([0], ["inspect"]), ([1, 1, 0], ["inspect", "create", "inspect"])):
        with patch.object(receiver.subprocess, "run", side_effect=[Mock(returncode=code) for code in answers]) as run:
            receiver.ensure_network(named)
        assert [call.args[0][2] for call in run.call_args_list] == made
        assert all(call.args[0][-1] == "shop-private" for call in run.call_args_list)
    with patch.object(receiver.subprocess, "run", return_value=Mock(returncode=1)):
        refused(receiver.ensure_network, named)
    text = receiver.units(named)
    assert "# shop-store.service" in text and "Requires=shop-store.service" in text
    assert "ExecStart=/usr/local/libexec/kscript-systemd --run store" in text.splitlines()
    # A unit holds names only.
    assert value not in text and "registry.example.org" not in text and "$HOME" not in text
    assert receiver.units(policy) == receiver.unit_file(policy)
    # A root password goes to its database alone, not into the application's unit.
    held = ["APP_KEY", "DATABASE_PASSWORD", "DATABASE_ROOT_PASSWORD"]
    for kind, prefix in (("mysql", "MYSQL"), ("mariadb", "MARIADB")):
        files = {f"{prefix}_PASSWORD_FILE": "DATABASE_PASSWORD", f"{prefix}_ROOT_PASSWORD_FILE": "DATABASE_ROOT_PASSWORD"}
        database = dict(policy, secrets=held, services={kind: dict(store, secretFiles=files)})
        receiver.validate(database)
        unit = receiver.unit_file(database).splitlines()
        start = next(line for line in unit if line.startswith("ExecStart=")).split()
        assert [word for before, word in zip(start, start[1:]) if before == "--read-env"] == held[:2], start
        assert [line for line in unit if line.startswith("UnsetEnvironment=")] == ["UnsetEnvironment=DATABASE_ROOT_PASSWORD"]
        assert any("target=/run/secrets/DATABASE_ROOT_PASSWORD" in word for word in receiver.run_arguments(database, kind))
    # A name that something also takes as an ordinary secret stays with the application.
    shared = {"ROOT_PASSWORD_FILE": "APP_KEY", "STORE_ROOT_PASSWORD_FILE": "APP_KEY", "STORE_PASSWORD_FILE": "APP_KEY"}
    shared = dict(policy, services={"store": dict(store, secretFiles=shared)})
    assert "UnsetEnvironment" not in receiver.unit_file(shared) and "--read-env APP_KEY" in receiver.unit_file(shared)
    here = dict(named, folder=str(app))
    with patch.object(receiver, "RUNTIME", folder / "run"), patch.object(receiver.os, "geteuid", return_value=1):
        (folder / "run").mkdir()
        receiver.prepare(here, "store")
        secret = folder / "run" / "shop-store" / "APP_KEY"
        assert secret.read_text() == value and secret.stat().st_mode & 0o777 == 0o400
        command = receiver.run_arguments(here, "store")
        assert not any(value in word for word in command)
        assert command[command.index("--publish") + 1] == "127.0.0.1:5432:5432"
        # Only this application's network, never the one every other container is on.
        assert command.count("--network") == 1 and command[command.index("--network") + 1] == "shop-private"
        assert command[command.index("--pids-limit") + 1] == "1024" and "max-size=10m" in command
        for word in ["--read-only", "--cap-drop", "no-new-privileges", "shop-store-data:/var/lib/store"]:
            assert word in command
        assert command[-3:] == [store["image"], "serve", "$HOME;id"] and "--privileged" not in command
        # A link in the place of the secrets is not followed, and other text is not taken.
        (app / "elsewhere").write_text(f"APP_KEY={value}\n")
        (app / ".secret").unlink()
        (app / ".secret").symlink_to(app / "elsewhere")
        refused(receiver.prepare, here, "store")
        (app / ".secret").unlink()
        (app / ".secret").write_text("APP_KEY=root:x:0\n")
        refused(receiver.prepare, here, "store")


def rotation(receiver, folder, policy):
    """A password change: the old value stays until the application is healthy with the new one."""
    app = folder / "rotate"
    app.mkdir()
    old, other = "1" * 64, "2" * 64
    secret, following = app / ".secret", app / ".secret.next"
    given = f"APP_KEY={'3' * 64}\nDATABASE_PASSWORD={old}\n"
    secret.write_text(given)
    base = {"image": "registry.example.org/db@sha256:" + "a" * 64, "user": "999:999",
            "secretFiles": {"P_FILE": "DATABASE_PASSWORD"},
            "variables": {"POSTGRES_USER": "app", "POSTGRES_DB": "shop"}}
    named = dict(policy, folder=str(app), health="/health", wait=1, secrets=["APP_KEY", "DATABASE_PASSWORD"],
                 services={"postgres": base})
    receiver.validate(named)
    assert "# shop.password.service" in receiver.units(named)
    assert "ExecStart=/usr/local/libexec/kscript-systemd --password" in receiver.units(named).splitlines()

    # The password is in what the client reads, never in its command.
    command, text = receiver.password_change(named, "postgres", other)
    assert command[:4] == ["/usr/bin/docker", "exec", "-i", "shop-postgres"] and other not in " ".join(command)
    assert "log_min_error_statement TO 'panic'" in text and other not in text
    # PostgreSQL is sent what it stores for the password, and that is of this password.
    head, stored_as, keys = text.split("ALTER USER \"app\" WITH PASSWORD '")[1].split("'")[0].split("$")
    iterations, salt = stored_as.split(":")
    salted = hashlib.pbkdf2_hmac("sha256", other.encode(), base64.b64decode(salt), int(iterations))
    client, server = (hmac.digest(salted, word, "sha256") for word in (b"Client Key", b"Server Key"))
    assert head == "SCRAM-SHA-256" and keys == ":".join(
        base64.b64encode(part).decode() for part in (hashlib.sha256(client).digest(), server))
    for kind, client in (("mysql", "mysql"), ("mariadb", "mariadb")):
        spec = dict(base, variables={kind.upper() + "_USER": "app"})
        command, text = receiver.password_change(dict(named, services={kind: spec}), kind, other)
        assert f"exec {client} -u root" in command[-1] and other not in " ".join(command)
        assert text == f"ALTER USER 'app'@'%' IDENTIFIED BY '{other}';\n"
    for user in ("a'; DROP", "", "A B"):
        spec = dict(base, variables={"POSTGRES_USER": user, "POSTGRES_DB": "shop"})
        refused(receiver.password_change, dict(named, services={"postgres": spec}), "postgres", other)
    refused(receiver.password_change, named, "postgres", "x'; DROP")
    refused(receiver.database, dict(named, services={}))
    refused(receiver.database, dict(named, secrets=["APP_KEY"]))
    following.write_text(f"DATABASE_PASSWORD={other}\n")
    with patch.object(receiver.subprocess, "run") as run:
        receiver.change_password(named)
        sent = run.call_args.kwargs["input"].decode()
        assert "PASSWORD 'SCRAM-SHA-256$4096:" in sent and other not in sent
    following.unlink()

    def stored(path):
        return dict(line.split("=", 1) for line in path.read_text().splitlines())["DATABASE_PASSWORD"]

    def rotate(healthy=True, fail=(), stop=None):
        """What the database holds after each change, and what the application was started with."""
        database, started, changes = [stored(secret)], [], []

        def run(args, **options):
            if args[-1] == "shop.password.service":
                changes.append(stored(following))
                if len(changes) in fail:
                    raise subprocess.CalledProcessError(1, args)
                database.append(stored(following))
            elif args[-2:] == ["restart", "shop.service"]:
                if stop is not None:
                    raise KeyboardInterrupt
                started.append(stored(secret))
            return subprocess.CompletedProcess(args, 0)

        good = (lambda policy: True) if healthy else (lambda policy: stored(secret) == first)
        first = stored(secret)
        with patch.object(receiver.subprocess, "run", side_effect=run), patch.object(receiver, "healthy", good):
            receiver.rotate(app, named)
        return database, started

    # A name that the policy no longer has is not dropped from the file.
    secret.write_text(given + "GONE=" + "5" * 64 + "\n")
    refused(rotate)
    assert "GONE=" in secret.read_text() and not following.exists()
    secret.write_text(given)
    database, started = rotate()
    new = stored(secret)
    assert new != old and database == [old, new] and started == [new] and not following.exists()
    assert secret.read_text().startswith(f"APP_KEY={'3' * 64}\n") and secret.stat().st_mode & 0o777 == 0o600

    # Not healthy with the new one: the old one comes back, in the database too.
    refused(rotate, healthy=False)
    assert stored(secret) == new and not following.exists()
    # The database refuses the change: the application's file was never touched.
    refused(rotate, fail=(1,))
    assert stored(secret) == new and not following.exists()

    # Stopped half way, after the application's file has the new value.
    try:
        rotate(stop=True)
    except KeyboardInterrupt:
        pass
    half = stored(secret)
    assert half != new and stored(following) == half
    # The next run first gives the database what the application reads, then changes it.
    database, started = rotate()
    assert database[1] == half and database[-1] == stored(secret) != half and not following.exists()
    # Stopped before the application's file was written: the database goes back first.
    kept = stored(secret)
    following.write_text(f"APP_KEY={'3' * 64}\nDATABASE_PASSWORD={other}\n")
    database, started = rotate()
    assert database[1] == kept and started == [stored(secret)] and not following.exists()
    # Putting back fails as well: the file of the change stays for the next run.
    refused_change = None
    try:
        rotate(healthy=False, fail=(2,))
    except (subprocess.SubprocessError, ValueError) as error:
        refused_change = error
    assert refused_change and following.exists()
    database, started = rotate()
    assert database[-1] == stored(secret) and not following.exists()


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
    first, second, third, unknown = request["release"], "b" * 40, "c" * 64, "d" * 40
    policy["approved"] = {r: hashlib.sha256(r.encode()).hexdigest() for r in (first, second, third)}
    current = folder / "current"
    unit = receiver.unit_file(policy)
    assert "ExecStart=/srv/shop/current/worker --serve --listen 127.0.0.1:8080" in unit
    for line in ["User=kscript", "ProtectSystem=strict", "ReadWritePaths=/srv/shop/data", "MemoryMax=256M",
                 "NoNewPrivileges=yes", "Restart=on-failure"]:
        assert line in unit.splitlines()
    # The program reads what its unit allows. The values of `variables` lie in a file of the operator.
    assert unit.count("--read-env") == 1 and " --read-env APP_KEY\n" in unit
    assert "/etc/kscript/systemd/" not in unit
    named = dict(policy, variables=["DATABASE_URL"])
    unit = receiver.unit_file(named)
    assert " --read-env APP_KEY --read-env DATABASE_URL\n" in unit
    assert "EnvironmentFile=/etc/kscript/systemd/staging.env" in unit.splitlines()
    for names in (["PATH"], ["APP_KEY"], ["A", "A"], ["a"], "A", [f"KEY_{number}" for number in range(16)]):
        refused(receiver.unit_file, dict(policy, variables=names))
    beside(receiver, folder, policy)
    shutil.rmtree(folder / "beside")
    shutil.rmtree(folder / "run")
    rotation(receiver, folder, policy)
    shutil.rmtree(folder / "rotate")
    history = folder / receiver.HISTORY
    secret = folder / ".secret"
    rollback = dict(request, action="rollback", release="")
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
            {"secrets": ["BAD"]}, {"release": "../bad"}, {"release": unknown}, rollback,
            {"variables": ["DATABASE_URL"]},
        ]:
            refused(deploy, **changes)
        # Both sides must name the same variables.
        refused(receiver.receive, named, dict(request))
        refused(receiver.receive, named, dict(request, variables=["OTHER"]))
        run.assert_not_called()
        assert not list(folder.iterdir())
        refused(receiver.unit_file, dict(policy, unit="--help"))
        refused(receiver.unit_file, dict(policy, runAs="root"))
        for release in policy["approved"]:
            worker = folder / "releases" / release / "worker"
            worker.parent.mkdir(parents=True)
            worker.write_text(release)
            worker.chmod(0o755)
        worker = folder / "releases" / first / "worker"
        worker.write_text("wrong digest")
        refused(deploy)
        worker.unlink()
        worker.symlink_to(folder / "releases" / second / "worker")
        refused(deploy)
        worker.unlink()
        worker.write_text(first)
        worker.chmod(0o755)
        run.assert_not_called()
        # No release starts while a password change is half done.
        (folder / ".secret.next").write_text("DATABASE_PASSWORD=" + "4" * 64 + "\n")
        refused(deploy)
        (folder / ".secret.next").unlink()
        # A change needs a health check and a database.
        refused(deploy, action="rotate", release="")
        run.assert_not_called()
        ok, failure = subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 1)
        run.side_effect = [subprocess.CalledProcessError(1, ["restart"]), ok]
        refused(deploy)
        assert run.call_args.args[0][-2:] == ["stop", "shop.service"] and not current.is_symlink()
        assert not history.exists()
        run.side_effect = None
        run.return_value = ok
        deploy()
        saved = secret.read_text()
        assert run.call_args_list[-3].args[0] == ["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "restart", "shop.service"]
        assert run.call_args.args[0][-1] == "http://127.0.0.1:8080/health"
        run.side_effect = [ok, ok, failure, ok, ok, ok]
        with patch.object(receiver.time, "monotonic", side_effect=[0, 61, 62]):
            refused(deploy, release=second)
        assert os.readlink(current) == "releases/" + first and history.read_text().splitlines() == [first]
        run.side_effect = None
        deploy(release=third)
        deploy()
        deploy(release=second)
        assert history.read_text().splitlines() == [second, first]
        receiver.receive(policy, rollback)
        assert os.readlink(current) == "releases/" + first
        assert history.read_text().splitlines() == [first, second]
        assert secret.read_text() == saved and secret.stat().st_mode & 0o777 == 0o600
        run.reset_mock()
        secret.write_text("UNEXPECTED=" + "f" * 64 + "\n")
        refused(deploy)
        secret.write_text(saved)
        history.write_text("../corrupt\n")
        refused(deploy)
        run.assert_not_called()
    print("systemd receiver passed policy, health failure, history and manual rollback checks with mock commands.")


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
