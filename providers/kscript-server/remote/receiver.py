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
POLICIES = Path("/etc/kscript/server")
FIELDS = {"version", "name", "folder", "sitePort", "health", "restart", "secrets", "keep", "wait"}
HISTORY = ".images.history"
ENV = {"PATH": "/usr/bin:/bin", "DOCKER_CONFIG": "/etc/kscript/docker"}
DOCKER = "/usr/bin/docker"

# Version 2: one policy for each application, several containers.
SETTINGS = {"version", "name", "folder", "keep", "wait", "secrets", "variables", "containers", "tasks"}
RULES = {"repositories", "approved", "setAside", "registryLogin", "prune"}
CONTAINER = {"container", "user", "networks", "volumes", "mounts", "memory", "port", "health", "publish", "restart"}
# Only written when a container has them, so that an older deployment stays readable.
MORE = {"variables", "secretFiles", "command", "ready", "temp"}
# One file for each secret file, that containers of any user can read. The folder keeps the machine out.
FILES = ".secrets"
INSIDE = "/run/secrets"
RELEASES = ".releases.json"
VALUES = ".values.json"
MOVED = ".aside.json"
OWNER = "org.kscript.server"
ASIDE = "-before-kscript"
RESTARTS = ("no", "always", "on-failure", "unless-stopped")
LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
PART = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}"
RELATIVE = rf"{PART}(/{PART})*"
VARIABLE = r"[A-Z_][A-Z_0-9]{0,127}"
REPOSITORY = r"[a-z0-9][a-z0-9.-]*\.[a-z0-9-]+(/[a-z0-9][a-z0-9-]*)+"
DIGEST = r"sha256:[a-f0-9]{64}"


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


def read_policy(policy=None):
    policy = policy or POLICY
    require(policy.is_file() and policy.resolve(strict=True) == policy)
    for path in (policy.parent, policy):
        info = path.stat()
        require(info.st_uid == 0 and info.st_mode & 0o022 == 0)
    with policy.open("rb") as stream:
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


def write(path, content, mode=0o600):
    # NamedTemporaryFile creates a private file and replace never follows a link.
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(content)
    temp.chmod(mode)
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


def ensure_files(folder, names):
    """Makes each secret file that is missing, once. One that is there is never
    changed, so that a password still fits the database that was made with it."""
    if not names:
        return
    private = folder / FILES
    require(not private.is_symlink())
    private.mkdir(mode=0o700, exist_ok=True)
    info = private.stat()
    require(private.is_dir() and info.st_uid == os.getuid() and info.st_mode & 0o077 == 0)
    for name in names:
        path = private / name
        if not path.is_symlink() and not path.exists():
            write(path, secrets.token_hex(32), 0o444)
        secret_file(folder, name)


def secret_file(folder, name):
    path = folder / FILES / name
    require(not (folder / FILES).is_symlink() and not path.is_symlink() and path.is_file())
    info = path.stat()
    require(info.st_mode & 0o022 == 0 and info.st_mode & 0o004 and 0 < info.st_size <= 4096)
    return str(path)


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


def text(value, pattern, limit=240):
    require(isinstance(value, str) and len(value) <= limit and re.fullmatch(pattern, value))
    return value


def number(value, low, high):
    require(type(value) is int and low <= value <= high)


def listed(value, limit, pattern):
    require(isinstance(value, list) and len(value) <= limit)
    for item in value:
        text(item, pattern, 327)
    require(len(set(value)) == len(value))
    return value


def mapped(value, limit, key, item):
    require(isinstance(value, dict) and len(value) <= limit)
    for name, setting in value.items():
        text(name, key)
        text(setting, item)
    return value


def words(value):
    require(isinstance(value, list) and len(value) <= 64)
    for word in value:
        text(word, r"[^\n\r\0]+", 1024)


def validate_more(spec):
    """What a container that is no KScript program needs: open values, the
    paths of its secret files, a command, a check and folders in memory."""
    files, plain = spec.get("secretFiles", {}), spec.get("variables", {})
    mapped(files, 32, VARIABLE, VARIABLE)
    mapped(plain, 32, VARIABLE, r"[^\n\r\0]+")
    require(not set(files) & set(plain) and not {"HOME", "PATH", "KSCRIPT_ENV"} & (set(files) | set(plain)))
    require(not any(name.endswith(("PASSWORD", "SECRET", "TOKEN", "KEY")) for name in plain))
    words(spec.get("command", []))
    words(spec.get("ready", []))
    require(not (spec.get("ready") and spec["health"]))
    listed(spec.get("temp", []), 16, f"/{RELATIVE}")


