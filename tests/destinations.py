"""Compare `deploy(to: provider(...))` in a run environment with the provider's own registration."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib


# Provider settings shared by both spellings. The run block supplies the name and site port.
SETTINGS = {
    "docker": 'image: "registry.example.org/acme/shop@sha256:" + "a"->repeat(64)',
    "fly": 'app: "acme-shop-stage", region: "lhr", image: "registry.fly.io/acme-shop-stage@sha256:" + "a"->repeat(64), health: "/up", volume: "shop_data", secrets: ["APP_KEY"]',
    "kubernetes": 'context: "test-cluster", namespace: "acme-stage", app: "shop", image: "ghcr.io/acme/shop@sha256:" + "b"->repeat(64), host: "shop.example.org", tlsSecret: "shop-tls", health: "/up", secrets: ["APP_KEY"]',
    "server": 'host: "stage.example.org", folder: "/srv/shop", image: "registry.example.org/acme/shop@sha256:" + "a"->repeat(64), health: "/health", secrets: ["APP_KEY"]',
    "systemd": 'host: "stage.example.org", folder: "/srv/shop", release: "0123456789ab", unit: "shop", health: "/health", secrets: ["APP_KEY"]',
}
# Values of the run block that a registration spells itself. Every character reaches the app as written.
VALUE = "tea \"cup\" \\ $HOME ${HOME} $(HOME)\n\té"
VARIABLES = {"GREETING": VALUE}
CARRIES = {"docker", "fly", "kubernetes"}
# Docker reads the restart policy and the required names from the run setup.
EXTRA = {"docker": ', restart: "unless-stopped", require: ["APP_KEY"]'}
PORT = {"docker": "port", "fly": "port", "kubernetes": "port", "server": "sitePort", "systemd": "sitePort"}
# Neither starts a service beside a program that runs on the host, and neither leaves one out without a word.
BESIDE = "provide(mailpit)"
PROGRAMS = {"server": "ssh", "systemd": "ssh", "fly": "flyctl", "kubernetes": "kubectl", "docker": "docker"}


def text(value):
    """A KScript string without interpolation."""
    return json.dumps(value, ensure_ascii=False).replace("{", "\\{")


def carried(slug, document):
    """What the app would find in its environment, read the way the provider's tool reads it."""
    if slug == "docker":
        env = json.loads(document)["services"]["worker"]["environment"]
        assert env["APP_KEY"] == "${APP_KEY:?required}", env
        return {key: value.replace("$$", "$") for key, value in env.items() if key != "APP_KEY"}
    if slug == "fly":
        return tomllib.loads(document)["env"]
    [app] = [item for item in json.loads(document)["items"] if item["kind"] == "Deployment"]
    env = app["spec"]["template"]["spec"]["containers"][0]["env"]
    assert [item["name"] for item in env if "valueFrom" in item] == ["APP_KEY"], env
    return {item["name"]: item["value"].replace("$$", "$") for item in env if "value" in item}


def flags(command):
    """The variables that a command lets its program read."""
    return [name for flag, name in zip(command, command[1:]) if flag == "--read-env"]


