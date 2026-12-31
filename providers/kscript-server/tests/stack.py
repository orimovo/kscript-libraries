"""Container deployments: locked plans, the server's policy and the receiver's recovery.

Run with python3 -B providers/kscript-server/tests/stack.py /path/to/kscript. No SSH, Docker or
network. The receiver part needs Linux or macOS and uses a fake Docker in a disposable folder."""

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch


PACKAGE = Path(__file__).resolve().parents[1]
HEX = {name: name * 64 for name in "abcdef"}
BASE = "docker.io/library/debian@sha256:" + HEX["a"]
FRONT = "docker.io/nginxinc/nginx-unprivileged@sha256:" + HEX["b"]
SETTINGS = '''import "kscript/server" as server
let base = "docker.io/library/debian@sha256:" + "a"->repeat(64)
let front = "docker.io/nginxinc/nginx-unprivileged@sha256:" + "b"->repeat(64)
let access = server.Access(hostVar: "SITE_HOST")
let app = server.Build(
    repository: "ghcr.io/acme/shop", base: base, project: "site", entry: "web.kscript",
    programs: {index: "tools/index.kscript"}, copy: {"/app/public": "public"}, packages: ["tzdata"],
    compiler: {version: "0.14.0", sha256: "c"->repeat(64)}
)
let proxy = server.Container(
    build: server.Build(repository: "ghcr.io/acme/shop", base: front, copy: {"/etc/nginx/conf.d/default.conf": "site/_deploy/nginx.conf"}),
    container: "shop-front", networks: ["edge"], mounts: {"/usr/share/nginx/html/v": "v"}, memory: "128m", port: 8080, health: "/healthz"
)
let target = server {
    name: "shop", folder: "/opt/shop", access: access, build: app, sitePort: 8080, health: "/",
    container: "shop-web", networks: ["edge", "db_net"], volumes: {data: "/data"}, mounts: {"/app/releases": "v"},
    memory: "1g", services: {front: proxy}, variables: ["DATABASE_URL"], secrets: ["APP_KEY"],
    tasks: {index: server.Task(command: ["/app/bin/index", "--write", "/data"], writes: {"/data/v": "v"})},
    registry: server.Registry(pull: true), setAside: ["shop-old"]
}
'''


