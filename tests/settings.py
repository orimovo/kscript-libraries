"""Run with python3 -B tests/settings.py /path/to/kscript."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parents[1] / "libraries" / "kscript-settings"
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


def write(app, **files):
    for name, text in files.items():
        (app / {"env": ".env", "local": ".env.local"}.get(name, f"{name}.kscript")).write_text(text, encoding="utf-8")


def manifest(app, **more):
    package = {"kscript/settings": {"path": PACKAGE.name}}
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": package, **more}), encoding="utf-8")


def run(command, app, **environment):
    clean = {k: v for k, v in os.environ.items() if k not in {"PORT", "TOKEN", "MAIL_FROM", "MAIL_HOST", "KSCRIPT_ENV"}}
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
    assert problem([kscript, "check", "main.kscript", "--json"], app)["code"] == "KS_LOCK_DRIFT"
    (app / "kscript.lock").unlink()
    assert problem([kscript, "check", "main.kscript", "--json"], app)["code"] == "KS_CATALOG_INCOMPATIBLE"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        shutil.copytree(PACKAGE, work / PACKAGE.name)
        check(str(Path(sys.argv[1]).resolve()), work)
    print("Checked the settings of an application: order, problems, a program of its own")
