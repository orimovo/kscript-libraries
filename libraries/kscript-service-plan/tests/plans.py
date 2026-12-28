"""Check all eight data providers independently with a developer CLI. No Docker or services."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


LIBRARIES = Path(__file__).resolve().parents[2]
# Internal port, readiness executable and persistent volume destination.
SERVICES = {
    "mysql": (3306, "mysqladmin", "/var/lib/mysql"),
    "mariadb": (3306, "healthcheck.sh", "/var/lib/mysql"),
    "postgres": (5432, "pg_isready", "/var/lib/postgresql/data"),
    "redis-provider": (6379, "sh", "/data"),
    "valkey": (6379, "sh", "/data"),
    "meilisearch": (7700, "curl", "/meili_data"),
    "rustfs": (9000, "curl", "/data"),
    "mailpit": (1025, "/mailpit", None),
}


def check_document(slug, text, custom):
    doc = json.loads(text)
    assert doc["name"] == ("shop-stage" if custom else "staging")
    service = "redis" if slug == "redis-provider" else slug
    assert list(doc["services"]) == [service]
    spec = doc["services"][service]
    port, executable, data = SERVICES[slug]
    ports = [f"127.0.0.1:{15432 if custom else port}:{port}"]
    if service in ("mailpit", "rustfs"):
        extra = 8025 if service == "mailpit" else 9001
        ports.append(f"127.0.0.1:{extra + 10000 if custom else extra}:{extra}")
    assert spec["ports"] == ports
    assert spec["image"] == f"registry.example.org/team/{service}@sha256:" + ("1" if custom else "a") * 64
    assert spec["pull_policy"] == "never" and spec["security_opt"] == ["no-new-privileges:true"]
    assert spec["healthcheck"]["test"][:2] == ["CMD", executable]
    if data:
        assert doc["volumes"] == {service + "-data": {}}
        assert spec["volumes"] == [f"{service}-data:{data}"]
    else:
        assert "volumes" not in spec and "volumes" not in doc and spec["mem_limit"] == "64m"

    def guarded(command, ref):
        """No server starts with an empty password, which would leave it open."""
        guard = f"head -n 1 {ref} | grep -q . && "
        assert command.startswith(guard), command
        if os.name != "posix":
            return
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "password"
            for text, runs in (("", False), ("\n", False), ("one\n", True), ("one", True)):
                file.write_text(text, encoding="utf-8")
                check = guard.replace(ref, str(file)) + "true"
                assert (subprocess.run(["sh", "-c", check]).returncode == 0) == runs, text

    def secret(env):
        """The path of a file that Compose fills. No variable and no command has the value."""
        assert env in spec["secrets"] and doc["secrets"][env] == {"environment": env}
        assert "${" not in text
        return "/run/secrets/" + env

    prefix = service.upper()
    if service in ("mysql", "mariadb", "postgres"):
        db = "shop_stage" if custom else "shop"
        user = "reader" if custom else "app"
        password = prefix + "_PASSWORD"
        expected = {prefix + ("_DB" if service == "postgres" else "_DATABASE"): db,
                    prefix + "_USER": user, password + "_FILE": secret("DB_PASSWORD" if custom else password)}
        if service == "postgres":
            assert spec["healthcheck"]["test"][-4:] == ["-U", user, "-d", db]
        else:
            root = prefix + "_ROOT_PASSWORD"
            expected[root + "_FILE"] = secret(root)
    elif service in ("redis", "valkey"):
        ref = secret("CACHE_PASSWORD" if custom else prefix + "_PASSWORD")
        expected = None
        assert spec["command"][:2] == ["sh", "-c"] and ref in spec["command"][2] and "--appendonly yes" in spec["command"][2]
        guarded(spec["command"][2], ref)
        assert ref in spec["healthcheck"]["test"][3] and service + "-cli ping" in spec["healthcheck"]["test"][3]
    elif service == "rustfs":
        expected = {"RUSTFS_ADDRESS": ":9000", "RUSTFS_CONSOLE_ADDRESS": ":9001",
                    "RUSTFS_CONSOLE_ENABLE": "true", "RUSTFS_VOLUMES": "/data",
                    "RUSTFS_ACCESS_KEY_FILE": secret("STORAGE_KEY" if custom else "RUSTFS_ACCESS_KEY"),
                    "RUSTFS_SECRET_KEY_FILE": secret("PRIVATE_KEY" if custom else "RUSTFS_SECRET_KEY")}
    elif service == "meilisearch":
        expected = {"MEILI_HTTP_ADDR": "0.0.0.0:7700", "MEILI_NO_ANALYTICS": "true", "MEILI_ENV": "production"}
        ref = secret("SEARCH_KEY" if custom else "MEILI_MASTER_KEY")
        guarded(spec["command"][2], ref)
    else:
        expected = {"MP_SMTP_BIND_ADDR": "0.0.0.0:1025", "MP_UI_BIND_ADDR": "0.0.0.0:8025",
                    "MP_MAX_MESSAGES": "500" if custom else "200"}
    assert spec.get("environment") == expected, spec


def invalid(slug):
    yield 'environment.deploy("other", target)', "KS_THROW"
    yield 'environment { name: "--help", image: image }', "KS_THROW"
    yield 'environment { name: "a", image: "db:latest" }', "KS_THROW"
    yield 'environment { name: "a", image: image->replace("team", "../team") }', "KS_THROW"
    yield 'environment { name: "a", image: image->replace("@sha256:", ":latest@sha256:") }', "KS_THROW"
    yield 'environment { name: "a", image: image->replace("a", "G") }', "KS_THROW"
    fields = {"port": [0, 65536], "image": ["bad:tag"]}
    if slug in ("mysql", "mariadb", "postgres"):
        fields.update(database=["", "x;drop", "d" * 64], user=["--root", "root", "a" * 33])
        if slug != "postgres":
            fields["passwordEnv"] = [slug.upper() + "_ROOT_PASSWORD"]
    elif slug == "rustfs":
        fields.update(bucket=["../data", "-bad", "ab"], console=[9000, 0, 65536],
                      secretEnv=["RUSTFS_ACCESS_KEY", ""])
    elif slug == "meilisearch":
        fields["prefix"] = ["x/y", "a" * 129]
    elif slug == "mailpit":
        fields.update(inboxPort=[1025, 0, 65536], keep=[0, 1000001], **{"from": ["x\r\ny", "a" * 255]})
    if slug != "mailpit":
        credential = "keyEnv" if slug in ("rustfs", "meilisearch") else "passwordEnv"
        fields.setdefault(credential, []).extend(["LD_PRELOAD", "x", "A:-x", "A\n_KEY", "2_KEY",
                                                 "DOCKER_KEY", "COMPOSE_KEY", "A" * 125 + "_KEY"])
    for field, values in fields.items():
        for value in values:
            code = "KS_THROW"
            if field in ("port", "inboxPort", "console") and not 1 <= value <= 65535:
                code = "KS_PORT"
            if field == "keep" or (field == "prefix" and len(value) > 128) or (field == "bucket" and len(value) < 3):
                code = "KS_REFINEMENT"
            if field == "from":
                code = "KS_EMAIL"
            yield f'environment.deploy("staging", target->set("{field}", {json.dumps(value)}))', code


def exercise(kscript, root, slug):
    app = root / slug
    deps = {}
    for name in {slug, "service-plan"}:
        tree = LIBRARIES if name == "service-plan" else LIBRARIES.parent / "providers"
        source = tree / ("kscript-" + name)
        shutil.copytree(source, app / source.name)
        deps["kscript/" + name] = {"path": source.name, "labels": [] if name == "service-plan" else ["dev", "ci"]}
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    entry = app / "plans.test.kscript"
    package = app / ("kscript-" + slug)
    readme = (package / "README.md").read_text(encoding="utf-8")
    snippet = readme.split("```kscript\n", 1)[1].split("\n```", 1)[0]
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci", DB_PASSWORD="must-never-appear")

    def write(source):
        entry.write_text(source + "\n", encoding="utf-8", newline="\n")

    def cli(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        proc = subprocess.run([kscript, command, entry.name, *args, "--env", "ci", *flags], cwd=app, env=env,
                              capture_output=True, timeout=120)
        assert (proc.returncode == 0) == (error is None), (slug, proc, entry.read_text())
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (doc, entry.read_text())
        else:
            return doc["result"]

    def standalone(name, expected=None):
        exe = app / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", exe)
        proc = subprocess.run([exe], cwd=app, env=env, capture_output=True, timeout=30)
        if expected is None:
            assert proc.returncode and b"KS_THROW" in proc.stderr, proc
        else:
            assert not proc.returncode and proc.stdout.decode().rstrip("\r\n") == expected, proc

    write(snippet)
    cli("lock")
    for name in deps:
        assert not cli("tree", "--why", name)["effectiveGrants"]
    cli("check")
    assert cli("run")["output"] == ""
    if slug == "service-plan":
        standalone("check", "")
        invalid_helper = ['plan.variable("PATH")', 'plan.variable("A_KEY=OTHER_KEY")',
                           'plan.check({name: "a", image: image + "a", port: 80})',
                           'plan.check({name: "a", image: image, port: -1})',
                           'plan.compose("unknown", target, 3306, {}, {})',
                           'plan.compose("mysql", target, 3306, {LD_PRELOAD: "/lib/x"}, {})',
                           'plan.compose("mysql", target, 3306, {MYSQL_USER: "bad\\nname"}, {})',
                           'plan.compose("mysql", target, 3306, {}, {MYSQL_PASSWORD: "PATH"})',
                           'plan.compose("mysql", target, 3306, {}, {}, data: "/var/run/docker.sock")']
        for expression in invalid_helper:
            write(snippet + '\nlet target = {name: "test", image: image, port: 3306}\n' + expression)
            cli("run", error="KS_PORT" if "port: -1" in expression else "KS_THROW")
        return len(invalid_helper)

    write(snippet + '''
let result = environment.deploy("staging", target)
assert(result->keys()->sortBy(fn(key) => key) == ["args", "input", "program", "required"])
assert(result.program == "docker")
assert(result.args == ["compose", "--project-name", "staging", "--file", "-", "up", "--detach", "--no-build", "--wait"])
echo result.input''')
    for custom in (False, True):
        if custom:
            write((package / "tests/settings.test.kscript").read_text(encoding="utf-8"))
        cli("check")
        output = cli("run")["output"]
        assert "must-never-appear" not in output
        check_document(slug, output, custom)
        standalone("custom" if custom else "example", output)
    bad = list(invalid(slug))
    for i, (expression, expected) in enumerate(bad):
        write(snippet + "\nlet image = target.image\necho " + expression)
        cli("run", error=expected)
        if i == 0:
            standalone("mismatch")
    # An undeclared key is rejected by 0.7.0 and dropped by later compilers; it must never reach the plan.
    write(snippet + '''
let image = target.image
let kept = environment.deploy("staging", target)
let extra = environment.deploy("staging", target->set("password", "unrecognized")) catch Validation => kept
assert(extra == kept)
echo "dropped"''')
    assert cli("run")["output"].splitlines()[-1] == "dropped"
    static = [('environment { name: "stage", image: image, port: 0 }', "KS_PORT"),
              ('environment { name: "stage", image: image, password: "literal" }', "KS_LABEL"),
              ('environment.deploy("staging", {})', "KS_FIELD"), ('hostProcess(["docker"])', "KS_CALL")]
    for expression, code in static:
        write(snippet + "\nlet image = target.image\necho " + expression)
        cli("check", error=code)
    return len(bad) + len(static)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    cli = parser.parse_args().kscript.resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        result = sum(exercise(cli, Path(tmp).resolve(), slug) for slug in ["service-plan", *SERVICES])
    print(f"Checked {len(SERVICES)} data providers and helper on locked VM and standalone. "
          f"Rejected {result} invalid cases, including a standalone name mismatch per provider.")
