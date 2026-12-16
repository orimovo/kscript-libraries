#!/usr/bin/python3 -I
"""Operator-installed Linux receiver. Never loaded by the package or its installer."""

import fcntl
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


POLICY = Path("/etc/kscript/server.json")
FIELDS = {"version", "name", "folder", "sitePort", "health", "restart", "secrets", "keep", "wait"}
HISTORY = ".images.history"
ENV = {"PATH": "/usr/bin:/bin", "DOCKER_CONFIG": "/etc/kscript/docker"}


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
    require(isinstance(policy, dict) and set(policy) == FIELDS | {"approved"})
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
    names = policy["secrets"]
    require(isinstance(names, list) and len(names) == len(set(names)) <= 64)
    for name in names:
        require(re.fullmatch(r"[A-Z_][A-Z_0-9]{0,127}", name) and name not in ("HOME", "PATH", "KSCRIPT_ENV"))
    allowed = policy["approved"]
    require(isinstance(allowed, list) and allowed)
    for image in allowed:
        require(re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z0-9-]+(/[a-z0-9][a-z0-9-]*)+@sha256:[a-f0-9]{64}", image))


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


def compose(folder, policy, image, *args, timeout):
    worker = {
        "image": image, "restart": policy["restart"], "read_only": True,
        "user": "65532:65532", "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"],
        "environment": {"KSCRIPT_ENV": "prod"},
    }
    if policy["secrets"]:
        worker["env_file"] = [str(folder / ".secret")]
    port, health = policy["sitePort"], policy["health"]
    if port:
        worker["ports"] = [f"127.0.0.1:{port}:{port}"]
    if health:
        worker["healthcheck"] = {
            "test": ["CMD", "curl", "-q", "--noproxy", "*", "--silent", "--fail",
                     f"http://127.0.0.1:{port}{health}"],
            "interval": "5s", "timeout": "3s", "retries": max(1, policy["wait"] // 5),
        }
    subprocess.run(
        ["/usr/bin/docker", "compose", "--project-name", policy["name"],
         "--env-file", "/dev/null", "--file", "-", *args],
        cwd=folder, env=ENV, check=True, timeout=timeout,
        input=json.dumps({"services": {"worker": worker}}).encode(),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def activate(folder, policy, image):
    wait = policy["wait"]
    compose(folder, policy, image, "up", "--detach", "--no-build", "--pull", "never",
            "--wait", "--wait-timeout", str(wait), timeout=wait + 15)


def receive(policy, request):
    validate(policy)
    require(isinstance(request, dict) and set(request) == FIELDS | {"action", "image"})
    # Compare encoded scalar types too, so a boolean cannot stand in for 1.
    for field in FIELDS:
        require(json.dumps(request[field]) == json.dumps(policy[field]))
    action, candidate = request["action"], request["image"]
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

        ensure_secrets(folder / ".secret", policy["secrets"])
        if action == "deploy":
            compose(folder, policy, candidate, "pull", "--quiet", "worker", timeout=45)
        try:
            activate(folder, policy, candidate)
            updated = [candidate] + [item for item in items if item != candidate]
            write(history, "\n".join(updated[:policy["keep"]]) + "\n")
        except (OSError, subprocess.SubprocessError, ValueError):
            if previous:
                activate(folder, policy, previous)
            else:
                compose(folder, policy, candidate, "stop", "worker", timeout=20)
            raise
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        config = read_policy()
        require(len(sys.argv) == 1)
        receive(config, read_request(sys.stdin.buffer))
    except (OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError, RecursionError):
        sys.exit("Deployment refused or failed. Check the remote state.")
