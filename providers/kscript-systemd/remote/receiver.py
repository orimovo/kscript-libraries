#!/usr/bin/python3 -I
"""Operator-installed Linux receiver. Never loaded by the package or its installer."""

import base64
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import select
import stat
import subprocess
import sys
import tempfile
import time


POLICY = Path("/etc/kscript/systemd.json")
FIELDS = {"version", "name", "folder", "sitePort", "health", "restart", "secrets", "keep", "wait", "unit", "runAs", "memory"}
OPTIONAL = {"variables", "services"}
SERVICE = {"command", "data", "image", "memory", "ports", "readOnly", "ready", "secretFiles", "temp", "user", "variables"}
PROGRAM = "/usr/local/libexec/kscript-systemd"
DOCKER = "/usr/bin/docker"
# Where a service finds its secrets, made again at each start.
RUNTIME = Path("/run")
FOLDERS = r"(/[a-z0-9_-]{1,63})+"
HISTORY = ".releases.history"
# A password change in progress: the values that the database is to take.
FOLLOWING = ".secret.next"
DATABASES = ("postgres", "mysql", "mariadb")
PASSWORD = "DATABASE_PASSWORD"
ENV = {"PATH": "/usr/bin:/bin"}


class Interrupted(ValueError):
    pass


def require(valid):
    if not valid:
        raise ValueError("Invalid deployment request or state")


def unique(items):
    require(len(items) == len(dict(items)))
    return dict(items)


def parse(raw):
    require(0 < len(raw) <= 16384)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def read_request(stream, timeout=10):
    deadline = time.monotonic() + timeout
    data = bytearray()
    while len(data) <= 16384:
        remaining = deadline - time.monotonic()
        require(remaining > 0 and select.select([stream], [], [], remaining)[0])
        chunk = os.read(stream.fileno(), 16385 - len(data))
        if not chunk:
            return parse(data)
        data.extend(chunk)
    raise ValueError("Oversized request")


def state_lines(path):
    require(path.is_file() and not path.is_symlink())
    with path.open("rb") as stream:
        data = stream.read(16385)
    require(len(data) <= 16384)
    return data.decode("utf-8").splitlines()


def read_policy():
    require(POLICY.is_file() and POLICY.resolve(strict=True) == POLICY)
    for path in (POLICY.parent, POLICY):
        info = path.stat()
        require(info.st_uid == 0 and info.st_mode & 0o022 == 0)
    with POLICY.open("rb") as stream:
        return parse(stream.read(16385))


def validate(policy):
    require(isinstance(policy, dict) and set(policy) - OPTIONAL == FIELDS | {"approved"})
    for key in ("version", "sitePort", "keep", "wait"):
        require(type(policy[key]) is int)
    require(policy["version"] == 1)
    require(isinstance(policy["health"], str))
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", policy["name"]))
    require(re.fullmatch(r"(/[a-z0-9_-]+)+", policy["folder"]))
    require(0 <= policy["sitePort"] <= 65535)
    require(1 <= policy["wait"] <= 90 and 1 <= policy["keep"] <= 32)
    require(policy["restart"] in ("no", "always", "on-failure", "unless-stopped"))
    if policy["health"]:
        require(policy["sitePort"] and re.fullmatch(r"/|(/[a-z0-9_-]+)+", policy["health"]))
    require(isinstance(policy["secrets"], list) and isinstance(policy.get("variables", []), list))
    # A program reads at most 16 variables.
    names = policy["secrets"] + policy.get("variables", [])
    require(len(names) == len(set(names)) <= 16)
    for name in names:
        require(re.fullmatch(r"[A-Z_][A-Z_0-9]{0,127}", name) and name not in ("HOME", "PATH", "KSCRIPT_ENV"))
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,62}", policy["unit"]))
    require(re.fullmatch("[a-z][a-z0-9_-]{0,31}", policy["runAs"]) and policy["runAs"] != "root")
    require(re.fullmatch("([1-9][0-9]{0,5}[MG])?", policy["memory"]))
    validate_services(policy)
    allowed = policy["approved"]
    require(isinstance(allowed, dict) and allowed)
    for release, digest in allowed.items():
        require(len(release) in (12, 40, 64) and re.fullmatch("[a-f0-9]+", release))
        require(re.fullmatch("[a-f0-9]{64}", digest))