def planner(cli, root):
    shutil.copytree(PACKAGE, root / PACKAGE.name)
    (root / "kscript.json").write_text(json.dumps(
        {"schemaVersion": 1, "dependencies": {"kscript/server": {"path": PACKAGE.name}}}))
    entry = root / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_ENV="ci", KSCRIPT_HOME=str(root / "home"), DATABASE_URL="never-emit")

    def run(source, error=None):
        entry.write_text(SETTINGS + source)
        for command in (["lock", entry.name], ["run", entry.name, "--locked"]):
            done = subprocess.run([cli, *command], cwd=root, env=env, capture_output=True, timeout=120)
            assert b"never-emit" not in done.stdout + done.stderr
            result = json.loads(done.stdout)
            if done.returncode:
                assert result["diagnostics"][0]["code"] == error, (result, source)
                return None
        assert error is None, source
        return result["result"]["output"]

    lines = run('''
echo server.deploy("shop", target)->toJson()
echo server.policy(target)
let back = server { name: "shop", folder: "/opt/shop", access: access, action: "rollback" }
echo server.deploy("shop", back)->toJson()
let files = server {
    name: "shop", folder: "/opt/shop", access: access, action: "upload",
    upload: server.Upload(source: "dist", to: "v", versionVar: "SHOP_VERSION", require: "SHA256SUMS", task: "index")
}
echo server.deploy("shop", files)->toJson()
let tied = server {
    name: "shop", folder: "/opt/shop", access: access, action: "upload",
    upload: server.Upload(source: "dist", to: "v", versionVar: "SHOP_VERSION", restricted: true)
}
echo server.deploy("shop", tied)->toJson()
''').splitlines()
    plan, policy, rollback, upload, tied = map(json.loads, lines)
    steps = plan["steps"]
    assert list(plan) == ["steps"]
    assert [(s["program"], s["args"][2] if s["program"] == "docker" else "") for s in steps] == [
        ("docker", "login"), ("docker", "build"), ("docker", "push"), ("docker", "image"),
        ("docker", "build"), ("docker", "push"), ("docker", "image"), ("ssh", "")]
    # No Docker command uses a login of the machine, and the token is only ever on stdin.
    assert all(s["args"][:2] == ["--config", "${temp:DOCKER}"] for s in steps[:-1])
    assert steps[0]["input"] == "${env:GHCR_TOKEN}"
    assert not any("GHCR_TOKEN" in arg for s in steps for arg in s["args"])
    assert [s.get("digest") for s in steps if s.get("digest")] == ["IMAGE_FRONT", "IMAGE_WORKER"]
    tags = [s["args"][s["args"].index("--tag") + 1] for s in steps if "--tag" in s["args"]]
    assert tags == ["ghcr.io/acme/shop:${part:DEPLOY_RELEASE}-front", "ghcr.io/acme/shop:${part:DEPLOY_RELEASE}"]
    front, worker = (s["input"].splitlines() for s in steps if "--tag" in s["args"])
    assert 'COPY ["site/_deploy/nginx.conf","/stage/etc/nginx/conf.d/default.conf"]' in front
    assert not any("apt-get" in line or "kscript build" in line for line in front)
    assert all(line.split()[1] == BASE for line in worker if line.startswith("FROM "))
    assert any(line.startswith("ADD --checksum=sha256:" + HEX["c"]) for line in worker)
    assert 'COPY ["site","."]' in worker and worker[-2] == "USER 65532:65532"
    # `kscript build` downloads the libraries that the project does not keep, with curl.
    start = worker.index(f"FROM {BASE} AS build")
    stage = worker[start + 1:next(i for i in range(start + 1, len(worker)) if worker[i].startswith("FROM "))]
    installed, = (line.split() for line in stage if "apt-get install" in line)
    assert "curl" in installed and "ca-certificates" in installed, installed
    # The program may read what the server gives it, and the image holds no file with settings.
    assert worker[-1] == ('CMD ["/app/worker","--serve","--listen-public","0.0.0.0:8080",'
                          '"--read-env","APP_KEY","--read-env","DATABASE_URL"]')
    copied = worker.index('COPY ["site","."]')
    compiled = [number for number, line in enumerate(worker) if '"/opt/kscript/kscript","build"' in line]
    assert len(compiled) == 2 and all('"--env","prod"' in worker[number] for number in compiled)
    assert any(".env*" in line for line in worker[copied:compiled[0]])
    assert 'RUN ["chown","65532:65532","/data"]' in worker
    request = json.loads(steps[-1]["input"])
    assert request["images"] == {"front": "ghcr.io/acme/shop@${digest:IMAGE_FRONT}",
                                 "worker": "ghcr.io/acme/shop@${digest:IMAGE_WORKER}"}
    assert request["values"] == {"DATABASE_URL": "${env:DATABASE_URL}"}
    assert "${host:SITE_HOST}" in steps[-1]["args"] and "IdentityFile=${file:DEPLOY_SSH_KEY}" in steps[-1]["args"]
    assert set(steps[-1]["values"]) == {"SITE_HOST", "DEPLOY_SSH_KEY", "DEPLOY_KNOWN_HOSTS", "DATABASE_URL",
                                        "GHCR_USER", "GHCR_TOKEN"}
    assert [s["program"] for s in rollback["steps"]] == ["ssh"]
    assert json.loads(rollback["steps"][0]["input"]) == {
        "version": 2, "name": "shop", "folder": "/opt/shop", "action": "rollback", "task": ""}
    send, after = upload["steps"]
    assert send["program"] == "rsync" and send["files"] == ["${folder:DEPLOY_ROOT}/dist/SHA256SUMS"]
    assert send["args"][-1] == "ubuntu@${host:SITE_HOST}:/opt/shop/v/${part:SHOP_VERSION}/"
    assert json.loads(after["input"])["task"] == "index"
    # rrsync puts its own folder before the path.
    assert tied["steps"][0]["args"][-1] == "ubuntu@${host:SITE_HOST}:./${part:SHOP_VERSION}/"

    # What the application saves: kscript-services with its files in a volume, and the migrations first.
    parts = ('repository: "ghcr.io/acme/shop", base: base, entry: "web.kscript", programs: {migrate: "database/migrate.kscript"}, '
             'migrate: "migrate", compiler: {version: "0.14.0", sha256: "c"->repeat(64)}, services: SERVICES')
    services = 'server.Services(release: "catalog/576.1", sha256: "d"->repeat(64), stores: ["database", "shared"])'
    kept = parts.replace("SERVICES", services)
    mounted = parts.replace("SERVICES", 'server.Services(release: "catalog/576.1", sha256: "d"->repeat(64))')
    saved = ('server {{ name: "shop", folder: "/opt/shop", host: "x.example.org", sitePort: 8080, registry: server.Registry(), '
             'build: server.Build({}), {} }}')
    one, two, three = map(json.loads, run(f'''
echo server.deploy("shop", {saved.format(kept, 'volumes: {data: "/data"}')})->toJson()
echo server.deploy("shop", {saved.format(mounted, "mounts: {" + '"/app/service/kscript-services.json": "kscript-services.json"' + "}")})->toJson()
echo [server.recipe(server.Build({kept}), port: 8080, folders: ["/data"])]->toJson()
''').splitlines())
    first, second = (next(s["input"] for s in plan["steps"] if "--tag" in s["args"]) for plan in (one, two))
    assert three == [first.replace("FROM ", "FROM --platform=linux/amd64 ")]
    lines = first.splitlines()
    file = "https://github.com/orimovo/kscript-libraries/releases/download/catalog%2F576.1/kscript-services-linux-x64"
    assert f"ADD --checksum=sha256:{HEX['d']} {file} /app/service/kscript-services" in lines
    [config] = [line.split("'")[1] for line in lines if line.startswith("RUN echo ")]
    assert json.loads(config) == {"database": "/data/database.sqlite", "shared": {"path": "/data/shared.sqlite"}}
    assert any("chmod 600 /app/service/kscript-services.json" in line for line in lines)
    # What a copied folder brings along: its settings, its history and its local data.
    [cleaned] = [line for line in lines if line.startswith("RUN find /stage")]
    assert all(f'-name {name} ' in cleaned for name in ('".env*"', ".git", ".kscript"))
    command = json.loads(lines[-1].removeprefix("CMD "))
    assert command[:2] == ["/bin/sh", "-c"] and lines[-2] == "USER 65532:65532"
    before, app = command[2].split(" && exec ")
    assert before == "/app/bin/migrate --service /app/service/kscript-services"
    assert app == "/app/worker --serve --listen-public 0.0.0.0:8080 --service /app/service/kscript-services"
    # A configuration of the server is no part of the image.
    assert "RUN echo" not in second and json.loads(two["steps"][-1]["input"])["containers"]["worker"]["mounts"] == {
        "/app/service/kscript-services.json": "kscript-services.json"}
    wrong = [saved.format(kept, 'memory: "1g"'), saved.format(mounted, 'memory: "1g"'),
             saved.format(kept.replace('"d"->repeat(64)', '""'), 'volumes: {data: "/data"}'),
             saved.format(kept.replace('"d"->repeat(64)', '"D"->repeat(64)'), 'volumes: {data: "/data"}')]
    wrong += [saved.format(kept.replace(old, new), 'volumes: {data: "/data"}') for old, new in [
        ('"catalog/576.1"', '"latest"'), ('"catalog/576.1"', '"catalog/../../x"'), ('"catalog/576.1"', '"catalog/1..2"'),
        ('"shared"]', '"postgresql://app:secret@db.example.org/shop"]'), ('"shared"]', '"database"]'),
        ('"shared"])', '"shared"], folder: "/data; id")'),
        # A password in each place where PostgreSQL or Redis reads one.
        *[('stores: ["database", "shared"]', f'stores: ["shared"], database: "{address}"') for address in (
            "postgresql://app:pw@db/shop", "postgresql://app:pw/x@db/shop", "postgresql://app@db/shop?password=pw",
            "postgresql:///shop?host=db&user=app&password=pw", "postgresql://app@db/shop?sslmode=disable&password=pw",
            "postgresql://app@pw@db/shop", "postgresql://app?x:pw@db/shop")],
        *[('stores: ["database", "shared"]', f'stores: ["shared"], redis: "{address}"') for address in (
            "redis://:pw@db", "redis://app:p/w@db", "redis://db/0?password=pw")],
        ('"catalog/576.1"', '"catalog/576.1\\nRUN id"'), ('"catalog/576.1"', '"catalog/576.1 /x"'),
        ('"shared"])', '"shared"], folder: "/data\\nRUN id")'), ('"shared"])', '"shared"], folder: "/data\'")'),
        ('"web.kscript"', '"web.kscript\\"]"'), ('"database/migrate.kscript"', '"database/migrate\\n.kscript"'),
        ('"d"->repeat(64)', '"d"->repeat(63) + "\\n"'), ('migrate: "migrate"', 'migrate: "other"'),
        ('migrate: "migrate"', 'command: ["/app/worker"], migrate: "migrate"')]]
    for target in wrong:
        run(f"echo server.policy({target})", error="KS_THROW")
    for address in ("postgresql://app@db:5432/shop?sslmode=disable&connect_timeout=5", "postgresql://app@db/shop"):
        named = kept.replace('stores: ["database", "shared"]', f'stores: ["shared"], database: "{address}"')
        run(f"echo server.policy({saved.format(named, 'volumes: {data: \"/data\"}, secretFiles: [\"DATABASE_PASSWORD\"]')})")
    run(f"echo server.recipe(server.Build({kept}), port: 8080)", error="KS_THROW")

    build = 'server.policy(server {{ name: "shop", folder: "/opt/shop", host: "x.example.org", build: server.Build({}) }})'
    good = 'repository: "ghcr.io/acme/shop", base: base, copy: {"/app": "public"}'
    plain = 'server.policy(server {{ name: "shop", folder: "/opt/shop", host: "x.example.org", image: base, {} }})'
    bad = [build.format(good.replace('base: base', 'base: "debian:latest"')),
           build.format(good.replace("ghcr.io/acme/shop", "ghcr.io/acme/shop:latest")),
           build.format(good.replace('"public"', '"../secrets"')), build.format(good.replace('"public"', '".env"')),
           build.format(good.replace('"/app"', '"/app/../etc"')), build.format(good.replace(', copy: {"/app": "public"}', "")),
           build.format(good + ', entry: "web.kscript"'), build.format(good + ', environment: "../x"'), build.format(good + ', project: "/etc"'),
           build.format(good + ', packages: ["--allow-unauthenticated"]'), build.format(good + ', packages: ["a;id"]'),
           build.format(good + ', command: ["a", "b' + "\\nRUN id" + '"]'),
           build.format(good + ", command: ['${env:GHCR_TOKEN}']"), build.format(good + ', platform: "windows/amd64"'),
           build.format(good + ', entry: "web.kscript", compiler: {version: "0.14.0", sha256: "latest"}'),
           build.format(good + ', entry: "web.kscript", compiler: {version: "0.14.0/../../x", sha256: "c"->repeat(64)}')]
    bad += [plain.format(setting) for setting in [
        'networks: ["host"]', 'networks: ["edge", "edge"]', 'networks: ["-x"]', 'mounts: {"/x": "../etc"}',
        'mounts: {"/x": "/etc"}', 'mounts: {"/x": ".secret"}', 'volumes: {data: "/"}', 'volumes: {data: "data"}',
        'memory: "lots"', 'publish: true', 'container: "a b"', 'variables: ["PATH"]', 'variables: ["A", "A"]',
        'variables: ["APP_KEY"], secrets: ["APP_KEY"]', 'values: {PATH: "x"}', 'values: {A: ""}', 'values: {A: 1}',
        "values: {A: 'x${file:DEPLOY_SSH_KEY}'}", 'values: {A: "x"}, variables: ["A"]',
        'values: {A: "x"}, secrets: ["A"]', 'services: {worker: server.Container(image: base)}', 'services: {x: server.Container(image: "x")}',
        'services: {x: server.Container(image: base, user: "0:0")}', 'tasks: {x: server.Task(command: ["id"], container: "none")}',
        'tasks: {x: server.Task(command: ["id"], writes: {"/x": "../y"})}', 'task: "x"', 'setAside: ["a/b"]',
        'access: access', 'registry: server.Registry(userVar: "X", tokenVar: "X")']]
    bad += ['server.deploy("shop", server { name: "shop", folder: "/opt", access: access, action: "upload", '
            f'upload: server.Upload({text}) }})' for text in [
                'source: "dist", to: "v"', 'source: "../dist", to: "v/x"', 'source: "dist", to: "../../etc/x"',
                'source: "dist", to: "v/x", versionVar: "lower"', 'source: "dist", to: "v/x", maxDelete: 0']]
    bad += ['server.deploy("shop", server { name: "shop", folder: "/opt/shop", access: access, action: "upload" })',
            'server.deploy("shop", server { name: "shop", folder: "/opt/shop", access: access, action: "task" })',
            'server.deploy("shop", server { name: "shop", folder: "/opt/shop", host: "x.example.org", image: base, action: "task" })',
            'server.deploy("other", target)']
    beside = 'server {{ name: "shop", folder: "/opt/shop", host: "x.example.org", image: base, sitePort: 8080, {} }}'
    database = ('services: {database: server.Container(image: front, user: "70:70", volumes: {data: "/var/lib/postgresql/data"}, '
                'variables: {POSTGRES_DB: "shop", GREETING: "a $HOME b"}, secretFiles: {POSTGRES_PASSWORD_FILE: "DATABASE_PASSWORD"}, '
                'command: ["postgres", "-c", "x=$1"], ready: ["pg_isready", "-U", "$POSTGRES_USER"], temp: ["/tmp", "/run/postgresql"])}, '
                'secretFiles: ["DATABASE_PASSWORD"]')
    printed = run(f"""
let shop = {beside.format(database)}
echo server.deploy("shop", shop)->toJson()
echo server.policy(shop)
""")
    # The same lines from the program that a build makes.
    program = root / ("probe.exe" if os.name == "nt" else "probe")
    built = subprocess.run([cli, "build", entry.name, "--out", program, "--env", "ci", "--locked"], cwd=root, env=env, capture_output=True, timeout=120)
    assert built.returncode == 0, built
    alone = subprocess.run([program], cwd=root, env=env, capture_output=True, timeout=60)
    assert alone.returncode == 0 and alone.stdout.decode().splitlines() == printed.splitlines(), alone
    companions = [json.loads(line) for line in printed.splitlines()]
    companions[0] = json.loads(companions[0]["steps"][-1]["input"])
    assert companions[0]["secretFiles"] == companions[1]["secretFiles"] == ["DATABASE_PASSWORD"], companions
    assert companions[0]["containers"]["worker"]["secretFiles"] == {"DATABASE_PASSWORD_FILE": "DATABASE_PASSWORD"}
    # Without the new settings an older receiver still takes the deployment.
    assert "secretFiles" not in request and not {"variables", "secretFiles", "command", "ready", "temp"} & set(request["containers"]["front"])
    bad += ['server.policy(' + beside.format('services: {x: server.Container(image: front, ' + setting + ')}') + ')' for setting in [
        'variables: {DB_PASSWORD: "x"}', 'variables: {APP_KEY: "x"}', 'variables: {API_TOKEN: "x"}', 'variables: {A_SECRET: "x"}',
        'variables: {PATH: "/x"}', 'variables: {lower: "x"}', 'variables: {A: ""}', 'variables: {A: 1}', 'variables: {A: null}',
        'variables: {A: "x\\ny"}', 'variables: {A: "x"}, secretFiles: {A: "B"}', 'secretFiles: {A: "../B"}', 'secretFiles: {A: "b"}',
        'secretFiles: {A: ""}', 'secretFiles: {A: null}', 'secretFiles: {HOME: "B"}', 'command: [""]', 'command: ["a\\nb"]',
        "command: ['${env:GHCR_TOKEN}']", 'command: ["a"->repeat(1025)]', 'ready: ["a"], port: 80, health: "/"', 'temp: ["run"]',
        'temp: ["/run/../etc"]', 'temp: ["/"]']]
    bad += ['server.policy(' + beside.format(setting) + ')' for setting in [
        'secretFiles: ["A", "A"]', 'secretFiles: ["PATH"]', 'secretFiles: ["A"], secrets: ["A"]', 'secretFiles: ["A"], variables: ["A"]',
        'secretFiles: ["A"], secrets: ["A_FILE"]', 'secretFiles: ["A/B"]']]
    # A compiler release is X.Y.Z or a test release X.Y.Z-rc.N, and nothing more.
    pinned = ('server.recipe(server.Build(repository: "ghcr.io/acme/shop", base: base, entry: "web.kscript", '
              'compiler: {{version: "{}", sha256: "c"->repeat(64)}}))')
    for version in ("0.18.0-rc.1", "0.18.0-rc.12", "0.18.0", "0.14.0"):
        printed = run("echo " + pinned.format(version))
        assert f"https://github.com/orimovo/kscript-lang/releases/download/v{version}/kscript-linux-x64-dev.zip" in printed, printed
    bad += [pinned.format(version) for version in (
        "0.18", "0.18.0.1", "v0.18.0", "0.18.0-rc", "0.18.0-rc.", "0.18.0-rc.x", "0.18.0-rc.1.2", "0.18.0-rc.1-rc.2",
        "0.18.0-rc.123456", "0.18.0-beta.1", "0.18-rc.1", "0.18.0-rc.1 ", "0.18.0-rc.1\\n", "0.18.0-rc.1/../x")]
    for call in bad:
        run("echo " + call, error="KS_THROW")
    print(f"A container deployment planned {len(steps)} steps on the locked VM and refused {len(bad) + len(wrong) + 1} invalid settings.")
    return request, policy, companions