def validate_containers(containers):
    require(isinstance(containers, dict) and "worker" in containers and len(containers) <= 8)
    for name, spec in containers.items():
        text(name, LABEL)
        require(isinstance(spec, dict) and CONTAINER <= set(spec) <= CONTAINER | MORE)
        text(spec["container"], rf"({LABEL})?")
        text(spec["user"], r"[1-9][0-9]{0,5}:[1-9][0-9]{0,5}")
        for network in listed(spec["networks"], 8, r"[a-z0-9][a-z0-9_-]{0,62}"):
            require(network not in ("default", "host", "none", "bridge"))
        mapped(spec["volumes"], 16, LABEL, f"/{RELATIVE}")
        mapped(spec["mounts"], 16, f"/{RELATIVE}", RELATIVE)
        text(spec["memory"], r"([1-9][0-9]{0,5}[mg])?")
        number(spec["port"], 0, 65535)
        text(spec["health"], r"(/|(/[a-z0-9_-]+)+)?")
        require(type(spec["publish"]) is bool and spec["restart"] in RESTARTS)
        require(spec["port"] or not (spec["publish"] or spec["health"]))
        validate_more(spec)


def validate_stack(policy):
    require(isinstance(policy, dict) and set(policy) - {"secretFiles"} == SETTINGS | RULES)
    require(type(policy["version"]) is int and policy["version"] == 2)
    text(policy["name"], LABEL)
    text(policy["folder"], r"(/[a-z0-9_-]+)+")
    number(policy["keep"], 1, 32)
    number(policy["wait"], 1, 90)
    listed(policy["secrets"], 64, VARIABLE)
    listed(policy["variables"], 32, VARIABLE)
    files = listed(policy.get("secretFiles", []), 32, VARIABLE)
    names = policy["secrets"] + policy["variables"] + files
    require(len(set(names)) == len(names) and not {"HOME", "PATH", "KSCRIPT_ENV"} & set(names))
    listed(policy["repositories"], 8, REPOSITORY)
    listed(policy["approved"], 64, f"{REPOSITORY}@{DIGEST}")
    listed(policy["setAside"], 8, LABEL)
    require(type(policy["registryLogin"]) is bool and type(policy["prune"]) is bool)
    containers = policy["containers"]
    validate_containers(containers)
    for name, spec in containers.items():
        # A container gets no secret that the policy does not name, and no value twice.
        require(set(spec.get("secretFiles", {}).values()) <= set(files))
        given = set(spec.get("secretFiles", {})) | set(spec.get("variables", {}))
        require(name != "worker" or not given & set(names))
    require(isinstance(policy["tasks"], dict) and len(policy["tasks"]) <= 16)
    for name, task in policy["tasks"].items():
        text(name, LABEL)
        require(isinstance(task, dict) and set(task) == {"command", "container", "writes"})
        require(task["container"] in containers and isinstance(task["command"], list) and task["command"])
        for word in task["command"]:
            text(word, r"[^\n\r\0$]+", 1024)
        mapped(task["writes"], 16, f"/{RELATIVE}", RELATIVE)


def allowed(policy, image):
    if not isinstance(image, str) or not re.fullmatch(f"{REPOSITORY}@{DIGEST}", image) or len(image) > 327:
        return False
    return image in policy["approved"] or image.split("@")[0] in policy["repositories"]