def words(value):
    require(isinstance(value, list) and len(value) <= 32)
    require(all(isinstance(word, str) and len(word) <= 2000 and not set("\0\r") & set(word) for word in value))
    return value


def holds_password(text):
    """An address with a password in it, which the process list would show."""
    authority = re.split("[/?#]", text.partition("://")[2], maxsplit=1)[0]
    return ":" in authority.rpartition("@")[0] or "password=" in text.lower()


def validate_services(policy):
    services = policy.get("services", {})
    require(isinstance(services, dict) and len(services) <= 8)
    taken = {policy["sitePort"]}
    for name, spec in services.items():
        require(re.fullmatch("[a-z0-9][a-z0-9-]{0,62}", name))
        require(isinstance(spec, dict) and set(spec) <= SERVICE and {"image", "user"} <= set(spec))
        require(re.fullmatch(r"[a-z0-9][a-z0-9./_:-]{0,199}@sha256:[a-f0-9]{64}", spec["image"]))
        require(re.fullmatch("[1-9][0-9]{0,5}:[1-9][0-9]{0,5}", spec["user"]))
        require(type(spec.get("readOnly", True)) is bool)
        require(re.fullmatch("([1-9][0-9]{0,5}[MGmg])?", spec.get("memory", "")))
        data = spec.get("data", "")
        require(data == "" or re.fullmatch(FOLDERS, data))
        require(data != "/run" and not (data + "/").startswith("/run/secrets/"))
        require(all(re.fullmatch(FOLDERS, folder) for folder in words(spec.get("temp", []))))
        for pair in words(spec.get("ports", [])):
            require(re.fullmatch("[1-9][0-9]{0,4}:[1-9][0-9]{0,4}", pair))
            host, inside = (int(end) for end in pair.split(":"))
            require(host <= 65535 and inside <= 65535 and host not in taken)
            taken.add(host)
        for key in ("variables", "secretFiles"):
            require(isinstance(spec.get(key, {}), dict) and len(spec.get(key, {})) <= 16)
            for variable, value in spec.get(key, {}).items():
                require(re.fullmatch("[A-Z_][A-Z_0-9]{0,127}", variable) and isinstance(value, str))
        for variable, value in spec.get("variables", {}).items():
            require(len(value) <= 1000 and not set("\0\r\n") & set(value) and not holds_password(value))
            require(not variable.endswith(("_PASSWORD", "_SECRET", "_TOKEN", "_KEY")))
        # Only what the receiver makes itself goes to a service.
        require(set(spec.get("secretFiles", {}).values()) <= set(policy["secrets"]))
        words(spec.get("command", []))
        words(spec.get("ready", []))


def container(policy, name):
    return f"{policy['unit']}-{name}"


def network(policy):
    """One network for each application, so no other container is beside its services."""
    return f"{policy['unit']}-private"


def ensure_network(policy):
    def docker(*args):
        return subprocess.run([DOCKER, "network", *args, network(policy)], env=ENV, timeout=60, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0

    # Two services start at once, so one that another just made is no failure.
    require(docker("inspect") or docker("create", "--driver", "bridge") or docker("inspect"))


def secret_values(policy, wanted, name=".secret"):
    """The secrets of the application's folder. Another account writes there, so no
    link is followed and only a value of the receiver's own form is taken."""
    path = Path(policy["folder"]) / name
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode))
        data = stream.read(16385)
    require(len(data) <= 16384)
    values = {}
    for line in data.decode("ascii").splitlines():
        key, value = line.split("=", 1)
        require(key not in values and re.fullmatch("[0-9a-f]{64}", value))
        values[key] = value
    return {key: values[key] for key in wanted}


