"""Starts the real images of kscript/run, and an application with its database the way the receiver does.

    python3 -B tests/real_images.py KSCRIPT [SERVICE] [--only postgres,redis,make]

Needs Docker and fetches each image that is missing. Containers, volumes and files are its own, and gone at
the end. SERVICE is a kscript-services of this machine. Outside Linux psql asks the database."""

import argparse
import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY / "providers/kscript-server/remote"))
import receiver  # noqa: E402

PROVIDERS = re.findall(r'^export const (\w+)Image: string = "([^"]+)"',
                       (REPOSITORY / "libraries/kscript-run/src/images.kscript").read_text(), re.M)
DOCKER = str(Path(shutil.which("docker") or "docker").resolve())
UBUNTU = "docker.io/library/ubuntu@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09"


def docker(*args, check=True):
    return subprocess.run([DOCKER, *args], check=check, capture_output=True, timeout=300).stdout.decode()


def project(cli, root, environment, env):
    (root / "environments").mkdir(parents=True)
    (root / "kscript.json").write_text('{"schemaVersion":1,"dependencies":{}}')
    (root / "main.kscript").write_text('echo "ready"\n')
    for package in ("kscript/run", "kscript/server"):
        subprocess.run([cli, "lib", "add", package], cwd=root, env=env, check=True, capture_output=True, timeout=120)
    (root / "environments/local.kscript").write_text(environment)


def result(cli, root, env, *args):
    done = subprocess.run([cli, *args], cwd=root, env=env, capture_output=True, timeout=600)
    assert done.returncode == 0, (args, done.stdout.decode()[-3000:], done.stderr.decode()[-3000:])
    return json.loads(done.stdout)["result"], done.stdout.decode() + done.stderr.decode()


def started(cli, root, name, env):
    """`kscript run` starts the image with every limit, waits until it answers and runs the script after it."""
    project(cli, root, 'import "kscript/run" as environment\nenvironment local {\n    run(as: script, entry: "main.kscript")\n'
                       f"    provide({name})\n}}\n", env)
    result(cli, root, env, "deploy", "--lock")
    plan, _ = result(cli, root, env, "run", "--env", "local", "--plan")
    secrets = plan["required"]
    given = {key: f"{number:02d}" + "a1" * 31 for number, key in enumerate(secrets)}
    grants = [part for key in secrets for part in ("--pass-env", key)]
    before, volumes = time.monotonic(), set(docker("volume", "ls", "--quiet").split())
    try:
        found, printed = result(cli, root, dict(env, **given), "run", "--env", "local", "--docker", DOCKER, *grants)
    finally:
        for volume in set(docker("volume", "ls", "--quiet").split()) - volumes:
            if re.fullmatch("kscript-[0-9a-f]{64}", volume):
                docker("volume", "rm", volume, check=False)
    assert "ready" in json.dumps(found) and not any(value in printed for value in given.values()), printed
    print(f"{name}: ready and gone again after {time.monotonic() - before:.1f} s", flush=True)