def allowed(run, project):
    """A value in the environment is no use to a program that may not read it."""
    start = '["/app/shop", "--serve", "--listen-public", "0.0.0.0:8080"]'
    env = f'env(set: {{GREETING: {text(VALUE)}}}, require: ["DATABASE_URL"])'

    def plan(name, slug, to, env=env, **expect):
        folder = project(name, ["kscript/run", "kscript/" + slug], (
            f'import "kscript/run" as environment\nimport "kscript/{slug}" as target\n'
            f'environment staging {{\n    run(as: site, entry: "web.kscript", port: 8080)\n    {env}\n    deploy(to: target({to}))\n}}\n'))
        return run(folder, "deploy", "--env", "staging", "--plan", **expect)

    for slug in ("fly", "kubernetes"):
        settings = SETTINGS[slug].replace('["APP_KEY"]', '["DATABASE_URL"]') + ", command: " + start
        document = plan(f"{slug}-command", slug, settings)["input"]
        if slug == "fly":
            command = tomllib.loads(document)["experimental"]["exec"]
        else:
            [app] = [item for item in json.loads(document)["items"] if item["kind"] == "Deployment"]
            command = app["spec"]["template"]["spec"]["containers"][0]["command"]
        assert command[:4] == json.loads(start) and flags(command) == ["GREETING", "DATABASE_URL"], command

    systemd = SETTINGS["systemd"] + ', variables: ["DATABASE_URL"]'
    request = json.loads(plan("systemd-variables", "systemd", systemd, env='env(require: ["DATABASE_URL"])')["input"])
    assert request["variables"] == ["DATABASE_URL"], request

    # A rollback starts what ran before. It has no place for a value and loses none.
    for slug, settings in (("kubernetes", SETTINGS["kubernetes"] + ', action: "rollback"'), ("fly", SETTINGS["fly"] + ', action: "rollback"'), (
            "server", 'folder: "/srv/shop", access: target.Access(), action: "rollback"')):
        assert plan(f"{slug}-rollback", slug, settings, env=f'env(set: {{GREETING: {text(VALUE)}}}, require: ["OTHER_KEY"])')

    def site(version="0.17.0", entry="web.kscript", more="", secrets='["APP_KEY"]'):
        return (f'folder: "/srv/shop", access: target.Access(), health: "/health", secrets: {secrets}, variables: ["DATABASE_URL"], '
                f'build: target.Build(repository: "ghcr.io/acme/shop", base: "docker.io/library/debian@sha256:" + "a"->repeat(64), '
                f'entry: "{entry}", compiler: {{version: "{version}", sha256: "c"->repeat(64)}}{more})')

    def image(found):
        """The last command of an image, and the environments its programs are built for."""
        lines = found["steps"][0]["input"].splitlines()
        [command] = [json.loads(line[4:]) for line in lines if line.startswith("CMD ")]
        builds = [json.loads(line[4:]) for line in lines if line.startswith('RUN ["/opt/kscript/kscript"')]
        return command, {build[build.index("--env") + 1] for build in builds}

    found = plan("server-values", "server", site())
    request = json.loads(found["steps"][-1]["input"])
    assert request["values"] == {"DATABASE_URL": "${env:DATABASE_URL}", "GREETING": VALUE}, request
    assert sorted(request["variables"]) == ["DATABASE_URL", "GREETING"], request
    assert "GREETING" not in found.get("passEnv", []), found
    command, built = image(found)
    assert flags(command) == ["APP_KEY", "DATABASE_URL", "GREETING"] and built == {"staging"}, (command, built)
    # A compiler before 0.17.0 knows the names of a project only for a script next to its kscript.json.
    assert image(plan("server-old", "server", site("0.16.0")))[1] == {"staging"}
    assert image(plan("server-old-folder", "server", site("0.16.0", "app/web.kscript")))[1] == {"prod"}
    assert image(plan("server-folder", "server", site(entry="app/web.kscript")))[1] == {"staging"}
    assert image(plan("server-named", "server", site(more=', environment: "live"')))[1] == {"live"}
    # The host fills in its own marks. A value that holds one would arrive as another value.
    for name, wrong, key in (("marker", 'env(set: {GREETING: "$\\{env:HOME}"})', "GREETING"), ("empty", 'env(set: {GREETING: ""})', "GREETING"),
                             ("both", 'env(set: {DATABASE_URL: "one"})', "DATABASE_URL")):
        plan(f"server-{name}", "server", site(), env=wrong, error="KS_THROW", names=key)
    # A program reads at most 16 variables, and refuses to start with more.
    many = json.dumps([f"KEY_{number}" for number in range(16)])
    plan("server-many", "server", site(secrets=many), error="KS_THROW")


def systemd_beside(run, project):
    """Every service that `provide(..)` knows goes to a systemd server, and the receiver takes each one."""
    path = Path(__file__).resolve().parents[1] / "providers/kscript-systemd/remote/receiver.py"
    spec = importlib.util.spec_from_file_location("systemd_receiver", path)
    receiver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(receiver)
    secrets = ["DATABASE_PASSWORD", "DATABASE_ROOT_PASSWORD", "REDIS_PASSWORD", "VALKEY_PASSWORD",
               "MEILI_MASTER_KEY", "RUSTFS_ACCESS_KEY", "RUSTFS_SECRET_KEY"]
    for number, names in enumerate((["postgres", "redis", "mailpit", "rustFs", "meilisearch"], ["mySql"], ["mariaDb", "valkey"])):
        folder = project(f"systemd-beside-{number}", ["kscript/run", "kscript/systemd"], (
            'import "kscript/run" as environment\nimport "kscript/systemd" as target\n'
            'environment staging {\n    run(as: site, entry: "web.kscript", port: 8080)\n'
            f'    provide([{", ".join("environment." + name for name in names)}])\n'
            f'    deploy(to: target({SETTINGS["systemd"].replace(json.dumps(["APP_KEY"]), json.dumps(secrets))}))\n}}\n'))
        request = json.loads(run(folder, "deploy", "--env", "staging", "--plan")["input"])
        assert set(request["services"]) == {name.lower() for name in names}, request
        receiver.validate_services(request)
        policy = {key: value for key, value in request.items() if key not in ("action", "release")}
        unit = receiver.unit_file(dict(policy, approved={"0123456789ab": "a" * 64}))
        root = names[0] in ("mySql", "mariaDb")
        assert ("--read-env DATABASE_ROOT_PASSWORD" in unit) is not root, unit
        assert ("UnsetEnvironment=DATABASE_ROOT_PASSWORD" in unit) is root, unit