def run_arguments(policy, name):
    """The command of one service. Its values are in files, so none stands here."""
    spec = policy["services"][name]
    this = container(policy, name)
    private = RUNTIME / this
    command = [DOCKER, "run", "--rm", "--name", this, "--pull", "never", "--user", spec["user"],
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--network", network(policy),
               "--pids-limit", "1024", "--log-driver", "local", "--log-opt", "max-size=10m", "--log-opt", "max-file=3"]
    if spec.get("readOnly", True):
        command.append("--read-only")
    for folder in spec.get("temp", []):
        command += ["--tmpfs", folder]
    for pair in spec.get("ports", []):
        command += ["--publish", "127.0.0.1:" + pair]
    if spec.get("data"):
        command += ["--volume", f"{this}-data:{spec['data']}"]
    if spec.get("memory"):
        command += ["--memory", spec["memory"].lower()]
    for key, value in spec.get("variables", {}).items():
        command += ["--env", f"{key}={value}"]
    for key, secret in spec.get("secretFiles", {}).items():
        command += ["--env", f"{key}=/run/secrets/{secret}"]
    for secret in sorted(set(spec.get("secretFiles", {}).values())):
        command += ["--mount", f"type=bind,source={private / secret},target=/run/secrets/{secret},readonly"]
    return command + [spec["image"]] + spec.get("command", [])


