#!/usr/bin/python3 -I
"""Operator-installed Linux receiver. Never loaded by the package or its installer."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import subprocess
import sys
import tempfile
import time


POLICY = Path("/etc/kscript/systemd.json")
FIELDS = {"version", "name", "folder", "sitePort", "health", "restart", "secrets", "keep", "wait", "unit", "runAs", "memory"}
OPTIONAL = {"variables"}
HISTORY = ".releases.history"
ENV = {"PATH": "/usr/bin:/bin"}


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
    allowed = policy["approved"]
    require(isinstance(allowed, dict) and allowed)
    for release, digest in allowed.items():
        require(len(release) in (12, 40, 64) and re.fullmatch("[a-f0-9]+", release))
        require(re.fullmatch("[a-f0-9]{64}", digest))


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


def unit_file(policy):
    # This mode only prints a unit from trusted configuration for operator review.
    validate(policy)
    folder, port = policy["folder"], policy["sitePort"]
    restart = "always" if policy["restart"] == "unless-stopped" else policy["restart"]
    start = f"{folder}/current/worker"
    if port:
        start += f" --serve --listen 127.0.0.1:{port}"
    variables = policy.get("variables", [])
    for name in policy["secrets"] + variables:
        start += f" --read-env {name}"
    # Only root reads this file. A program that misses a value does not start.
    given = [f"EnvironmentFile=/etc/kscript/systemd/{policy['name']}.env"] if variables else []
    lines = [
        "[Unit]", "Wants=network-online.target", "After=network-online.target",
        "", "[Service]", "Type=simple", "User=" + policy["runAs"],
        f"WorkingDirectory={folder}/current", f"Environment=HOME={folder}/data",
        "Environment=KSCRIPT_ENV=prod", f"EnvironmentFile={folder}/.secret", *given,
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


def receive(policy, request):
    validate(policy)
    require(isinstance(request, dict) and set(request) - OPTIONAL == FIELDS | {"action", "release"})
    # Compare encoded scalar types too, so a boolean cannot stand in for 1.
    for field in FIELDS | OPTIONAL:
        require(json.dumps(request.get(field, [])) == json.dumps(policy.get(field, [])))
    action, candidate = request["action"], request["release"]
    allowed = policy["approved"]
    require(isinstance(candidate, str))
    require((action == "deploy" and candidate in allowed) or (action == "rollback" and candidate == ""))
    folder = Path(policy["folder"])
    require(folder.resolve(strict=True) == folder and folder.stat().st_mode & 0o022 == 0)
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        history = folder / HISTORY
        require(not history.is_symlink())
        items = state_lines(history) if history.exists() else []
        require(len(items) == len(set(items)) <= 32 and all(item in allowed for item in items))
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
        check_worker(folder, policy, candidate)
        ensure_secrets(folder / ".secret", policy["secrets"])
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
            print(unit_file(config))
        else:
            require(len(sys.argv) == 1)
            receive(config, read_request(sys.stdin.buffer))
    except (OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError, RecursionError):
        sys.exit("Deployment refused or failed. Check the remote state.")