def docker(*args, timeout, content=None, env=ENV, check=True):
    return subprocess.run([DOCKER, *args], env=env, check=check, timeout=timeout,
                          input=content, stdin=None if content is not None else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def shared(folder, source):
    """A folder or file below the deployment folder, made if missing. No part of
    the path is a link, so it never leads out."""
    path = folder
    for part in source.split("/"):
        path = path / part
        require(not path.is_symlink())
        if not path.exists():
            path.mkdir(mode=0o755)
    return str(path)


def escaped(values):
    """Compose reads "$$" as one dollar sign and would expand a single one."""
    if isinstance(values, dict):
        return {key: value.replace("$", "$$") for key, value in values.items()}
    return [value.replace("$", "$$") for value in values]


def document(folder, policy, images, values):
    """Compose JSON. The names of its services are this application's own, as
    Docker also gives them out on every network that other applications join."""
    services, networks, volumes = {}, {"default": {}}, {}
    for name, spec in policy["containers"].items():
        service = {
            "image": images[name], "pull_policy": "never", "restart": spec["restart"], "user": spec["user"],
            "read_only": True, "tmpfs": sorted({"/tmp", *spec.get("temp", [])}), "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"], "labels": {OWNER: policy["name"]},
            "networks": ["default", *spec["networks"]],
        }
        if spec["container"]:
            service["container_name"] = spec["container"]
        if spec["memory"]:
            service["mem_limit"] = service["memswap_limit"] = spec["memory"]
        for network in spec["networks"]:
            networks[network] = {"name": network, "external": True}
        mounts = [{"type": "volume", "source": volume, "target": at} for volume, at in spec["volumes"].items()]
        mounts += [{"type": "bind", "source": shared(folder, source), "target": at, "read_only": True,
                    "bind": {"create_host_path": False}} for at, source in spec["mounts"].items()]
        mounts += [{"type": "bind", "source": secret_file(folder, secret), "target": f"{INSIDE}/{secret}", "read_only": True,
                    "bind": {"create_host_path": False}}
                   for secret in sorted(set(spec.get("secretFiles", {}).values()))]
        volumes.update({volume: {} for volume in spec["volumes"]})
        if mounts:
            service["volumes"] = mounts
        port = spec["port"]
        if spec["publish"]:
            service["ports"] = [f"127.0.0.1:{port}:{port}"]
        if spec["health"]:
            service["healthcheck"] = {
                "test": ["CMD", "curl", "-q", "--noproxy", "*", "--silent", "--fail", "--output", "/dev/null",
                         f"http://127.0.0.1:{port}{spec['health']}"],
                "interval": "5s", "timeout": "3s", "retries": max(1, policy["wait"] // 5),
            }
        if spec.get("command"):
            service["command"] = escaped(spec["command"])
        if spec.get("ready"):
            service["healthcheck"] = {"test": ["CMD", *escaped(spec["ready"])], "interval": "2s", "timeout": "3s",
                                      "retries": max(1, policy["wait"] // 2)}
        environment = escaped(spec.get("variables", {}))
        environment.update({key: f"{INSIDE}/{secret}" for key, secret in spec.get("secretFiles", {}).items()})
        if environment:
            service["environment"] = environment
        if name == "worker":
            service["environment"] = {"KSCRIPT_ENV": "prod", **environment, **escaped(values)}
            needed = {f"{policy['name']}-{other}": {"condition": "service_healthy"}
                      for other, beside in policy["containers"].items() if other != "worker" and beside.get("ready")}
            if needed:
                service["depends_on"] = needed
            if policy["secrets"]:
                service["env_file"] = [str(folder / ".secret")]
        services[f"{policy['name']}-{name}"] = service
    return {"services": services, "networks": networks, "volumes": volumes}


def stack(folder, policy, images, values, *args, timeout):
    docker("compose", "--project-name", policy["name"], "--env-file", "/dev/null", "--file", "-", *args,
           timeout=timeout, content=json.dumps(document(folder, policy, images, values)).encode())


def start(folder, policy, images, values):
    wait = policy["wait"]
    stack(folder, policy, images, values, "up", "--detach", "--no-build", "--pull", "never", "--remove-orphans",
          "--wait", "--wait-timeout", str(wait), timeout=wait + 60)


def pull(policy, images, registry):
    """With a login from the request, its token is on this disk only while it is used."""
    if not registry:
        for image in sorted(set(images.values())):
            docker("pull", "--quiet", image, timeout=300)
        return
    with tempfile.TemporaryDirectory(prefix="kscript-login-") as private:
        # An entry without a helper keeps the login in this folder, whatever helpers are installed.
        write(Path(private) / "config.json", json.dumps({"auths": {registry["host"]: {}}}))
        env = dict(ENV, DOCKER_CONFIG=private)
        docker("login", registry["host"], "--username", registry["user"], "--password-stdin",
               timeout=60, content=registry["token"].encode(), env=env)
        for image in sorted(set(images.values())):
            docker("pull", "--quiet", image, timeout=300, env=env)


def inspect(name):
    found = docker("container", "inspect", name, timeout=20, check=False)
    return json.loads(found.stdout)[0] if found.returncode == 0 else None


def unclaimed(policy):
    """Compose would remove, as leftovers, what another tool started under this
    project name. Refuse instead."""
    found = docker("container", "ls", "--all", "--quiet", "--filter",
                   f"label=com.docker.compose.project={policy['name']}", timeout=30)
    for container in found.stdout.decode().split():
        labels = (inspect(container) or {"Config": {}})["Config"].get("Labels") or {}
        require(labels.get(OWNER) == policy["name"])


def owned(policy, container):
    return (container["Config"].get("Labels") or {}).get(OWNER) == policy["name"]


def restore(folder, policy, moved):
    """Bring back the containers that stood where this application goes. One
    that fails does not keep the others down, and stays on record."""
    left = []
    for item in reversed(moved):
        name, running, restart = item
        try:
            if inspect(name + ASIDE) is not None:
                current = inspect(name)
                if current is not None:
                    require(owned(policy, current))
                    docker("rm", "--force", name, timeout=60)
                docker("rename", name + ASIDE, name, timeout=20)
            docker("update", "--restart", restart, name, timeout=20)
            if running:
                docker("start", name, timeout=60)
        except (OSError, subprocess.SubprocessError, ValueError):
            left.insert(0, item)
    write(folder / MOVED, json.dumps(left))
    require(not left)


def aside(folder):
    """What an interrupted deployment had moved, so that this one can bring it back."""
    moved = stored(folder / MOVED, [])
    require(isinstance(moved, list) and len(moved) <= 32)
    for item in moved:
        require(isinstance(item, list) and len(item) == 3 and type(item[1]) is bool)
        text(item[0], LABEL)
        text(item[2], r"no|always|unless-stopped|on-failure(:[0-9]{1,9})?")
    return moved


def set_aside(folder, policy, moved):
    """Stop and rename containers that another deployment made. They are kept."""
    for name in policy["setAside"]:
        found = inspect(name)
        if found is None or owned(policy, found):
            continue
        # Stopping such a container would remove it.
        require(inspect(name + ASIDE) is None and not found["HostConfig"].get("AutoRemove"))
        if name not in [item[0] for item in moved]:
            rule = found["HostConfig"]["RestartPolicy"]
            restart = rule["Name"] or "no"
            if restart == "on-failure" and rule.get("MaximumRetryCount"):
                restart += f":{rule['MaximumRetryCount']}"
            moved.append([name, found["State"]["Running"], restart])
            # On disk before anything moves. A crash or a timeout can come at any step.
            write(folder / MOVED, json.dumps(moved))
        docker("rename", name, name + ASIDE, timeout=20)
        docker("update", "--restart", "no", name + ASIDE, timeout=20)
        docker("stop", name + ASIDE, timeout=60)


def stored(path, default):
    require(not path.is_symlink())
    if not path.exists():
        return default
    require(path.is_file() and path.stat().st_mode & 0o077 == 0)
    with path.open("rb") as stream:
        data = stream.read(1048577)
    require(len(data) <= 1048576)
    return json.loads(data)


def history(folder):
    """Releases, newest first: the images and the settings that they ran with. An
    image in it may have left the policy since. It can only be recovered to, as
    it ran until then, never asked for."""
    items = stored(folder / RELEASES, [])
    require(isinstance(items, list) and len(items) <= 32)
    for item in items:
        require(isinstance(item, dict) and set(item) == {"images", "containers"})
        validate_containers(item["containers"])
        require(isinstance(item["images"], dict) and set(item["images"]) == set(item["containers"]))
        for image in item["images"].values():
            text(image, f"{REPOSITORY}@{DIGEST}", 327)
    return items


def prune(policy, kept):
    """Remove older images of this application's own repositories. Failure is harmless."""
    names = {image for item in kept for image in item["images"].values()}
    for repository in policy["repositories"]:
        try:
            shown = docker("image", "ls", "--digests", "--format", "{{.Repository}}@{{.Digest}}", repository, timeout=30)
            for image in sorted(set(shown.stdout.decode().split()) - names):
                if re.fullmatch(f"{REPOSITORY}@{DIGEST}", image) and image.split("@")[0] == repository:
                    docker("image", "rm", image, timeout=60, check=False)
        except (OSError, subprocess.SubprocessError):
            return


def run_task(folder, policy, items, name):
    require(isinstance(name, str) and name in policy["tasks"] and items and os.getuid() != 0)
    task = policy["tasks"][name]
    image = items[0]["images"].get(task["container"])
    require(allowed(policy, image))
    memory = policy["containers"][task["container"]]["memory"]
    command = ["run", "--rm", "--pull", "never", "--network", "none", "--read-only", "--tmpfs", "/tmp",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
               "--user", f"{os.getuid()}:{os.getgid()}", "--env", "KSCRIPT_ENV=prod",
               "--name", f"{policy['name']}-task-{name}", "--label", f"{OWNER}={policy['name']}"]
    if memory:
        command += ["--memory", memory, "--memory-swap", memory]
    for at, source in task["writes"].items():
        command += ["--mount", f"type=bind,source={shared(folder, source)},target={at}"]
    try:
        subprocess.run([DOCKER, *command, image, *task["command"]], env=ENV, check=True, timeout=300,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        # Only the client stopped. The container would go on writing.
        docker("rm", "--force", f"{policy['name']}-task-{name}", timeout=60, check=False)
        raise


def values_of(policy, given):
    require(isinstance(given, dict) and set(given) == set(policy["variables"]))
    for value in given.values():
        require(isinstance(value, str) and 0 < len(value) <= 16384 and "\0" not in value)
    return given


def receive_stack(policy, request):
    validate_stack(policy)
    require(isinstance(request, dict))
    action = request.get("action")
    if action == "deploy":
        settings = SETTINGS | ({"secretFiles"} & set(policy))
        require(set(request) == settings | {"action", "images", "values", "registry"})
        for field in settings:
            require(json.dumps(request[field], sort_keys=True) == json.dumps(policy[field], sort_keys=True))
        images, values, registry = request["images"], values_of(policy, request["values"]), request["registry"]
        require(isinstance(images, dict) and set(images) == set(policy["containers"]))
        require(all(allowed(policy, image) for image in images.values()))
        if registry != {}:
            require(policy["registryLogin"] and isinstance(registry, dict) and set(registry) == {"host", "user", "token"})
            # An image beside the application can come from a registry that needs no login.
            require(images["worker"].split("/")[0] == registry["host"])
            text(registry["user"], r"[A-Za-z0-9][A-Za-z0-9_.\[\]-]{0,127}")
            text(registry["token"], r"[!-~]+", 16384)
    else:
        require(action in ("rollback", "task"))
        require(set(request) == {"version", "name", "action", "folder", "task"})
        require(all(request[field] == policy[field] for field in ("version", "name", "folder")))
        require((request["task"] == "") == (action == "rollback"))
    folder = Path(policy["folder"])
    require(folder.resolve(strict=True) == folder and folder.stat().st_mode & 0o022 == 0)
    fd = os.open(folder, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        items = history(folder)
        if action == "task":
            return run_task(folder, policy, items, request["task"])
        known = stored(folder / VALUES, {})
        require(isinstance(known, dict))
        if action == "rollback":
            known = values_of(policy, known)
            require(len(items) >= 2 and policy["keep"] >= 2)
            images, values = items[1]["images"], known
            require(set(images) == set(policy["containers"]) and all(allowed(policy, image) for image in images.values()))
        # Without generated secrets the file of an earlier deployment stays as it is.
        if policy["secrets"]:
            ensure_secrets(folder / ".secret", policy["secrets"])
        ensure_files(folder, policy.get("secretFiles", []))
        if action == "deploy":
            pull(policy, images, registry)
            # A variable that is new now has no earlier value to go back to.
            known = {key: known.get(key, value) for key, value in values.items()}
        unclaimed(policy)
        # What ran before comes back with the settings that it had, not the new ones.
        previous = items[0] if items else None
        moved = aside(folder)
        try:
            set_aside(folder, policy, moved)
            start(folder, policy, images, values)
            release = {"images": images, "containers": policy["containers"]}
            updated = ([release] + [item for item in items if item["images"] != images])[:policy["keep"]]
            write(folder / VALUES, json.dumps(values))
            write(folder / RELEASES, json.dumps(updated))
            write(folder / MOVED, "[]")
        except (OSError, subprocess.SubprocessError, ValueError):
            try:
                if previous:
                    start(folder, dict(policy, containers=previous["containers"]), previous["images"], known)
                else:
                    # Volumes stay. The names are free again for what stood here before.
                    stack(folder, policy, images, values, "down", "--timeout", "10", timeout=60)
            finally:
                restore(folder, policy, moved)
            raise
        if policy["prune"]:
            prune(policy, updated)
    finally:
        os.close(fd)


def main(arguments, stream):
    """`--name NAME` in a forced command ties a key to one application of version 2."""
    only = None
    if arguments:
        require(len(arguments) == 2 and arguments[0] == "--name")
        only = text(arguments[1], LABEL)
    request = read_request(stream)
    require(isinstance(request, dict))
    if request.get("version") == 2:
        name = text(request.get("name"), LABEL)
        # A key without a name was made for the one application of version 1.
        require(only == name)
        policy = read_policy(POLICIES / f"{name}.json")
        require(policy.get("name") == name)
        return receive_stack(policy, request)
    require(only is None)
    return receive(read_policy(), request)


if __name__ == "__main__":
    try:
        main(sys.argv[1:], sys.stdin.buffer)
    except (OSError, TypeError, AttributeError, ValueError, KeyError, subprocess.SubprocessError, RecursionError):
        sys.exit("Deployment refused or failed. Check the remote state.")