def prepare(policy, name):
    """The secret files of a service, readable by the user that it runs as."""
    spec = policy["services"][name]
    private = RUNTIME / container(policy, name)
    private.mkdir(mode=0o700, exist_ok=True)
    wanted = sorted(set(spec.get("secretFiles", {}).values()))
    owner, group = (int(part) for part in spec["user"].split(":"))
    for secret, value in (secret_values(policy, wanted) if wanted else {}).items():
        path = private / secret
        path.unlink(missing_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(fd, "w") as stream:
            stream.write(value)
            if os.geteuid() == 0:
                os.fchown(stream.fileno(), owner, group)


def run_service(policy, name):
    validate(policy)
    prepare(policy, name)
    command = run_arguments(policy, name)
    ensure_network(policy)
    # One that a crash left behind has the name.
    subprocess.run([DOCKER, "rm", "--force", container(policy, name)], env=ENV, timeout=60, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.execve(DOCKER, command, ENV)


def wait_ready(policy, name, seconds=150):
    validate(policy)
    ready = policy["services"][name].get("ready")
    if not ready:
        return
    deadline = time.monotonic() + seconds
    command = [DOCKER, "exec", container(policy, name), *ready]
    while subprocess.run(command, env=ENV, timeout=30, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL).returncode != 0:
        require(time.monotonic() < deadline)
        time.sleep(2)


def service_unit(policy, name):
    this = container(policy, name)
    return "\n".join([
        "[Unit]", "Requires=docker.service", "After=docker.service",
        "", "[Service]", "Type=simple", f"RuntimeDirectory={this}", "RuntimeDirectoryMode=0700",
        f"ExecStart={PROGRAM} --run {name}", f"ExecStartPost={PROGRAM} --ready {name}",
        f"ExecStop={DOCKER} stop {this}", "TimeoutStartSec=180", "Restart=always", "RestartSec=2",
        "", "[Install]", "WantedBy=multi-user.target"])


def database(policy):
    """The one database beside the application, whose password can be changed."""
    found = [name for name in policy.get("services", {}) if name in DATABASES]
    require(len(found) == 1 and PASSWORD in policy["secrets"])
    return found[0]


def scram(value):
    """What PostgreSQL stores for a password, so that the password itself is not sent."""
    salt = secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", value.encode("ascii"), salt, 4096)
    client, server = (hmac.digest(salted, word, "sha256") for word in (b"Client Key", b"Server Key"))
    parts = (salt, hashlib.sha256(client).digest(), server)
    given, stored, proof = (base64.b64encode(part).decode("ascii") for part in parts)
    return f"SCRAM-SHA-256$4096:{given}${stored}:{proof}"


def password_change(policy, name, value):
    """The command and what it reads. The password is in the input alone."""
    variables = policy["services"][name].get("variables", {})
    prefix = {"postgres": "POSTGRES", "mysql": "MYSQL", "mariadb": "MARIADB"}[name]
    user = variables.get(prefix + "_USER", "")
    require(re.fullmatch("[a-z_][a-z0-9_]{0,31}", user) and re.fullmatch("[0-9a-f]{64}", value))
    command = [DOCKER, "exec", "-i", container(policy, name)]
    if name == "postgres":
        base = variables.get("POSTGRES_DB", "")
        require(re.fullmatch("[a-z_][a-z0-9_]{0,62}", base))
        # A statement that fails would else be written to the log, with the password.
        text = ("SET log_statement TO 'none';\nSET log_min_error_statement TO 'panic';\n"
                "SET log_min_duration_statement TO -1;\n"
                f"ALTER USER \"{user}\" WITH PASSWORD '{scram(value)}';\n")
        return command + ["psql", "-q", "-v", "ON_ERROR_STOP=1", "-U", user, "-d", base], text
    client = "mysql" if name == "mysql" else "mariadb"
    ask = f'MYSQL_PWD="$(cat /run/secrets/DATABASE_ROOT_PASSWORD)" exec {client} -u root'
    return command + ["sh", "-c", ask], f"ALTER USER '{user}'@'%' IDENTIFIED BY '{value}';\n"


def change_password(policy):
    """Run by the password unit, as root. Only the receiver's own form of value is taken."""
    validate(policy)
    name = database(policy)
    command, text = password_change(policy, name, secret_values(policy, [PASSWORD], FOLLOWING)[PASSWORD])
    subprocess.run(command, input=text.encode("ascii"), check=True, env=ENV, timeout=60,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def rotation_unit(policy):
    needed = container(policy, database(policy)) + ".service"
    return "\n".join([
        "[Unit]", "Requires=" + needed, "After=" + needed,
        "", "[Service]", "Type=oneshot", f"ExecStart={PROGRAM} --password", "TimeoutStartSec=90"])


def rotate(folder, policy):
    """A new database password. The old one stays until the application is healthy
    with the new one, and comes back when it is not."""
    secret, following = folder / ".secret", folder / FOLLOWING

    def put(path, values):
        write(path, "".join(f"{name}={values[name]}\n" for name in policy["secrets"]))

    def apply():
        subprocess.run(["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "start", policy["unit"] + ".password.service"],
                       check=True, env=ENV, timeout=120, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def restart():
        service(policy, "restart")
        deadline = time.monotonic() + policy["wait"]
        while not healthy(policy):
            require(time.monotonic() < deadline)
            time.sleep(1)

    # The file is written anew, so a name that the policy no longer has would be lost.
    require(all(line.partition("=")[0] in policy["secrets"] for line in state_lines(secret)))
    old = secret_values(policy, policy["secrets"])
    if os.path.lexists(following):
        # An earlier change stopped half way. The database takes what the application reads.
        put(following, old)
        apply()
    new = dict(old, **{PASSWORD: secrets.token_hex(32)})
    put(following, new)
    try:
        apply()
        put(secret, new)
        restart()
    except (OSError, subprocess.SubprocessError, ValueError):
        # Should this stop too, the file of the change stays, and the next run puts it right.
        put(secret, old)
        put(following, old)
        apply()
        following.unlink()
        restart()
        raise
    following.unlink()


def write(path, content):
    # NamedTemporaryFile creates a private file and replace never follows a link.
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(content)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def ensure_secrets(path, names):
    require(not path.is_symlink())
    values = {}
    if path.exists():
        require(path.is_file() and path.stat().st_mode & 0o077 == 0)
        for line in state_lines(path):
            name, value = line.split("=", 1)
            require(name in names and name not in values and re.fullmatch("[0-9a-f]{64}", value))
            values[name] = value
    for name in names:
        if name not in values:
            values[name] = secrets.token_hex(32)
    write(path, "".join(f"{name}={values[name]}\n" for name in names))


def service_only(policy):
    """The secrets that a service takes as its root password, and nothing else takes."""
    taken = [item for spec in policy.get("services", {}).values() for item in spec.get("secretFiles", {}).items()]
    root = {secret for key, secret in taken if key.endswith("_ROOT_PASSWORD_FILE")}
    return root - {secret for key, secret in taken if not key.endswith("_ROOT_PASSWORD_FILE")}


def unit_file(policy):
    # This mode only prints a unit from trusted configuration for operator review.
    validate(policy)
    folder, port = policy["folder"], policy["sitePort"]
    restart = "always" if policy["restart"] == "unless-stopped" else policy["restart"]
    start = f"{folder}/current/worker"
    if port:
        start += f" --serve --listen 127.0.0.1:{port}"
    variables = policy.get("variables", [])
    hidden = service_only(policy)
    for name in policy["secrets"] + variables:
        if name not in hidden:
            start += f" --read-env {name}"
    # Only root reads this file. A program that misses a value does not start.
    given = [f"EnvironmentFile=/etc/kscript/systemd/{policy['name']}.env"] if variables else []
    services = [container(policy, name) + ".service" for name in policy.get("services", {})]
    needs = ["Requires=" + " ".join(services), "After=" + " ".join(services)] if services else []
    lines = [
        "[Unit]", "Wants=network-online.target", "After=network-online.target", *needs,
        "", "[Service]", "Type=simple", "User=" + policy["runAs"],
        f"WorkingDirectory={folder}/current", f"Environment=HOME={folder}/data",
        "Environment=KSCRIPT_ENV=prod", f"EnvironmentFile={folder}/.secret", *given,
        # systemd takes these out after it has read the files.
        *(f"UnsetEnvironment={name}" for name in policy["secrets"] if name in hidden),
        f"ExecStart={start}", f"Restart={restart}", "RestartSec=2",
        "NoNewPrivileges=yes", "PrivateTmp=yes", "ProtectSystem=strict",
        "ProtectHome=yes", f"ReadWritePaths={folder}/data",
    ]
    if policy["memory"]:
        lines.append("MemoryMax=" + policy["memory"])
    return "\n".join(lines + ["", "[Install]", "WantedBy=multi-user.target"])


def check_worker(folder, policy, release):
    worker = folder / "releases" / release / "worker"
    require(worker.resolve(strict=True) == worker and worker.is_file() and os.access(worker, os.X_OK))
    with worker.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == policy["approved"][release])


def service(policy, action):
    subprocess.run(["/usr/bin/sudo", "-n", "/usr/bin/systemctl", action, policy["unit"] + ".service"],
                   check=True, env=ENV, timeout=15, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def healthy(policy):
    def succeeds(args):
        return subprocess.run(args, env=ENV, timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0

    if not succeeds(["/usr/bin/systemctl", "is-active", "--quiet", policy["unit"] + ".service"]):
        return False
    return not policy["health"] or succeeds([
        "/usr/bin/curl", "-q", "--noproxy", "*", "--max-time", "3", "--silent", "--fail",
        f"http://127.0.0.1:{policy['sitePort']}{policy['health']}",
    ])


def activate(folder, policy, release):
    temp = folder / (".current-" + secrets.token_hex(16))
    temp.symlink_to("releases/" + release)
    try:
        temp.replace(folder / "current")
    finally:
        temp.unlink(missing_ok=True)
    service(policy, "restart")
    deadline = time.monotonic() + policy["wait"]
    while not healthy(policy):
        if time.monotonic() >= deadline:
            raise ValueError("Service did not become healthy")
        time.sleep(1)


def units(policy):
    """Every unit that the server installs, each under its file name."""
    services = policy.get("services", {})
    app = unit_file(policy)
    if not services:
        return app
    parts = [f"# {policy['unit']}.service\n{app}"]
    parts += [f"# {container(policy, name)}.service\n{service_unit(policy, name)}" for name in services]
    if PASSWORD in policy["secrets"] and len([name for name in services if name in DATABASES]) == 1:
        parts.append(f"# {policy['unit']}.password.service\n{rotation_unit(policy)}")
    return "\n\n".join(parts)


def start_services(policy):
    """Starts what does not run yet. A running one is left alone."""
    for name in policy.get("services", {}):
        unit = container(policy, name) + ".service"
        if subprocess.run(["/usr/bin/systemctl", "is-active", "--quiet", unit], env=ENV, timeout=5,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
            subprocess.run(["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "start", unit], check=True, env=ENV,
                           timeout=200, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def receive(policy, request):
    validate(policy)
    require(isinstance(request, dict) and set(request) - OPTIONAL == FIELDS | {"action", "release"})
    # Compare encoded scalar types too, so a boolean cannot stand in for 1.
    for field in FIELDS | OPTIONAL:
        require(json.dumps(request.get(field, []), sort_keys=True) == json.dumps(policy.get(field, []), sort_keys=True))
    action, candidate = request["action"], request["release"]
    allowed = policy["approved"]
    require(isinstance(candidate, str))
    require((action == "deploy" and candidate in allowed) or (action in ("rollback", "rotate") and candidate == ""))
    if action == "rotate":
        # Without a health check nothing would tell that the new password does not work.
        require(policy["health"] and database(policy))
    folder = Path(policy["folder"])
    require(folder.resolve(strict=True) == folder and folder.stat().st_mode & 0o022 == 0)
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        history = folder / HISTORY
        require(not history.is_symlink())
        items = state_lines(history) if history.exists() else []
        require(len(items) == len(set(items)) <= 32 and all(item in allowed for item in items))
        if action != "rotate" and os.path.lexists(folder / FOLLOWING):
            raise Interrupted()
        if action == "rollback":
            require(len(items) >= 2 and policy["keep"] >= 2)
            candidate = items[1]
        previous = items[0] if items else None
        current = folder / "current"
        if previous:
            require(current.is_symlink() and os.readlink(current) == "releases/" + previous)
            check_worker(folder, policy, previous)
        else:
            require(not os.path.lexists(current))
        if action == "rotate":
            require(previous)
            start_services(policy)
            rotate(folder, policy)
            return
        check_worker(folder, policy, candidate)
        ensure_secrets(folder / ".secret", policy["secrets"])
        start_services(policy)
        try:
            activate(folder, policy, candidate)
            updated = [candidate] + [item for item in items if item != candidate]
            write(history, "\n".join(updated[:policy["keep"]]) + "\n")
        except (OSError, subprocess.SubprocessError, ValueError):
            if previous:
                activate(folder, policy, previous)
            else:
                service(policy, "stop")
                current.unlink(missing_ok=True)
            raise
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        config = read_policy()
        if sys.argv[1:] == ["--print-unit"]:
            print(units(config))
        elif sys.argv[1:] == ["--password"]:
            change_password(config)
        elif len(sys.argv) == 3 and sys.argv[1] in ("--run", "--ready"):
            (run_service if sys.argv[1] == "--run" else wait_ready)(config, sys.argv[2])
        else:
            require(len(sys.argv) == 1)
            receive(config, read_request(sys.stdin.buffer))
    except Interrupted:
        sys.exit("A password change stopped half way. Run the rotate action again, then deploy.")
    except (OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError, RecursionError):
        sys.exit("Deployment refused or failed. Check the remote state.")