class Docker:
    """Containers by name, and which images start. Nothing real is touched."""

    def __init__(self, receiver, containers):
        self.receiver, self.containers = receiver, containers
        self.calls, self.documents, self.bad, self.logins, self.stray = [], [], set(), [], []
        # A call that starts with one of these fails, or takes effect and then runs out of time.
        self.broken, self.late, self.pulled = [], [], []

    def __call__(self, argv, **options):
        assert argv[0] == "/usr/bin/docker" and options["env"]["PATH"] == "/usr/bin:/bin"
        args, output, code = argv[1:], b"", 0
        self.calls.append(args)
        if any(args[:len(start)] == start for start in self.broken):
            raise subprocess.CalledProcessError(1, argv)
        if args[0] == "pull":
            self.pulled.append(args[2])
        if args[0] == "login":
            assert "credsStore" not in (Path(options["env"]["DOCKER_CONFIG"]) / "config.json").read_text()
            self.logins.append((args, options["input"], options["env"]["DOCKER_CONFIG"]))
            assert options["input"].decode() not in " ".join(args)
        elif args[:2] == ["container", "ls"]:
            output = "\n".join(self.stray).encode()
        elif args[:2] == ["container", "inspect"]:
            found = self.containers.get(args[2])
            code, output = (0, json.dumps([found]).encode()) if found else (1, b"[]")
        elif args[0] == "rename":
            assert args[2] not in self.containers
            self.containers[args[2]] = self.containers.pop(args[1])
        elif args[0] == "update":
            self.containers[args[3]]["HostConfig"]["RestartPolicy"]["Name"] = args[2]
        elif args[0] in ("stop", "start"):
            self.containers[args[1]]["State"]["Running"] = args[0] == "start"
        elif args[0] == "compose":
            document = json.loads(options["input"])
            self.documents.append((args[args.index("-") + 1], document))
            images = {s["image"] for s in document["services"].values()}
            code = int("up" in args and bool(images & self.bad))
        elif args[0] == "pull":
            code = int(args[2] in self.bad and "missing" in self.bad)
        elif args[:2] == ["rm", "--force"]:
            self.containers.pop(args[2], None)
        if any(args[:len(start)] == start for start in self.late):
            raise subprocess.TimeoutExpired(argv, 1)
        if code and options.get("check"):
            raise subprocess.CalledProcessError(code, argv)
        return subprocess.CompletedProcess(argv, code, output, b"")