def beside(cli, root, env, service):
    """The receiver starts the database, waits for it, and the application reaches it with the password file."""
    names = dict(PROVIDERS)
    image = UBUNTU if service else names["postgres"]
    project(cli, root, 'import "kscript/run" as environment\nimport "kscript/server" as target\nenvironment local {\n'
                       '    run(as: site, entry: "main.kscript", port: 8080)\n    provide(postgres, database: "shop")\n'
                       f'    deploy(to: target(project: "ksreal{os.getpid()}", folder: "/srv/shop", access: target.Access(), '
                       f'image: "{image}", networks: []))\n}}\n', env)
    result(cli, root, env, "deploy", "--lock")
    plan, _ = result(cli, root, env, "deploy", "--env", "local", "--plan")
    request = json.loads((plan["steps"][-1] if "steps" in plan else plan)["input"])
    name = request["name"]
    folder = root / "server"
    folder.mkdir(mode=0o755)
    worker = request["containers"]["worker"]
    worker["user"] = f"{os.getuid()}:{os.getgid()}"
    worker["ready"] = ["test", "-e", "/tmp/ok"]
    if service:
        (folder / "service").mkdir()
        shutil.copy(service, folder / "service/kscript-services")
        (folder / "service/kscript-services").chmod(0o700)
        config = folder / "service/kscript-services.json"
        config.write_text(json.dumps({"database": f"postgresql://app@{name}-postgres:5432/shop", "privateNetwork": True,
                                      "databasePasswordFile": "/run/secrets/DATABASE_PASSWORD"}))
        config.chmod(0o600)
        worker["mounts"] = {"/app/service": "service"}
        ask = "/app/service/kscript-services check"
    else:
        ask = f'PGPASSWORD="$(cat "$DATABASE_PASSWORD_FILE")" psql -h {name}-postgres -U app -d shop -c "SELECT 1"'
    worker["command"] = ["sh", "-c", ask + " && touch /tmp/ok && exec sleep 600"]
    policy = {key: value for key, value in request.items() if key not in ("action", "images", "values", "registry")}
    policy.update(repositories=[], approved=sorted(set(request["images"].values())), setAside=[],
                  registryLogin=False, prune=False)
    # The documented folder is /srv/shop. Only its place differs here.
    receiver.Path = lambda path: folder if path == "/srv/shop" else Path(path)
    receiver.DOCKER = DOCKER
    receiver.ENV.clear()
    receiver.ENV.update(PATH=os.environ["PATH"], HOME=os.environ["HOME"])
    try:
        before = time.monotonic()
        receiver.receive_stack(copy.deepcopy(policy), copy.deepcopy(request))
        print(f"postgres beside an application: healthy after {time.monotonic() - before:.1f} s", flush=True)
        password = (folder / ".secrets/DATABASE_PASSWORD").read_text()
        ids = docker("container", "ls", "--quiet", "--filter", f"label=com.docker.compose.project={name}").split()
        assert len(ids) == 2, ids
        shown = docker("container", "inspect", *ids)
        assert password not in shown and "/run/secrets/DATABASE_PASSWORD" in shown
        assert all(item["HostConfig"]["ReadonlyRootfs"] and not item["NetworkSettings"]["Ports"].get("5432/tcp") for item in json.loads(shown))
        # The next deployment finds the same database with the same password.
        sql = "CREATE TABLE kept (id int)"
        [database] = docker("container", "ls", "--quiet", "--filter", f"label=com.docker.compose.project={name}",
                            "--filter", f"label=com.docker.compose.service={name}-postgres").split()
        docker("exec", database, "psql", "-U", "app", "-d", "shop", "-c", sql)
        receiver.receive_stack(copy.deepcopy(policy), copy.deepcopy(request))
        assert (folder / ".secrets/DATABASE_PASSWORD").read_text() == password
        assert "0 rows" in docker("exec", database, "psql", "-U", "app", "-d", "shop", "-c", "SELECT * FROM kept")
    finally:
        subprocess.run([DOCKER, "compose", "--project-name", name, "down", "--volumes", "--timeout", "5"],
                       capture_output=True, timeout=120)


def new_project(cli, service, root):
    """`kscript make app` with PostgreSQL, and the command that its guide names, twice."""
    from new_projects import Install, ask, opened, serving

    root.mkdir()
    install = Install(Path(cli), service, root)
    made = install.run("make", "app", "shop", "--api", "--no-auth", "--database", "postgres", "--docker", "--port", "18750")
    opened(root / "shop")
    [line] = [line for line in made["next"] if line.startswith("kscript serve")]
    volumes = set(docker("volume", "ls", "--quiet").split())
    try:
        for number in (1, 2):
            command = ["bash", "-c", "exec " + line.replace("kscript", str(install.cli), 1)]
            with serving(command, root / "shop", install.env) as (address, _):
                assert ask(address, "/api/notes", {"text": f"Milk {number}"})[0] == 201
                found = json.loads(ask(address, "/api/notes")[1])
                assert found["total"] == number, found
    finally:
        for volume in set(docker("volume", "ls", "--quiet").split()) - volumes:
            if re.fullmatch("kscript-[0-9a-f]{64}", volume):
                docker("volume", "rm", volume, check=False)
    print("A new project started PostgreSQL, kept a note and found it again.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=lambda text: str(Path(text).resolve(strict=True)))
    parser.add_argument("service", nargs="?", type=lambda text: Path(text).resolve(strict=True))
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    only = [word for word in args.only.lower().split(",") if word]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci")
        failed = {}
        for name, _ in PROVIDERS:
            if not only or name.lower() in only:
                # One run tells of every image.
                try:
                    started(args.cli, root / name, name, env)
                except AssertionError as error:
                    failed[name] = str(error)
                    print(f"{name}: failed", flush=True)
        if not only or "postgres" in only:
            beside(args.cli, root / "beside", env, args.service if sys.platform == "linux" else None)
        if args.service and (not only or "make" in only):
            new_project(args.cli, args.service, root / "make")
        assert not failed, "\n\n".join(f"{name}: {why}" for name, why in failed.items())


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    main()
