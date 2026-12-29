"""Run with python3 -B tests/settings.py /path/to/kscript."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from local_packages import application

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "libraries" / "kscript-settings"
# Made up. No output may ever repeat it.
SECRET = "zq-made-up-7"
SOURCE = """import "kscript/settings" as settings
interface Mail { from: string, host: string = "localhost" }
settings App {
    port: int = 1
    token: hidden string?
    mail: Mail?
    tags: list<string>?
}
echo App.port
echo App
echo App.mail?.from ?? "no mail"
for each in settings.sources(App) { echo "{each.field} {each.variable} {each.from}" }
echo settings.environment()
"""
NEEDS = """import "kscript/settings" as settings
settings App { port: int, token: hidden string }
settings Mail(prefix: "mail") { host: string }
echo App.port
"""
# What a deployment hands over: values in the program, names for the server.
DEPLOYED = """import "kscript/settings" as settings
settings App {
    name: string = "Shop"
    debug: bool = false
    greeting: string = "hello"
    databaseUrl: hidden string
    mailFrom: string?
}
echo App.name
"""
ENVIRONMENTS = """import "kscript/run" as environment
import "kscript/server" as server
environment production {
    run(as: site, entry: "web.kscript", port: 8080)
    config(CONFIG)
    env(set: {DEBUG: "true"})
    deploy(to: server(
        folder: "/srv/shop", access: server.Access(), networks: ["edge"], TARGET
        build: server.Build(
            repository: "ghcr.io/acme/shop", entry: "web.kscript",
            base: "docker.io/library/debian@sha256:" + "a"->repeat(64),
            compiler: {version: "0.17.0", sha256: "c"->repeat(64)}
        )
    ))
}
"""


def write(app, **files):
    for name, text in files.items():
        (app / {"env": ".env", "local": ".env.local"}.get(name, f"{name}.kscript")).write_text(text, encoding="utf-8")


def manifest(app, **more):
    package = {"kscript/settings": {"path": PACKAGE.name}}
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": package, **more}), encoding="utf-8")


def run(command, app, **environment):
    clean = {k: v for k, v in os.environ.items() if k not in {"PORT", "TOKEN", "MAIL_FROM", "MAIL_HOST", "KSCRIPT_ENV"}}
    clean["KSCRIPT_HOME"] = str(app.parent / "home")
    done = subprocess.run(command, cwd=app, capture_output=True, text=True, encoding="utf-8", timeout=300, env=clean | environment)
    assert SECRET not in done.stdout + done.stderr, command
    return done


def lines(command, app, **environment):
    done = run(command, app, **environment)
    assert done.returncode == 0, done
    return done.stdout.splitlines()


def problem(command, app, **environment):
    done = run(command, app, **environment)
    assert done.returncode, done
    return json.loads(done.stdout)["diagnostics"][0]


def sources(found):
    return {line.split()[0]: line.split()[2] for line in found if len(line.split()) == 3}


def copied(package, folder):
    """The package without its compiler range, which a branch of the compiler does not meet yet."""
    shutil.copytree(package, folder / package.name)
    path = folder / package.name / "kscript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("kscript", None)
    path.write_text(json.dumps(data), encoding="utf-8")


def deployed(kscript, app):
    """The plan names the settings that travel in the program and the ones that the server gives."""
    copied(PACKAGE, app)
    manifest(app, settings={"name": "Tea"})
    # The command of a package needs its reviewed digest, so it comes from the catalogue.
    for package in ("kscript/run", "kscript/server"):
        lines([kscript, "lib", "add", package], app)
    write(app, web=DEPLOYED, env=f"DATABASE_URL={SECRET}\nMAIL_FROM={SECRET}\n")

    def plan(config='{greeting: "hi"}', target='variables: ["DATABASE_URL"],', find=lines):
        write(app, environments=ENVIRONMENTS.replace("CONFIG", config).replace("TARGET", target))
        lines([kscript, "lock", "web.kscript"], app)
        lines([kscript, "deploy", "--lock"], app)
        return find([kscript, "deploy", "--env", "production", "--plan"], app)

    result = json.loads("".join(plan()))["result"]
    assert result["settings"] == {
        "carried": ["DEBUG", "GREETING", "NAME"], "server": ["DATABASE_URL"], "optional": ["MAIL_FROM"]}, result["settings"]
    [image] = [step["input"] for step in result["steps"] if "--tag" in step["args"]]
    assert '"--env","production"' in image and '"--read-env","DATABASE_URL"' in image, image
    request = json.loads(result["steps"][-1]["input"])
    assert request["values"] == {"DATABASE_URL": "${env:DATABASE_URL}", "DEBUG": "true"}, request
    # The value has no way to the server, and a secret has no place in a file that others read.
    found = plan(target="", find=problem)
    assert found["code"] == "KS_THROW" and "DATABASE_URL" in found["message"], found
    for config in (f'{{databaseUrl: "{SECRET}"}}', '{greetings: "hi"}'):
        assert plan(config=config, find=problem)["code"] == "KS_SETTING", config


# Exchange rates of kscript/money, kept in kscript.json.
RATES = """import "kscript/money" as money
import "kscript/settings" as settings
settings Shop { rates: map = {} }
echo money.total([EUR10, GBP1], money.rates("GBP", Shop.rates))
"""


def exchange_rates(kscript, app):
    application(app, ["money", "settings"], {"main.kscript": RATES})
    spec = json.loads((app / "kscript.json").read_text(encoding="utf-8"))
    spec["settings"] = {"rates": {"EUR": 0.85}}
    (app / "kscript.json").write_text(json.dumps(spec), encoding="utf-8")
    lines([kscript, "lock", "main.kscript"], app)
    assert lines([kscript, "main.kscript"], app) == ["GBP9.50"]


def check(kscript, app):
    write(app, main=SOURCE)
    manifest(app)
    lines([kscript, "lock", "main.kscript"], app)
    script = [kscript, "main.kscript"]
    found = lines(script, app)
    assert found[0] == "1" and found[2] == "no mail" and found[-1] == "null", found
    assert sources(found[3:]) == {
        "port": "default", "token": "none", "mail.from": "none", "mail.host": "default", "tags": "none"}, found

    # Each source is stronger than the one before it.
    manifest(app, settings={"port": 2, "mail": {"from": "a@example.test"}, "tags": ["x", "y"]},
             environments={"local": {"default": True, "settings": {"port": 3}}})
    found = lines(script, app)
    assert found[0] == "3" and found[2] == "a@example.test" and found[-1] == "local", found
    assert sources(found[3:])["tags"] == "kscript.json", found
    write(app, env=f"PORT=4\nTOKEN={SECRET}\nMAIL_HOST=mail.test\n")
    found = lines(script, app)
    assert found[0] == "4" and sources(found[3:])["token"] == ".env", found
    write(app, local="PORT=5\n")
    assert lines(script, app)[0] == "5"
    assert lines(script, app, PORT="6")[0] == "5"
    assert lines([*script, "--read-env", "PORT"], app, PORT="6")[0] == "6"

    # A program of its own has kscript.json and no file.
    program = app / ("app" + (".exe" if os.name == "nt" else ""))
    lines([kscript, "build", "main.kscript", "--env", "local", "--out", program], app)
    assert lines([program], app)[0] == "3"
    assert lines([program, "--read-env", "PORT"], app, PORT="7")[0] == "7"
    program.unlink()

    # Everything that is wrong, at once and by name.
    write(app, main=NEEDS, env=f"PORT={SECRET}\n", local="")
    manifest(app)
    lines([kscript, "lock", "main.kscript"], app)
    found = problem(script, app)
    assert found["code"] == "KS_SETTING", found
    said = {(p["variable"], p["reason"], p.get("from")) for p in found["problems"]}
    assert said == {("PORT", "invalid", ".env"), ("TOKEN", "missing", None), ("MAIL_HOST", "missing", None)}, found

    # Only the reviewed source has the operations of the host.
    entry = app / PACKAGE.name / "src/index.kscript"
    entry.write_bytes(entry.read_bytes() + b"\n")
    # With --locked: a compiler of kscript-lang#827 takes a change without it.
    assert problem([kscript, "check", "main.kscript", "--locked", "--json"], app)["code"] == "KS_LOCK_DRIFT"
    (app / "kscript.lock").unlink()
    assert problem([kscript, "check", "main.kscript", "--json"], app)["code"] == "KS_CATALOG_INCOMPATIBLE"


if __name__ == "__main__":
    cli = str(Path(sys.argv[1]).resolve())
    if subprocess.run([cli, "explain", "KS_SETTING"], capture_output=True, timeout=60).returncode:
        print("::warning title=Skipped test::Skipped the settings of an application: this KScript does not know them")
        raise SystemExit
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        for name in ("app", "tested", "deployed"):
            (work / name).mkdir()
        copied(PACKAGE, work / "app")
        check(cli, work / "app")
        copied(PACKAGE, work / "tested")
        manifest(work / "tested")
        shutil.copy2(ROOT / "tests/settings.test.kscript", work / "tested")
        lines([cli, "test", "settings.test.kscript"], work / "tested")
        deployed(cli, work / "deployed")
        exchange_rates(cli, work / "rates")
    print("Checked the settings of an application: order, problems, tests, a program of its own, a deployment")