def foreign(running=True, restart="always", remove=False):
    return {"Config": {"Labels": {"com.docker.compose.project": "older"}}, "State": {"Running": running},
            "HostConfig": {"AutoRemove": remove, "RestartPolicy": {"Name": restart, "MaximumRetryCount": 0}}}


def beside(root, request, policy):
    """A database with the application: its password is a file that the server makes once."""
    import receiver

    folder = root / "beside"
    folder.mkdir(mode=0o750)
    real = receiver.Path
    fake = Docker(receiver, {})
    private = folder / receiver.FILES
    password = private / "DATABASE_PASSWORD"

    def refused(changes=None, rules=None):
        try:
            receiver.receive_stack(dict(copy.deepcopy(policy), **(rules or {})), dict(copy.deepcopy(request), **(changes or {})))
        except (ValueError, OSError, KeyError, subprocess.SubprocessError):
            return
        raise AssertionError((changes, rules))

    def container(name, **changes):
        containers = copy.deepcopy(policy["containers"])
        containers[name].update(changes)
        return {"containers": containers}

    with patch.object(receiver, "Path", side_effect=lambda p: folder if p == "/opt/shop" else real(p)), \
            patch.object(receiver.subprocess, "run", side_effect=fake):
        # Neither a request nor a policy gets past the rules. Nothing starts and no secret is made.
        for both in [
            container("database", secretFiles={"POSTGRES_PASSWORD_FILE": "OTHER_KEY"}),
            container("database", secretFiles={"POSTGRES_PASSWORD_FILE": "../DATABASE_PASSWORD"}),
            container("database", secretFiles=["DATABASE_PASSWORD"]), container("database", variables={"POSTGRES_PASSWORD": "x"}),
            container("database", variables={"POSTGRES_PASSWORD_FILE": "x"}), container("database", variables={"PATH": "/x"}),
            container("database", variables={"A": "x\ny"}), container("database", variables={"A": None}),
            container("database", ready=["x"] * 65), container("database", command=["x" * 1025]), container("database", command="id"),
            container("database", temp=["/run/../etc"]), container("database", privileged=True),
            container("worker", secretFiles={"DATABASE_PASSWORD": "DATABASE_PASSWORD"}),
            {"secretFiles": ["../x"]}, {"secretFiles": ["DATABASE_PASSWORD"] * 2}, {"secretFiles": []}, {"secretFiles": ["PATH"]},
        ]:
            refused(both, both)
        refused(container("database", variables={"POSTGRES_DB": "other"}))
        refused({"secretFiles": ["DATABASE_PASSWORD", "MORE"]})
        assert not fake.calls and not private.exists()

        receiver.receive_stack(policy, request)
        made = password.read_text()
        assert len(made) == 64 and int(made, 16) and password.stat().st_mode & 0o777 == 0o444
        assert private.stat().st_mode & 0o777 == 0o700 and [path.name for path in private.iterdir()] == ["DATABASE_PASSWORD"]
        document = fake.documents[-1][1]
        database, worker = document["services"]["shop-database"], document["services"]["shop-worker"]
        mount = {"type": "bind", "source": str(password), "target": "/run/secrets/DATABASE_PASSWORD", "read_only": True,
                 "bind": {"create_host_path": False}}
        assert mount in database["volumes"] and mount in worker["volumes"]
        # Compose turns "$$" into the one dollar sign that the container gets.
        assert database["environment"] == {"POSTGRES_DB": "shop", "GREETING": "a $$HOME b",
                                           "POSTGRES_PASSWORD_FILE": "/run/secrets/DATABASE_PASSWORD"}
        assert database["command"] == ["postgres", "-c", "x=$$1"] and database["tmpfs"] == ["/run/postgresql", "/tmp"]
        assert database["healthcheck"]["test"] == ["CMD", "pg_isready", "-U", "$$POSTGRES_USER"] and "ports" not in database
        assert worker["environment"] == {"KSCRIPT_ENV": "prod", "DATABASE_PASSWORD_FILE": "/run/secrets/DATABASE_PASSWORD"}
        assert worker["depends_on"] == {"shop-database": {"condition": "service_healthy"}}
        # The password is in its own file and nowhere else.
        kept = [path for path in folder.rglob("*") if path.is_file() and path != password]
        assert kept and not any(made in path.read_text() for path in kept)
        assert made not in json.dumps([fake.calls, fake.documents])

        # The same password serves each release, a failed one and a rollback.
        newer = {"images": dict(request["images"], worker=request["images"]["worker"][:-64] + HEX["e"])}
        approved = {"approved": policy["approved"] + [newer["images"]["worker"]]}
        fake.bad = {newer["images"]["worker"]}
        refused(newer, approved)
        fake.bad = set()
        receiver.receive_stack(dict(policy, **approved), dict(request, **newer))
        receiver.receive_stack(dict(policy, **approved), {"version": 2, "name": "shop", "folder": "/opt/shop", "action": "rollback", "task": ""})
        assert password.read_text() == made
        # One that a person put there stays, whatever it holds.
        password.unlink()
        password.write_text("own\n")
        receiver.receive_stack(policy, request)
        assert password.read_text() == "own\n"

        fake.documents.clear()
        # The file, and then its folder, is something else than the server made.
        for mode in (0o600, 0o666):
            password.chmod(mode)
            refused()
        password.write_text("")
        password.chmod(0o444)
        refused()
        password.unlink()
        password.symlink_to(root / "main.test.kscript")
        refused()
        password.unlink()
        password.mkdir()
        refused()
        password.rmdir()
        private.chmod(0o755)
        refused()
        private.rmdir()
        private.symlink_to(root)
        refused()
        private.unlink()
        assert not fake.documents and not (root / "DATABASE_PASSWORD").exists()

        # An image beside the application comes from a registry without this login.
        login = {"registry": {"host": "docker.io", "user": "acme", "token": "token-value"}}
        other = dict(policy["containers"]["database"])
        elsewhere = "ghcr.io/acme/database@sha256:" + HEX["b"]
        rules = {"registryLogin": True, "approved": policy["approved"] + [elsewhere], "containers": dict(policy["containers"], database=other)}
        images = {"images": dict(request["images"], database=elsewhere)}
        receiver.receive_stack(dict(policy, **rules), dict(request, **login, **images))
        assert elsewhere in fake.pulled and len(fake.logins) == 1
        refused(dict(images, registry=dict(login["registry"], host="ghcr.io")), rules)
    print("The receiver made one password for a database and its application, and kept it to them.")