def fly_beside(run, project):
    """Each service that `provide(..)` knows gets a private Fly app with a volume, and no public address."""
    pin = SETTINGS["fly"].replace(json.dumps(["APP_KEY"]), json.dumps(
        ["DATABASE_PASSWORD", "REDIS_PASSWORD", "MEILI_MASTER_KEY"]))

    def plan(name, providers, settings="", runtime=", in: environment.docker", pinned=pin, more="", **expect):
        folder = project(name, ["kscript/run", "kscript/fly"], (
            'import "kscript/run" as environment\nimport "kscript/fly" as target\nenvironment staging {\n'
            f'    run(as: site, entry: "web.kscript", port: 8080{runtime})\n'
            f'    provide([{", ".join("environment." + item for item in providers)}])\n'
            f'    {settings}\n    deploy(to: target({pinned}{more}))\n}}\n'))
        return run(folder, "deploy", "--env", "staging", "--plan", **expect)

    at = lambda name: f"acme-shop-stage-{name}.internal"
    every = ["postgres", "redis", "mailpit", "meilisearch"]
    found_at = (f'config({{database: "postgres://app@{at("postgres")}:5432/shop", redis: "redis://{at("redis")}:6379", '
                f'mail: {{mailers: {{mailpit: {{host: "{at("mailpit")}"}}}}}}, origins: ["http://{at("meilisearch")}:7700"]}})')
    *steps, last = plan("fly-beside", every, found_at, more=', services: {postgres: {memory: "1gb", volumeSize: 5}}')["steps"]
    configs = {config["app"].removeprefix("acme-shop-stage-"): config for config in (tomllib.loads(step["input"]) for step in steps)}
    assert set(configs) == set(every), configs
    for step in steps:
        assert "--no-public-ips" in step["args"] and "--ha=false" in step["args"], step
    for config in configs.values():
        assert "http_service" not in config and "services" not in config, config
    database = configs["postgres"]
    assert database["env"]["PGDATA"] == "/var/lib/postgresql/data/db" and database["vm"][0]["memory"] == "1gb", database
    assert database["mounts"] == [{"source": "postgres_data", "destination": "/var/lib/postgresql/data", "initial_size": 5}], database
    assert database["files"] == [{"guest_path": "/run/secrets/DATABASE_PASSWORD", "secret_name": "DATABASE_PASSWORD"}], database
    assert configs["redis"]["experimental"]["cmd"][0] == "sh" and "mounts" not in configs["mailpit"], configs
    assert configs["mailpit"]["env"]["MP_SMTP_BIND_ADDR"] == "[::]:1025", configs
    assert configs["meilisearch"]["env"]["MEILI_HTTP_ADDR"] == "[::]:7700", configs
    application = tomllib.loads(last["input"])
    assert {item["secret_name"] for item in application["files"]} == {"DATABASE_PASSWORD", "REDIS_PASSWORD"}, application

    own = f'config({{database: "postgres://app@{at("postgres")}:5432/shop"}})'
    mysql = plan("fly-mysql", ["mySql"], f'config({{database: "mysql://app@{at("mysql")}:3306/shop"}})')["steps"][0]
    assert tomllib.loads(mysql["input"])["experimental"]["cmd"] == ["--datadir=/var/lib/mysql/db"], mysql
    # A rollback starts the application alone, which still reads its passwords from files.
    undone = plan("fly-undo", ["postgres"], own, more=', action: "rollback"')
    assert "--rollback" in undone["args"] and tomllib.loads(undone["input"])["files"], undone
    plan("fly-lost", ["postgres"], error="KS_THROW", names=at("postgres"))
    plan("fly-host", ["postgres"], runtime="", error="KS_THROW", names="environment.docker")
    search = 'service("search", image: "docker.io/acme/search@sha256:" + "e"->repeat(64)USER)'
    assert len(plan("fly-own", ["postgres"], f'{own}\n    {search.replace("USER", "")}')["steps"]) == 3
    plan("fly-user", ["postgres"], f'{own}\n    {search.replace("USER", ", user: " + json.dumps("1000:1000"))}',
         error="KS_THROW", names="search")
    # Files of the project stay on this machine, and no destination leaves them out without a word.
    filed = ', files: {"/etc/search.conf": "search.conf"}'
    plan("fly-files", ["postgres"], f'{own}\n    {search.replace("USER", filed)}', error="KS_THROW", names="files")
    # A password in an address is found also behind a user name that has an `@` of its own.
    address = 'variables: {SEARCH_URL: "http://app@corp:open@search/"}'
    plan("fly-address", ["postgres"], f'{own}\n    {search.replace("USER", ", " + address)}', error="KS_THROW", names="SEARCH_URL")
    rust = pin.replace('secrets: [', 'secrets: ["RUSTFS_ACCESS_KEY", "RUSTFS_SECRET_KEY", ')
    plan("fly-rustfs", ["rustFs"], pinned=rust, error="KS_THROW", names="rustfs")
    plan("fly-size", ["postgres"], own, more=', services: {redis: {memory: "1gb"}}', error="KS_THROW", names="redis")


