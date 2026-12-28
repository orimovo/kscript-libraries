"""Offline named setup, deployment and connection defaults on the locked VM."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
PROVIDERS = PACKAGE.parents[1] / "providers"
DATA = dict(mysql="mySql", mariadb="mariaDb", postgres="postgres", valkey="valkey",
            meilisearch="meilisearch", rustfs="rustFs", mailpit="mailpit")
DATA["redis-provider"] = "redis"
OTHERS = ("server", "systemd", "fly", "kubernetes", "caddy", "nginx", "lets-encrypt", "backups")


def example(package):
    return (package / "README.md").read_text(encoding="utf-8").split("```kscript\n")[1].split("\n```")[0]


def test(cli, root):
    deps = {}
    for slug in ["run", "docker", "service-plan", *DATA, *OTHERS]:
        tree = PACKAGE.parent if slug in ("run", "service-plan") else PROVIDERS
        source = tree / ("kscript-" + slug)
        shutil.copytree(source, root / source.name)
        deps["kscript/" + slug] = {"path": source.name}
    (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci", DATABASE_PASSWORD="never-print")
    entry = root / "plans.test.kscript"

    def invoke(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        result = subprocess.run([cli, command, entry.name, *args, "--env", "ci", *flags],
                                cwd=root, env=env, capture_output=True, timeout=90)
        assert b"never-print" not in result.stdout + result.stderr
        assert (result.returncode == 0) == (error is None), (result, entry.read_text())
        report = json.loads(result.stdout)
        if error:
            assert report["diagnostics"][0]["code"] == error, report
        else:
            return report["result"]

    good = example(PACKAGE) + '''
assert(staging->missing([]) == ["DATABASE_PASSWORD"])
assert(local.settings.database == "mysql://app:PASSWORD@127.0.0.1:3306/local" and not local.settings->has("privateNetwork"))
assert(staging.settings.database == "mysql://app@mysql:3306/staging" and staging.settings.privateNetwork)
assert(launch.services.postgres.variables.POSTGRES_DB == "shop" and launch.services.postgres.image == environment.postgresImage)
assert(site->provide(environment.mailpit).services.mailpit.ports == ["1025:1025", "8025:8025"])
assert(environment.plan("staging", ready).required == ["DEPLOY_ROOT"])
assert(base.entry == "" and base.kind == "script" and base.port == 0 and base.runtime == "host")
assert(local.port == 8080 and local.settings.mail.mailers.mailpit.port == 1025 and staging.health.path == "/up")
assert(staging.settings.databasePasswordFile == "/run/secrets/DATABASE_PASSWORD")
assert(staging.providers == ["mysql"] and not staging.settings->has("mail"))
assert(staging->without([environment.mySql]).required == [])
let explicit = local->env(set: {MODE: "debug"}, require: ["MODE", "TOKEN", "TOKEN"], file: ".env.local")
let child = environment.block("child", explicit)->env(set: {MODE: "child"}, require: ["TOKEN"])
assert(child.variables.MODE == "child" and explicit.variables.MODE == "debug" and child.envFile == ".env.local")
assert(child->missing(["DATABASE_PASSWORD"]) == ["TOKEN"] and child->missing(["TOKEN", "DATABASE_PASSWORD"]) == [])
let first = explicit->config({app: {debug: true, title: "Shop"}})->steps(before: ["first"])
let second = environment.block("stage", first)->config({app: {debug: false}})->steps(before: ["second"], after: ["stop"])
assert(second.settings.app == {debug: false, title: "Shop"} and first.settings.app.debug)
assert(second.before == ["first", "second"] and second.after == ["stop"])
let job = second->run(as: environment.Process.service, name: "sync", args: ["one"], reload: true)
assert(job.health == {} and job.port == 0 and job.restart == "on-failure")
// A written restart: is told apart from the default of a kind, and is inherited.
assert(not job->has("restartSaid"))
let kept = job->run(restart: "on-failure")
assert(kept.restartSaid == true and kept->run(port: null).restartSaid == true)
assert(environment.block("job", kept).restartSaid == true)
assert(kept->run(as: environment.Process.script).restartSaid == false)
assert(job.serviceName == "sync" and job.reload and job.args == ["one"])
let changed = job->provide([environment.mailpit, environment.mySql, environment.mySql])
assert(changed.providers == ["mailpit", "mysql"])
let sidecar = job->service(name: "db", image: image)
assert(sidecar.services.db == {image: image} and not job.services->has("db"))
let custom = site->service("db", image, ports: ["13306:3306"], variables: {MODE: "debug"},
    command: ["server", "two words"], ready: ["probe", "--quiet"], data: "/db/data",
    memory: "128m", readOnly: true, secretFiles: {DB_KEY_FILE: "DB_KEY"}, user: "70:70", temp: ["/run/db"])
assert(custom.services.db == {
    image: image, ports: ["13306:3306"], variables: {MODE: "debug"}, command: ["server", "two words"],
    ready: ["probe", "--quiet"], data: "/db/data", memory: "128m", readOnly: true, secretFiles: {DB_KEY_FILE: "DB_KEY"},
    user: "70:70", temp: ["/run/db"]
})
let set = site->service("web", image, files: {"/etc/web/web.conf": "conf/web.conf"}, entrypoint: ["web", "-g"])
assert(set.services.web == {image: image, entrypoint: ["web", "-g"], files: {"/etc/web/web.conf": "conf/web.conf"}})
let managed = custom->provide([environment.mySql], images: {mysql: image})
let inherited = environment.block("test-app", managed)
assert(inherited.services.mysql.variables.MYSQL_DATABASE == "test_app")
assert(managed.services.mysql.variables.MYSQL_DATABASE == "local")
assert(managed.services.mysql.secretFiles == {MYSQL_PASSWORD_FILE: "DATABASE_PASSWORD", MYSQL_ROOT_PASSWORD_FILE: "DATABASE_ROOT_PASSWORD"})
assert(managed.required == ["DATABASE_PASSWORD"])
assert(inherited->without([environment.mySql]).services == custom.services)
assert(inherited->provide([environment.mySql], external: true).services == custom.services)
let own = site->provide([environment.postgres, environment.redis], images: {postgres: image}, database: "shop")
assert(own.services.postgres.image == image and own.services.redis.image == environment.redisImage)
assert(own.services.postgres.variables.POSTGRES_DB == "shop" and own.settings.database == "postgres://app:PASSWORD@127.0.0.1:5432/shop")
assert(environment.block("other", own).services.postgres.variables.POSTGRES_DB == "shop")
let mixed = first->steps(before: [["tool", "two words"], "last"], after: [["stop"]])
assert(mixed.before == ["first", ["tool", "two words"], "last"] and mixed.after == [["stop"]])
assert(environment.plan("staging", ready) == destination)
assert(job->provide(environment.mailpit) == job->provide([environment.mailpit]))
assert(inherited->without(environment.mySql) == inherited->without([environment.mySql]))
assert(custom->provide(environment.mySql, image: image) == managed)
assert(site->check("/up", every: 30s, timeout: 5s) == site->check("/up", every: 30, timeout: 5))
assert(site->check("/up", every: 1m30s).health.every == 90 and site->check("/up", every: 1h).health.every == 3600)
echo "checked"
'''
    entry.write_text(good, encoding="utf-8")
    invoke("lock")
    assert invoke("tree", "--why", "kscript/run")["effectiveGrants"] == []
    invoke("check")
    assert invoke("run")["output"] == "checked"
    exe = root / ("test.exe" if os.name == "nt" else "test")
    invoke("build", "--out", exe)
    result = subprocess.run([exe], cwd=root, env=env, capture_output=True, timeout=30)
    assert result.returncode == 0 and result.stdout.strip() == b"checked", result

    for slug in [*DATA, *OTHERS]:
        source = 'import "kscript/run" as setup\n'
        if slug in DATA:
            # The provider and kscript/run give the same lines of kscript-services.json. Each names its
            # own database and password variable.
            SAME = ""
            if slug in ("redis-provider", "valkey"):
                SAME = '''assert("{environment.settings(target).redis}"->contains(defaults.settings.redis->after("://")))
assert("{environment.settings(target, local: false).redis}"->contains(defaults->run(in: setup.docker).settings.redis->after("://")))
assert(defaults->run(in: setup.docker).settings.redisPasswordFile == "/run/secrets/{environment.deploy("staging", target).required[0]}")
'''
            if slug in ("meilisearch", "rustfs"):
                SAME = 'assert(defaults->run(in: setup.docker).settings == environment.settings(target, local: false))\n'
            source += f'''import "kscript/{slug}" as environment
let image = "registry.example.org/team/db@sha256:" + "a"->repeat(64)
let target = environment.block("staging", image)
let defaults = setup.block("staging", {{}})->provide([setup.{DATA[slug]}], external: true)
{SAME}assert(defaults.services == {{}})
let key = setup.{DATA[slug]}
let provided = defaults->provide([key], images: {{}}->set(key, image))
let spec = provided.services[key]
assert(spec.image == image and spec.ready.length > 0 and spec.ports.length > 0)
assert(spec.ports[0] == target.port->toString() + ":" + target.port->toString())
assert((spec->get("secretFiles") ?? {{}})->keys().length == environment.deploy("staging", target).required.length)
assert(setup.block("staging", {{}})->provide(key).services[key] == spec->set("image", setup.{DATA[slug]}Image))
for name, value in spec->get("variables") ?? {{}} {{ assert(not name->endsWith("PASSWORD") and not name->endsWith("KEY")) }}
assert(provided->without([key]).services == {{}})
{SAME}assert(defaults->run(in: setup.docker).services == {{}})
'''
        else:
            source += example(PROVIDERS / ("kscript-" + slug))
        source += '''
let request = environment.deploy("staging", target)
let ready = setup.block("staging", {})->deploy(to: request)
assert(setup.plan("staging", ready) == request)
'''
        entry.write_text(source, encoding="utf-8")
        invoke("lock")
        invoke("run")

    bad = [
        'environment.block("--help", {})', 'base->run(in: "unknown")',
        'base->run(port: 8080)', 'site->run(port: 65536)', 'site->run(entry: "../main.kscript")',
        'base->provide(["unknown"])', 'base->without(["unknown"])', 'base->env(require: ["INVALID-KEY"])',
        'base->env(set: {KSCRIPT_ENV: "prod"})', 'base->env(file: "../other")',
        'base->provide([environment.redis], images: {mysql: image})',
        'base->provide([environment.redis], images: {redis: "db:latest"})',
        'base->provide([environment.redis, environment.valkey], images: {redis: image, valkey: image})',
        'base->provide([environment.redis], images: {redis: image})->service("redis", image)',
        'base->service("redis", image)->provide([environment.redis], images: {redis: image})',
        'site->service("db", image, ports: ["8080:80"])',
        'site->service("db", image, ports: ["0.0.0.0:90:80"])',
        'site->service("db", image, ports: ["0:80"])',
        'site->service("db", image, ports: ["1:65536"])',
        'site->service("db", image, ports: ["90:80", "90:81"])',
        'site->service("db", image, data: "/data/../etc")',
        'site->service("db", image, data: "/data:/etc")',
        'site->service("db", image, data: "relative")',
        'site->service("db", image, memory: "1m --privileged")',
        'site->service("db", image, variables: {MODE: 1})',
        'site->service("db", image, variables: {MODE: "x"}, secretFiles: {MODE: "DB_KEY"})',
        'site->service("db", image, variables: {DB_PASSWORD: "x"})', 'site->service("db", image, variables: {API_TOKEN: "x"})',
        'site->service("db", image, secretFiles: {"--env": "DB_KEY"})', 'site->service("db", image, secretFiles: {DB_FILE: "../key"})',
        'site->service("db", image, secretFiles: {DB_FILE: 1})',
        'site->service("db", image, user: "root")', 'site->service("db", image, user: "0:0")', 'site->service("db", image, user: "70")',
        'site->service("db", image, temp: ["tmp"])', 'site->service("db", image, temp: ["/tmp", "/tmp"])', 'site->service("db", image, temp: ["/a:exec"])',
        'base->provide(environment.redis, image: image, external: true)', 'base->provide([environment.redis], images: {redis: image}, external: true)',
        'base->provide(environment.postgres, database: "Shop")', 'base->provide(environment.postgres, database: "")',
        'base->provide(environment.postgres, database: "a b")', 'base->provide(environment.postgres, database: "1a")',
        'site->service("db", image, command: [""])',
        'site->service("db", image, entrypoint: ["-c"])',
        'site->service("db", image, files: {"web.conf": "web.conf"})',
        'site->service("db", image, files: {"/run/secrets/x": "web.conf"})',
        'site->service("db", image, files: {"/etc/a:b": "web.conf"})',
        'site->service("db", image, files: {"/etc/x": ".env"})', 'site->service("db", image, files: {"/etc/x": "conf/.secrets"})',
        'site->service("db", image, files: {"/etc/x": "../x"})', 'site->service("db", image, files: {"/etc/x": "/etc/passwd"})',
        'site->service("db", image, files: {"/etc/x": "a b"})', 'site->service("db", image, files: {"/etc/x": 1})',
        'site->service("db", image, ready: ["--privileged"])',
        'base->steps(before: [" "])', 'base->steps(after: [[]])',
        'base->steps(before: [["tool", 1]])', 'base->steps(after: [1])',
        'base->check("/up")', 'site->check("/up", every: 1500ms)', 'site->check("/up", every: 2h)',
        'site->check("/up", timeout: 0s)',
        'base->provide([environment.redis, environment.valkey], image: image)',
        'base->provide(environment.redis, image: image, images: {redis: image})',
        'base->provide(environment.redis, image: "db:latest")', 'base->without("unknown")',
        'site->check("/../")', 'site->service("worker", image)',
        'site->service("db", "db:latest")', 'environment.plan("local", ready)',
        'environment.plan("staging", staging)', 'environment.plan("child", environment.block("child", ready))',
        'base->deploy(to: destination)', 'staging->deploy(to: destination->set("program", "sh"))',
        'staging->deploy(to: destination->set("required", ["LD_PRELOAD"]))',
        'staging->deploy(to: destination->set("args", ["run"]))',
    ]
    # A provider that builds first gives several commands. Each one is checked like a single one.
    shell = ('let ssh = {program: "ssh", args: ["-F", "/dev/null", "-o", "StrictHostKeyChecking=yes", "-o", '
             "'IdentityFile=${file:DEPLOY_KEY}', \"--\", '${host:DEPLOY_HOST}', \"/usr/local/libexec/kscript-server\"], "
             'input: "x", required: [], values: ["DEPLOY_HOST", "DEPLOY_KEY"], timeout: 60}\n'
             "let push = {program: \"docker\", args: [\"--config\", '${temp:DOCKER}', \"push\", \"registry.example.org/a/b:1\"], "
             'input: "", required: []}\n'
             'let copy = {program: "rsync", args: ["--rsh=/usr/bin/ssh -F /dev/null -o StrictHostKeyChecking=yes", "--", "dist/", "u@h:/srv/x/"], '
             'input: "", required: []}\n')
    shell += ('let kube = ["--context", "lab", "--namespace", "shop"]\n'
              'let look = {program: "kubectl", args: kube->push("get", "secret")->push("shop-secrets", "--output=name"), '
              'input: "", required: ["KUBECONFIG"]}\n'
              'let apply = {program: "kubectl", args: kube->push("apply", "--filename")->push("-"), input: "x", required: ["KUBECONFIG"]}\n'
              'let read = kube->push("get", "secret")->push("shop-secrets", "--allow-missing-template-keys=false")\n'
              "let names = look->set(\"args\", read->push('--output=go-template={{if .data.A_1}}{{end}}{{if .data.B}}{{end}}'))\n")
    shell += ('let fly = {program: "flyctl", args: ["deploy", "--app", "shop-postgres", "--config", "/dev/stdin", "--image", "registry.example.org/a/b:1", '
              '"--strategy", "immediate", "--wait-timeout", "120s", "--no-public-ips"], input: "x", '
              'required: ["FLY_API_TOKEN", "FLY_CONFIG_DIR"]}\n')
    entry.write_text(example(PACKAGE) + "\n" + shell + '\nlet several = {steps: [push, copy, ssh, look, names, apply, fly]}\n'
                     'assert(environment.plan("staging", staging->deploy(to: several)) == several)\necho "checked"\n', encoding="utf-8")
    invoke("lock")
    assert invoke("run")["output"] == "checked"
    step = "staging->deploy(to: {{steps: [{}]}})".format
    bad_steps = [
        step(""), step(", ".join(["ssh"] * 17)), 'staging->deploy(to: {steps: [ssh], required: []})', step('ssh->set("program", "sh")'),
        step('ssh->set("shell", true)'), step('ssh->set("required", ["LD_PRELOAD"])'), step('ssh->set("args", ["host", "id"])'),
        step('ssh->set("args", ssh.args->map(fn(arg) => arg == "StrictHostKeyChecking=yes" ? "StrictHostKeyChecking=no" : arg))'),
        step('ssh->set("args", ssh.args->push("id"))'), step('ssh->set("args", ssh.args->filter(fn(arg) => not arg->startsWith("Identity")))'),
        step('push->set("args", ["push", "a/b", "c", "d"])'), step("push->set(\"args\", ['--config', '${temp:DOCKER}', 'run', 'x'])"),
        step('copy->set("args", ["-a", "dist/", "u@h:/srv/x/"])'), step('copy->set("args", copy.args->push("-esh"))'),
        step('look->set("required", [])'), step('look->set("required", ["KUBECONFIG", "HOME"])'), step('look->set("input", "x")'),
        step('look->set("args", kube->push("delete", "secret")->push("shop-secrets", "--output=name"))'),
        step('look->set("args", kube->push("get", "pods")->push("shop", "--output=name"))'), step('look->set("args", kube->push("get", "secret")->push("--all", "--output=name"))'),
        step('look->set("args", kube->push("get", "secret")->push("shop-secrets", "--server=other"))'),
        step('apply->set("args", kube->push("apply", "--filename")->push("-", "--prune"))'),
        step('apply->set("args", kube->push("apply", "--filename")->push("http://example.org/x"))'),
        step('apply->set("args", ["apply", "--filename", "-"])'),
        # No step keeps what kubectl printed, and no template prints a value of a Secret.
        step('look->set("digest", "out")'), step('names->set("digest", "out")'), step('apply->set("digest", "out")'),
        *[step(f"names->set(\"args\", read->push('--output=go-template={template}'))") for template in (
            "", "{{.data.A}}", "{{if .data.A}}{{.data.A}}{{end}}", "{{if .data.A}}{{end}}{{.data.A}}",
            "x{{if .data.A}}{{end}}", "{{if .data.a b}}{{end}}", "{{range .data}}{{.}}{{end}}")],
        step('look->set("args", read->push("--output=name"))'),
        step('look->set("args", kube->push("get", "secret")->push("shop-secrets", "--output=name")->push("--output=name"))'),
        # A step of Fly deploys without a public address, with Fly's two variables and nothing else.
        step('fly->set("args", ["deploy", "--app", "shop-postgres", "--no-public-ips"])'),
        step('fly->set("args", fly.args->filter(fn(arg) => arg != "--no-public-ips"))'),
        step('fly->set("args", fly.args->push("--yes"))'),
        step('fly->set("args", fly.args->map(fn(arg) => arg == "/dev/stdin" ? "fly.toml" : arg))'),
        step('fly->set("args", fly.args->map(fn(arg) => arg == "deploy" ? "destroy" : arg))'),
        step('fly->set("required", [])'), step('fly->set("required", ["FLY_API_TOKEN", "FLY_CONFIG_DIR", "HOME"])'),
        step('fly->set("digest", "out")'), step('fly->set("values", ["HOME"])'),
    ]
    for call in bad_steps:
        entry.write_text(example(PACKAGE) + "\n" + shell + "\necho " + call + "\n", encoding="utf-8")
        invoke("run", error="KS_THROW")

    entry.write_text(good, encoding="utf-8")
    invoke("lock")
    for call in bad:
        entry.write_text(example(PACKAGE) + "\necho " + call + "\n", encoding="utf-8")
        invoke("run", error="KS_THROW")
    # An undeclared key is rejected by 0.7.0 and dropped by later compilers; it must never reach the plan.
    entry.write_text(example(PACKAGE) + '''
let extra = destination->set("token", "x")
let deployed = staging->deploy(to: extra) catch Validation => staging->deploy(to: destination)
assert(deployed.destination == destination and not deployed.destination->has("token"))
assert(environment.plan("staging", deployed) == destination)
let planned = environment.plan("staging", deployed->set("destination", extra)) catch Validation => destination
assert(planned == destination and not planned->has("token"))
echo "checked"
''', encoding="utf-8")
    assert invoke("run")["output"] == "checked"
    entry.write_text(example(PACKAGE) + '\nhostProcess(["docker"])\n', encoding="utf-8")
    invoke("check", error="KS_CALL")
    print(f"kscript/run passed VM and standalone, 17 destinations, 8 settings pairs and sidecars, {len(bad) + len(bad_steps)} invalid setups and denied effect")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    with tempfile.TemporaryDirectory() as directory:
        test(Path(sys.argv[1]).resolve(strict=True), Path(directory).resolve())