def recovery(root, request, policy):
    sys.path.insert(0, str(PACKAGE / "remote"))
    import receiver

    folder = root / "shop"
    folder.mkdir(mode=0o750)
    # The documented folder is /opt/shop. Only its place differs here.
    policy, real = dict(policy, keep=2), receiver.Path
    request = dict(request, keep=2, values={"DATABASE_URL": "postgres://u:p$w@db/x"},
                   registry={"host": "ghcr.io", "user": "acme-bot", "token": "token-value"})

    def images(letter):
        return {name: "ghcr.io/acme/shop@sha256:" + HEX[letter] for name in ("front", "worker")}

    def refused(changes=None, rules=None, base=request):
        before = sorted(path.name for path in folder.iterdir())
        try:
            receiver.receive_stack(dict(policy, **(rules or {})), dict(base, **(changes or {})))
        except (ValueError, OSError, KeyError, subprocess.SubprocessError):
            return before
        raise AssertionError((changes, rules))

    def releases():
        return [item["images"] for item in json.loads((folder / receiver.RELEASES).read_text())]

    fake = Docker(receiver, {"shop-old": foreign(), "unrelated": foreign()})
    with patch.object(receiver, "Path", side_effect=lambda p: folder if p == "/opt/shop" else real(p)), \
            patch.object(receiver.subprocess, "run", side_effect=fake):
        # The policy decides. A request that asks for anything else starts nothing.
        wider = copy.deepcopy(request["containers"])
        wider["worker"]["networks"].append("admin")
        mounted = copy.deepcopy(request["containers"])
        mounted["worker"]["mounts"]["/etc/host"] = "etc"
        for changes in [
            {"containers": wider}, {"containers": mounted}, {"folder": "/"}, {"version": 1}, {"action": "exec"},
            {"command": "id"}, {"images": images("d") | {"extra": "x"}}, {"images": {"worker": images("d")["worker"]}},
            {"images": images("d") | {"worker": "ghcr.io/acme/other@sha256:" + HEX["d"]}},
            {"images": images("d") | {"worker": "ghcr.io/acme/shop:latest"}},
            {"values": {}}, {"values": {"DATABASE_URL": "x", "LD_PRELOAD": "x"}}, {"values": {"DATABASE_URL": ""}},
            {"registry": {"host": "evil.example.org", "user": "u", "token": "t"}},
            {"registry": {"host": "ghcr.io", "user": "--help", "token": "t"}},
        ]:
            refused(dict({"images": images("d")}, **changes))
        refused({"images": images("d")}, {"registryLogin": False})
        for rules in [
            {"repositories": ["shop"]}, {"approved": ["ghcr.io/acme/shop:latest"]}, {"keep": True}, {"extra": 1},
            {"setAside": ["../x"]}, {"folder": "/opt/../etc"}, {"prune": 1}, {"secrets": ["PATH"]},
        ]:
            refused({"images": images("d")}, rules)
        short = {"version": 2, "name": "shop", "folder": "/opt/shop"}
        refused(base=dict(short, action="rollback", task=""))
        refused(base=dict(short, action="task", task="index"))
        assert not fake.calls or all(call[0] == "container" for call in fake.calls), fake.calls
        fake.calls.clear()

        # A link below the folder never leads out of it.
        (folder / "v").symlink_to(root)
        fake.bad = set()
        refused({"images": images("d")})
        assert not fake.documents and fake.containers["shop-old"]["State"]["Running"]
        (folder / "v").unlink()

        # Something else already uses the project name: Compose would remove it.
        fake.stray = ["unrelated"]
        refused({"images": images("d")})
        assert not fake.documents
        fake.stray = []

        # The first start fails. What ran before comes back as it was.
        fake.bad = {images("d")["worker"]}
        refused({"images": images("d")})
        assert [action for action, _ in fake.documents] == ["up", "down"]
        assert fake.containers == {"shop-old": foreign(), "unrelated": foreign()}
        assert not (folder / receiver.RELEASES).exists() and not (folder / receiver.VALUES).exists()

        # One that Docker removes when it stops cannot be kept, so it is left alone.
        fake.containers["shop-old"] = foreign(remove=True)
        fake.bad = set()
        refused({"images": images("d")})
        assert fake.containers["shop-old"] == foreign(remove=True)
        fake.containers["shop-old"] = foreign()

        # The rename takes effect and then runs out of time. It still comes back.
        fake.late = [["rename", "shop-old", "shop-old-before-kscript"]]
        refused({"images": images("d")})
        assert fake.containers == {"shop-old": foreign(), "unrelated": foreign()}
        fake.late = []

        # Killed right after the old containers moved: the next attempt still knows
        # how they ran, and brings back each one that it can.
        two = dict(policy, setAside=["shop-old", "shop-web"])
        fake.containers["shop-web"] = foreign(running=False, restart="no")
        with patch.object(receiver, "start", side_effect=KeyboardInterrupt):
            try:
                receiver.receive_stack(two, dict(request, images=images("d")))
                raise AssertionError
            except KeyboardInterrupt:
                pass
        assert "shop-old" not in fake.containers and "shop-web" not in fake.containers
        fake.bad = {images("d")["worker"]}
        fake.broken = [["rename", "shop-web-before-kscript"], ["compose", "--project-name", "shop", "--env-file", "/dev/null",
                                                               "--file", "-", "down"]]
        refused({"images": images("d")}, {"setAside": two["setAside"]})
        assert fake.containers["shop-old"] == foreign() and "shop-web" not in fake.containers
        # What did not come back stays on record for the attempt after that.
        fake.broken = []
        refused({"images": images("d")}, {"setAside": two["setAside"]})
        assert fake.containers == {"shop-old": foreign(), "shop-web": foreign(running=False, restart="no"),
                                   "unrelated": foreign()}
        del fake.containers["shop-web"]
        assert json.loads((folder / receiver.MOVED).read_text()) == []

        # It works. The old container is kept, stopped and out of the way.
        fake.documents.clear()
        fake.bad = set()
        receiver.receive_stack(policy, dict(request, images=images("d")))
        assert set(fake.containers) == {"shop-old-before-kscript", "unrelated"}
        old = fake.containers["shop-old-before-kscript"]
        assert not old["State"]["Running"] and old["HostConfig"]["RestartPolicy"]["Name"] == "no"
        document = fake.documents[-1][1]
        worker, front = document["services"]["shop-worker"], document["services"]["shop-front"]
        assert document["networks"] == {"default": {}, "edge": {"name": "edge", "external": True},
                                        "db_net": {"name": "db_net", "external": True}}
        assert worker["container_name"] == "shop-web" and worker["networks"] == ["default", "edge", "db_net"]
        assert worker["mem_limit"] == "1g" and "ports" not in worker and document["volumes"] == {"data": {}}
        assert {"type": "volume", "source": "data", "target": "/data"} in worker["volumes"]
        assert {"type": "bind", "source": str(folder / "v"), "target": "/app/releases", "read_only": True,
                "bind": {"create_host_path": False}} in worker["volumes"]
        assert worker["environment"] == {"KSCRIPT_ENV": "prod", "DATABASE_URL": "postgres://u:p$$w@db/x"}
        # Only the application has the values.
        assert "environment" not in front and "env_file" not in front
        for service in (worker, front):
            assert service["read_only"] and service["cap_drop"] == ["ALL"] and service["user"] == "65532:65532"
        for name in (receiver.RELEASES, receiver.VALUES, ".secret"):
            assert (folder / name).stat().st_mode & 0o777 == 0o600
        # The login was in a folder of its own, which is gone.
        args, token, private = fake.logins[-1]
        assert token == b"token-value" and private != "/etc/kscript/docker" and not Path(private).exists()

        # A later release fails: the one before starts again, with its own values.
        fake.documents.clear()
        fake.bad = {images("e")["worker"]}
        refused({"images": images("e"), "values": {"DATABASE_URL": "new"}})
        assert [doc["services"]["shop-worker"]["image"] for _, doc in fake.documents] == [
            images("e")["worker"], images("d")["worker"]]
        assert fake.documents[-1][1]["services"]["shop-worker"]["environment"]["DATABASE_URL"].startswith("postgres")
        assert releases() == [images("d")]

        # New settings fail with the new release: the old one returns with its own
        # settings, its other containers and the container that just made way.
        changed = copy.deepcopy(policy["containers"])
        changed["worker"]["networks"] = ["missing"]
        del changed["front"]
        fake.documents.clear()
        fake.containers["shop-late"] = foreign()
        refused({"images": {"worker": images("e")["worker"]}, "containers": changed},
                {"containers": changed, "setAside": ["shop-late"]})
        failed, recovered = (document for _, document in fake.documents)
        assert set(failed["services"]) == {"shop-worker"} and "missing" in failed["networks"]
        assert set(recovered["services"]) == {"shop-worker", "shop-front"} and "missing" not in recovered["networks"]
        assert fake.containers.pop("shop-late") == foreign()
        assert releases() == [images("d")]

        # An image that cannot be fetched changes nothing.
        fake.documents.clear()
        fake.bad.add("missing")
        refused({"images": images("e")})
        assert not fake.documents

        fake.bad = set()
        receiver.receive_stack(policy, dict(request, images=images("e")))
        receiver.receive_stack(policy, dict(short, action="rollback", task=""))
        assert releases() == [images("d"), images("e")]
        # An image that left the policy does not block the next one, and cannot be asked for.
        narrow = {"repositories": [], "approved": sorted(images("c").values())[:1]}
        for action in ("rollback", "task"):
            refused(rules=narrow, base=dict(short, action=action, task="index" if action == "task" else ""))
        receiver.receive_stack(dict(policy, **narrow), dict(request, images=images("c")))
        receiver.receive_stack(policy, dict(request, images=images("d")))

        # A task: no network, only the folder it names, and as this account.
        fake.calls.clear()
        refused(base=dict(short, action="task", task="other"))
        if os.getuid():
            receiver.receive_stack(policy, dict(short, action="task", task="index"))
            call = fake.calls[-1]
            assert call[call.index("--network") + 1] == "none" and "--read-only" in call
            assert call[call.index("--mount") + 1] == f"type=bind,source={folder}/v,target=/data/v"
            assert call[-4:] == [images("d")["worker"], "/app/bin/index", "--write", "/data"]
            fake.late = [["run"]]
            refused(base=dict(short, action="task", task="index"))
            assert fake.calls[-1] == ["rm", "--force", "shop-task-index"]
            fake.late = []
        (folder / receiver.RELEASES).chmod(0o644)
        refused({"images": images("e")})

    # A key that is tied to one application cannot reach another one.
    policies = root / "policies"
    policies.mkdir()
    with patch.object(receiver, "POLICIES", policies), patch.object(receiver, "receive_stack") as receive, \
            patch.object(receiver, "read_policy", return_value={"name": "shop"}) as read:
        for arguments, name, ok in [([], "shop", False), (["--name", "shop"], "shop", True), (["--name", "blog"], "shop", False),
                                    (["--other"], "shop", False), (["--name", "../shop"], "../shop", False), (["--name", "blog"], "blog", False)]:
            receive.reset_mock()
            with open(root / "request", "wb") as out:
                out.write(json.dumps({"version": 2, "name": name}).encode())
            try:
                with open(root / "request", "rb") as stream, \
                        patch.object(receiver, "read_request", side_effect=lambda s: receiver.parse(s.read())):
                    receiver.main(arguments, stream)
                assert ok and receive.called and read.call_args.args == (policies / "shop.json",)
            except ValueError:
                assert not ok and not receive.called, (arguments, name)
    print("The receiver passed policy, recovery, set-aside, rollback and task checks with a fake Docker.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        request, policy, companions = planner(Path(sys.argv[1]).resolve(strict=True), root)
        if os.name == "posix":
            recovery(root, request, policy)
            beside(root, *companions)