def built(env, run, project):
    """With `build:`, Fly and Kubernetes start the image that the same plan builds and pushes."""
    build = ('build: images.Build(repository: "{repository}", base: "docker.io/library/debian@sha256:" + "a"->repeat(64), '
             'entry: "web.kscript", compiler: {{version: "0.17.0", sha256: "c"->repeat(64)}}), registry: images.Registry()')
    cases = {
        "fly": ('app: "acme-shop", region: "lhr", health: "/up"', "registry.fly.io/acme-shop"),
        "kubernetes": ('context: "test-cluster", namespace: "shop"', "ghcr.io/acme/shop"),
    }
    for slug, (settings, repository) in cases.items():
        def plan(name, more, **expect):
            folder = project(name, ["kscript/run", "kscript/" + slug, "kscript/server"], (
                f'import "kscript/run" as environment\nimport "kscript/{slug}" as target\nimport "kscript/server" as images\n'
                'environment staging {\n    run(as: site, entry: "web.kscript", port: 8080)\n'
                f'    deploy(to: target({settings}, {more}))\n}}\n'))
            return folder, run(folder, "deploy", "--env", "staging", "--plan", **expect)

        folder, found = plan(f"{slug}-built", build.format(repository=repository))
        *steps, last = found["steps"]
        verbs = [step["args"][2] for step in steps]
        assert verbs == ["login", "build", "push", "image"] and steps[3]["digest"] == "IMAGE_WORKER", found
        assert repository + "@${digest:IMAGE_WORKER}" in json.dumps(last) and "0" * 64 not in json.dumps(found), last
        assert "COPY" in steps[1]["input"] and "web.kscript" in steps[1]["input"], steps[1]
        # The plan runs: what comes after the push names the digest that the registry gave.
        digest = "sha256:" + "d" * 64
        programs = []
        for program in found["exec"]:
            mock = folder / "mocks" / program
            mock.parent.mkdir(exist_ok=True)
            mock.write_text("#!/usr/bin/python3 -I\nimport sys\n"
                            f"open({str(folder / 'ran')!r}, 'a').write(' '.join(sys.argv[1:]) + ' ' + sys.stdin.read() + '\\n')\n"
                            f"if 'inspect' in sys.argv: print({digest!r})\n", encoding="utf-8")
            mock.chmod(0o700)
            programs += ["--exec", str(mock)]
        given = dict.fromkeys(found["passEnv"], "fixture")
        given.update({key: str(folder) for key in ("DEPLOY_ROOT", "FLY_CONFIG_DIR") if key in given})
        before = dict(env)
        env.update(given)
        run(folder, "deploy", "--lock")
        run(folder, "deploy", "--env", "staging", *programs, *[word for key in given for word in ("--pass-env", key)])
        env.clear()
        env.update(before)
        ran = (folder / "ran").read_text(encoding="utf-8")
        assert repository + "@" + digest in ran and "${digest" not in ran, ran
        plan(f"{slug}-both", 'image: "' + repository + '@sha256:" + "b"->repeat(64), ' + build.format(repository=repository), error="KS_THROW")
        plan(f"{slug}-neither", "action: target.Action.deploy", error="KS_THROW", names="build:")
        # A registry name that cannot work is refused by the plan, not by the run.
        forwarded = {"fly": "FLY_API_TOKEN", "kubernetes": "KUBECONFIG"}[slug]
        for number, login in enumerate((f'tokenVar: "{forwarded}"', 'tokenVar: "lower"', 'tokenVar: "GHCR_USER"')):
            wrong = build.format(repository=repository).replace("images.Registry()", f"images.Registry({login})")
            plan(f"{slug}-login-{number}", wrong, error="KS_THROW")
        for number, login in enumerate(('userVar: "DEPLOY_ROOT"', 'tokenVar: "DEPLOY_RELEASE"')):
            wrong = build.format(repository=repository).replace("images.Registry()", f"images.Registry({login})")
            plan(f"{slug}-folder-{number}", wrong, error="KS_THROW", names="build")
        plan(f"{slug}-back", 'action: "rollback", ' + build.format(repository=repository), error="KS_THROW", names="image:")


