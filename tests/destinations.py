"""Compare `deploy(to: provider(...))` in a run environment with the provider's own registration."""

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
# These targets run the application alone, and never leave a service out without a word.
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
    for number, (services, more) in enumerate((
            (', database: "postgresql://app:open@shop-postgres/shop"', ""), (', database: "/data/shop.sqlite"', ""),
            (', database: "postgresql://app@db/shop", stores: ["database"]', ', volumes: {data: "/data"}'),
            (", redis: \"redis://cache/'; id\"", ""),
            ("", ', services: {postgres: target.Container(image: "docker.io/acme/db@sha256:" + "a"->repeat(64))}'))):
        deployed(f"server-wrong-{number}", "provide(postgres)", services, more, error="KS_THROW")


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
            ("fly", BESIDE), ("kubernetes", BESIDE), ("systemd", BESIDE),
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
    print(f"{len(SETTINGS)} destinations matched their registrations and dispatched to mocks.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]).resolve(strict=True), Path(tmp).resolve())