def beside(run, project):
    """What `provide(..)` starts goes to the server with the application, and its password as a file."""
    build = ('build: target.Build(repository: "ghcr.io/acme/shop", base: "docker.io/library/debian@sha256:" + "a"->repeat(64), '
             'entry: "web.kscript", compiler: {version: "0.17.0", sha256: "c"->repeat(64)}, '
             'services: target.Services(release: "catalog/9.1", sha256: "d"->repeat(64)SERVICES))')

    def deployed(name, declared, services="", more="", **expect):
        folder = project(name, ["kscript/run", "kscript/server"], (
            'import "kscript/run" as environment\nimport "kscript/server" as target\nenvironment prod {\n'
            f'    run(as: site, entry: "web.kscript", port: 8080)\n    {declared}\n'
            f'    deploy(to: target(folder: "/srv/shop", access: target.Access(), project: "shop", {build.replace("SERVICES", services)}{more}))\n}}\n'))
        return run(folder, "deploy", "--env", "prod", "--plan", **expect)

    found = deployed("server-beside", 'provide([postgres, redis], database: "shop")')
    text = json.dumps(found)
    request = json.loads(found["steps"][-1]["input"])
    assert request["secretFiles"] == ["DATABASE_PASSWORD", "REDIS_PASSWORD"], request
    assert request["values"] == {} and request["secrets"] == [] and "PASSWORD" not in " ".join(found.get("passEnv", [])), found
    database, cache, worker = (request["containers"][name] for name in ("postgres", "redis", "worker"))
    assert database["variables"]["POSTGRES_USER"] == "app" and database["variables"]["POSTGRES_DB"] == "shop", database
    assert database["secretFiles"] == {"POSTGRES_PASSWORD_FILE": "DATABASE_PASSWORD"} and database["ready"], database
    assert database["volumes"] == {"postgres-data": "/var/lib/postgresql/data"} and not database["publish"], database
    assert cache["command"] and cache["ready"] and not cache["publish"], cache
    # An empty password file would leave the cache open, so it does not start.
    assert cache["command"][2].startswith("head -n 1 /run/secrets/REDIS_PASSWORD | grep -q . && "), cache
    # The application asked for neither, but its kscript-services needs both.
    assert worker["secretFiles"] == {"DATABASE_PASSWORD_FILE": "DATABASE_PASSWORD", "REDIS_PASSWORD_FILE": "REDIS_PASSWORD"}, worker
    [config] = [line.split("'")[1] for line in found["steps"][0]["input"].splitlines() if line.startswith("RUN echo ")]
    assert json.loads(config) == {
        "database": "postgresql://app@shop-postgres:5432/shop", "databasePasswordFile": "/run/secrets/DATABASE_PASSWORD",
        "redis": "redis://shop-redis:6379", "redisPasswordFile": "/run/secrets/REDIS_PASSWORD", "privateNetwork": True}, config
    assert "postgresql://app:" not in text
    # Nothing is started for one that runs elsewhere, and an own address stays.
    apart = deployed("server-external", "provide(postgres, external: true)", ', database: "postgresql://app@db.example.org/shop?sslmode=require"')
    apart = json.loads(apart["steps"][-1]["input"])
    assert set(apart["containers"]) == {"worker"} and apart["secretFiles"] == ["DATABASE_PASSWORD"], apart
    # A service of your own needs a user, because no container on a server runs as root.
    own = 'service("search", image: "docker.io/acme/search@sha256:" + "e"->repeat(64)USER, secretFiles: {SEARCH_KEY_FILE: "SEARCH_KEY"})'
    deployed("server-root", own.replace("USER", ""), ', stores: ["shared"]', ', volumes: {data: "/data"}', error="KS_THROW", names="search")
    listed = deployed("server-own", own.replace("USER", ', user: "1000:1000"'), ', stores: ["shared"]', ', volumes: {data: "/data"}')
    listed = json.loads(listed["steps"][-1]["input"])
    assert "secretFiles" not in listed["containers"]["worker"] and listed["secretFiles"] == ["SEARCH_KEY"], listed
    deployed("server-entry", own.replace("USER", ', user: "1000:1000", entrypoint: ["search"]'), ', stores: ["shared"]',
             ', volumes: {data: "/data"}', error="KS_THROW", names="entrypoint")
    for number, (services, more) in enumerate((
            (', database: "postgresql://app:open@shop-postgres/shop"', ""), (', database: "/data/shop.sqlite"', ""),
            (', database: "postgresql://app@db/shop", stores: ["database"]', ', volumes: {data: "/data"}'),
            (", redis: \"redis://cache/'; id\"", ""),
            ("", ', services: {postgres: target.Container(image: "docker.io/acme/db@sha256:" + "a"->repeat(64))}'))):
        deployed(f"server-wrong-{number}", "provide(postgres)", services, more, error="KS_THROW")


def deploying(run, project):
    """`steps(deploy:)` stands around the plan, wherever it is written in the block."""
    to = 'context: "test-cluster", namespace: "shop", image: "ghcr.io/acme/shop@sha256:" + "a"->repeat(64), health: "/up"'
    for number, lines in enumerate((('steps(deploy: [["check", "live"]])', "deploy(to: target(TO))"),
                                    ("deploy(to: target(TO))", 'steps(deploy: ["check live"])'))):
        folder = project(f"deploying-{number}", ["kscript/run", "kscript/kubernetes"], (
            'import "kscript/run" as environment\nimport "kscript/kubernetes" as target\nenvironment staging {\n'
            '    run(as: site, entry: "web.kscript", port: 8080)\n    '
            + "\n    ".join(line.replace("TO", to) for line in lines) + "\n}\n"))
        found = run(folder, "deploy", "--env", "staging", "--plan")
        # A CLI that runs the programs shows them beside the plan. An older one shows the plan under `then`.
        planned = found.get("then", found)
        assert planned["program"] == "kubectl" and set(found) - {"then"} >= {"deploying"}, found
        assert found["deploying"] == ([["check", "live"]] if number == 0 else ["check live"]), found


def beside_kubernetes(root, env, run, project):
    """What `provide(..)` starts runs in the cluster too, closed to everything but the application."""
    pin = '"ghcr.io/acme/shop@sha256:" + "b"->repeat(64)'
    target = f'context: "test-cluster", namespace: "acme", image: {pin}'

    def listed(name, declared, settings, runtime=", in: environment.docker", target=target, **expect):
        folder = project(name, ["kscript/run", "kscript/kubernetes"], (
            'import "kscript/run" as environment\nimport "kscript/kubernetes" as target\n'
            f'environment shop {{\n    run(as: site, entry: "web.kscript", port: 8080{runtime})\n    {declared}\n'
            f'    deploy(to: target({target}{settings}))\n}}\n'))
        return folder, run(folder, "deploy", "--env", "shop", "--plan", **expect)

    provided = 'provide([environment.mailpit, environment.postgres, environment.redis], database: "shop")'
    secrets = ', secrets: ["DATABASE_PASSWORD", "REDIS_PASSWORD"]'
    folder, found = listed("kubernetes-beside", provided, secrets)
    assert found["passEnv"] == ["KUBECONFIG"] and found["exec"] == ["kubectl"] and "program" not in found, found
    check, apply = found["steps"]
    options = ["--context", "test-cluster", "--namespace", "acme"]
    assert [step["program"] for step in found["steps"]] == ["kubectl"] * 2, found
    assert all(step["required"] == ["KUBECONFIG"] for step in found["steps"]), found
    # The first step reads and changes nothing. It fails for a Secret or a key that is not there.
    assert check["args"] == options + [
        "get", "secret", "shop-secrets", "--allow-missing-template-keys=false",
        "--output=go-template={{if .data.DATABASE_PASSWORD}}{{end}}{{if .data.REDIS_PASSWORD}}{{end}}"], check
    assert check["input"] == ""
    assert apply["args"] == options + ["apply", "--filename", "-"], apply
    for word in ("delete", "replace", "--prune", "--force"):
        assert all(word not in step["args"] for step in found["steps"]), found
    items = json.loads(apply["input"])["items"]
    order = [(item["kind"], item["metadata"]["name"]) for item in items]
    assert order == [
        ("Deployment", "shop"), ("Service", "shop"),
        ("NetworkPolicy", "mailpit"), ("Deployment", "mailpit"), ("Service", "mailpit"),
        ("NetworkPolicy", "postgres"), ("PersistentVolumeClaim", "postgres-data"), ("StatefulSet", "postgres"), ("Service", "postgres"),
        ("NetworkPolicy", "redis"), ("PersistentVolumeClaim", "redis-data"), ("StatefulSet", "redis"), ("Service", "redis"),
    ], order
    by = {key: item["spec"] for key, item in zip(order, items)}
    app = by[("Deployment", "shop")]["template"]["metadata"]["labels"]
    kinds = {"postgres": "StatefulSet", "redis": "StatefulSet", "mailpit": "Deployment"}
    for name, ports in (("postgres", [5432]), ("redis", [6379]), ("mailpit", [1025, 8025])):
        policy = by[("NetworkPolicy", name)]
        deployment = by[(kinds[name], name)]
        labels = deployment["template"]["metadata"]["labels"]
        assert policy == {
            "podSelector": {"matchLabels": labels}, "policyTypes": ["Ingress"],
            "ingress": [{"from": [{"podSelector": {"matchLabels": app}}],
                         "ports": [{"protocol": "TCP", "port": port} for port in ports]}],
        }, policy
        assert labels != app
        # Never two copies on one volume. A StatefulSet waits for the old pod to be gone, however it went.
        assert deployment["replicas"] == 1, deployment
        if kinds[name] == "StatefulSet":
            assert deployment["serviceName"] == name and deployment["updateStrategy"] == {"type": "RollingUpdate"}, deployment
            assert "strategy" not in deployment and "volumeClaimTemplates" not in deployment, deployment
        else:
            assert deployment["strategy"] == {"type": "Recreate"}, deployment
            assert not any("persistentVolumeClaim" in volume for volume in deployment["template"]["spec"]["volumes"])
        service = by[("Service", name)]
        assert service["selector"] == labels and [port["port"] for port in service["ports"]] == ports, service
        assert "type" not in service
        pod = deployment["template"]["spec"]
        [worker] = pod["containers"]
        security = worker["securityContext"]
        assert security["runAsNonRoot"] and security["readOnlyRootFilesystem"] and security["runAsUser"] > 0, security
        assert security["capabilities"] == {"drop": ["ALL"]} and not security["allowPrivilegeEscalation"]
        assert pod["automountServiceAccountToken"] is False and pod["securityContext"] == {"fsGroup": security["runAsGroup"]}
        assert worker["readinessProbe"]["exec"]["command"], worker
        assert "command" not in worker, "the entrypoint of the image stays"

    def parts(name):
        pod = by[(kinds[name], name)]["template"]["spec"]
        [worker] = pod["containers"]
        return worker, {volume["name"]: volume for volume in pod["volumes"]}, {
            mount["mountPath"]: mount for mount in worker["volumeMounts"]}, {
            item["name"]: item["value"] for item in worker.get("env", [])}

    worker, volumes, mounts, variables = parts("postgres")
    assert variables == {
        "POSTGRES_DB": "shop", "POSTGRES_USER": "app", "POSTGRES_PASSWORD_FILE": "/run/secrets/DATABASE_PASSWORD",
        "PGDATA": "/var/lib/postgresql/data/pgdata"}, variables
    assert volumes["secrets"]["secret"] == {
        "secretName": "shop-secrets", "defaultMode": 0o440, "items": [{"key": "DATABASE_PASSWORD", "path": "DATABASE_PASSWORD"}]}
    assert mounts["/run/secrets"]["readOnly"] is True
    assert mounts["/var/lib/postgresql/data"] == {"name": "data", "mountPath": "/var/lib/postgresql/data"}
    assert volumes["data"] == {"name": "data", "persistentVolumeClaim": {"claimName": "postgres-data"}}
    assert {"/tmp", "/run/postgresql"} <= set(mounts)
    worker, volumes, mounts, variables = parts("redis")
    # The command of the container keeps the entrypoint, and Kubernetes takes no `$(..)` out of it.
    assert worker["args"][:2] == ["sh", "-c"] and "/run/secrets/REDIS_PASSWORD" in worker["args"][2], worker
    assert worker["readinessProbe"]["exec"]["command"][2].count("$(") == 2, worker
    worker, volumes, mounts, variables = parts("mailpit")
    assert "data" not in volumes and "secrets" not in volumes and variables["MP_UI_BIND_ADDR"] == "0.0.0.0:8025"
    assert worker["resources"]["limits"] == {"memory": "64Mi"}
    # The application reads its passwords as before, from the same Secret.
    worker = by[("Deployment", "shop")]["template"]["spec"]["containers"][0]
    assert {item["name"] for item in worker["env"] if "valueFrom" in item} == {"DATABASE_PASSWORD", "REDIS_PASSWORD"}

    # A check that fails stops the plan before anything changes.
    log, broken = root / "kubectl.log", root / "kubectl.broken"
    mock = root / "kubernetes-beside-mock" / "kubectl"
    mock.parent.mkdir()
    mock.write_text(
        "#!/usr/bin/python3 -I\nimport os, sys\nsys.stdin.read()\n"
        f"open({str(log)!r}, 'a').write(sys.argv[5] + '\\n')\n"
        f"sys.exit(1 if sys.argv[5] == 'get' and os.path.exists({str(broken)!r}) else 0)\n", encoding="utf-8")
    mock.chmod(0o700)
    env["KUBECONFIG"] = "fixture"
    grants = ["--exec", str(mock), "--pass-env", "KUBECONFIG"]
    if os.name != "nt":
        broken.write_text("")
        run(folder, "deploy", "--env", "shop", *grants, error="KS_COMMAND_EXIT")
        assert log.read_text().split() == ["get"], log.read_text()
        broken.unlink()
        log.unlink()
        assert run(folder, "deploy", "--env", "shop", *grants)["code"] == 0
        assert log.read_text().split() == ["get", "apply"], log.read_text()

    _, found = listed("kubernetes-pull", "provide(environment.mySql)",
                      ', secrets: ["DATABASE_PASSWORD"], pullSecret: "registry"')
    pull, check, apply = found["steps"]
    assert pull["args"][4:] == ["get", "secret", "registry", "--output=name"], pull
    assert "{{if .data.DATABASE_ROOT_PASSWORD}}" in check["args"][-1], check
    items = json.loads(apply["input"])["items"]
    [database] = [item["spec"]["template"]["spec"] for item in items if item["kind"] == "StatefulSet" and item["metadata"]["name"] == "mysql"]
    assert database["imagePullSecrets"] == [{"name": "registry"}]
    # A new disk holds a folder of its own, which this database will not start in.
    assert {"name": "data", "mountPath": "/var/lib/mysql", "subPath": "data"} in database["containers"][0]["volumeMounts"]

    # Only an application with a Secret to read needs the first step.
    _, found = listed("kubernetes-mail", "provide(environment.mailpit)", "")
    assert found["program"] == "kubectl" and "steps" not in found, found
    # A rollback and a status concern the application alone.
    _, found = listed("kubernetes-undo", provided, secrets + ', action: "rollback"')
    assert found["args"][4:6] == ["rollout", "undo"], found

    for name, declared, settings, runtime, named in (
            ("loopback", provided, secrets, "", "mailpit"),
            ("own-service", 'service("search", image: "docker.io/acme/search@sha256:" + "e"->repeat(64))', "", ", in: environment.docker", "search"),
            ("own-postgres", 'provide(environment.postgres, external: true)\n    service("postgres", image: "docker.io/acme/db@sha256:" + "e"->repeat(64))',
             ', secrets: ["DATABASE_PASSWORD"]', ", in: environment.docker", "postgres"),
            ("no-secret", provided, ', secrets: ["REDIS_PASSWORD"]', ", in: environment.docker", "DATABASE_PASSWORD"),
            ("same-name", "provide(environment.mailpit)", ', app: "mailpit"', ", in: environment.docker", "mailpit"),
            ("twice", "provide(environment.mailpit)",
             ', services: {mailpit: {image: "docker.io/acme/mail@sha256:" + "e"->repeat(64), port: 1025}}', ", in: environment.docker", "mailpit")):
        listed(f"kubernetes-{name}", declared, settings, runtime, error="KS_THROW", names=named)
    # Services have the names of providers, so they never go to the namespace that everybody uses.
    for name, where in (("anywhere", ""), ("default", ', namespace: "default"')):
        listed(f"kubernetes-{name}", provided, secrets, target=f'context: "test-cluster", image: {pin}{where}',
               error="KS_THROW", names="namespace")


def check(cli, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci")
    # A compiler up to 0.16.0 stops at the same place, and does not repeat what a package says.
    speaks = subprocess.run([cli, "explain", "KS_SETTING"], capture_output=True, timeout=60).returncode == 0

    def run(folder, *args, error=None, names=None):
        proc = subprocess.run([cli, *args], cwd=folder, env=env, capture_output=True, timeout=60)
        assert (proc.returncode == 0) == (error is None), proc
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, proc
            assert names is None or not speaks or names in proc.stdout.decode(), proc
            return None
        return doc["result"]

    def project(name, packages, source):
        folder = root / name
        folder.mkdir()
        (folder / "kscript.json").write_text('{"schemaVersion":1,"dependencies":{}}', encoding="utf-8")
        for package in packages:
            run(folder, "lib", "add", package)
        (folder / "web.kscript").write_text("echo 'site'\n", encoding="utf-8")
        (folder / "environments.kscript").write_text(source, encoding="utf-8")
        run(folder, "deploy", "--lock")
        return folder

    for slug, settings in SETTINGS.items():
        package = "kscript/" + slug
        given = f'variables: {{GREETING: {text(VALUE)}}}' if slug in CARRIES else ""
        values = f'set: {{GREETING: {text(VALUE)}}}, ' if slug in CARRIES else ""
        old = project(f"{slug}-registered", [package], (
            f'import "{package}" as environment\n'
            f'environment {{ name: "staging", {settings}, {PORT[slug]}: 8081{EXTRA.get(slug, "")}{given and ", " + given} }}\n'))
        new = project(f"{slug}-listed", ["kscript/run", package], (
            'import "kscript/run" as environment\n'
            f'import "{package}" as target\n'
            'environment staging {\n'
            '    run(as: site, entry: "web.kscript", port: 8081, restart: "unless-stopped")\n'
            f'    env({values}require: ["APP_KEY"])\n'
            f'    deploy(to: target({settings}))\n'
            '}\n'))
        plan = run(new, "deploy", "--env", "staging", "--plan")
        assert plan == run(old, "deploy", "--env", "staging", "--plan"), slug
        assert plan["program"] == PROGRAMS[slug], slug
        if slug in CARRIES:
            assert carried(slug, plan["input"]) == {"KSCRIPT_ENV": "prod", **VARIABLES}, plan
        [target] = run(new, "deploy", "--list")["targets"]
        assert target["provider"] == "kscript/run", target
        # The launch preview still accepts a block that also deploys.
        run(new, "run", "--env", "staging", "--plan")
        # Execution keeps the exact executable and per-variable grants.
        mock = root / slug / PROGRAMS[slug]
        mock.parent.mkdir()
        mock.write_text("#!/usr/bin/python3 -I\nimport sys\nsys.stdin.read()\n", encoding="utf-8")
        mock.chmod(0o700)
        grants = [arg for key in plan["required"] for arg in ("--pass-env", key)]
        if plan["required"]:
            run(new, "deploy", "--env", "staging", "--exec", str(mock), error="KS_GRANT")
        env.update(dict.fromkeys(plan["required"], "fixture"))
        assert run(new, "deploy", "--env", "staging", "--exec", str(mock), *grants)["code"] == 0
        # Editing the destination drifts the command lock.
        source = (new / "environments.kscript").read_text(encoding="utf-8")
        (new / "environments.kscript").write_text(source + "// changed\n", encoding="utf-8")
        run(new, "deploy", "--env", "staging", "--exec", str(mock), *grants, error="KS_LOCK_DRIFT")
    # A value or a required name that a target cannot send stops the plan and is named.
    for slug, declared in (
            ("fly", 'require: ["LOST_KEY"]'), ("kubernetes", 'require: ["LOST_KEY"]'),
            ("systemd", 'require: ["LOST_KEY"]'), ("systemd", 'set: {LOST_KEY: "one"}'),
            ("fly", BESIDE),
            ("server", 'require: ["LOST_KEY"]'), ("server", 'set: {LOST_KEY: "one"}')):
        folder = root / f"{slug}-listed"
        before = (folder / "environments.kscript").read_text(encoding="utf-8")
        cases = before.split("    env(", 1)
        (folder / "environments.kscript").write_text(
            f"{cases[0]}    {declared if declared == BESIDE else f'env({declared})'}\n{cases[1].split(chr(10), 1)[1]}", encoding="utf-8")
        run(folder, "deploy", "--lock")
        run(folder, "deploy", "--env", "staging", "--plan", error="KS_THROW",
            names="mailpit" if declared == BESIDE else "LOST_KEY")
        (folder / "environments.kscript").write_text(before, encoding="utf-8")
    allowed(run, project)
    beside(run, project)
    systemd_beside(run, project)
    fly_beside(run, project)
    built(env, run, project)
    deploying(run, project)
    beside_kubernetes(root, env, run, project)
    print(f"{len(SETTINGS)} destinations matched their registrations and dispatched to mocks.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]).resolve(strict=True), Path(tmp).resolve())
