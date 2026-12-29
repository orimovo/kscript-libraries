"""Run with python3 -B tests/providers.py /path/to/kscript. No Docker required."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile

from locks import committed


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "libraries" / "kscript-providers"
EXAMPLE = ROOT / "examples" / "providers"
NAME = "kscript/providers"
ENTRY = "plans.kscript"
IMAGE = "registry.example.org/acme/worker@sha256:" + "0123456789abcdef" * 4
SELECT = ["kscript", "lib", "get"]
LOCAL = ["kscript", "run", "job.kscript", "--env", "local", "--locked"]
PRODUCTION = [*SELECT, "--omit=dev,local,ci,web"]
BUILD = ["kscript", "build", "job.kscript", "--out", "worker", "--env", "prod", "--locked"]
DOCKER = [
    "docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
    "--user=65532:65532", "--cap-drop=ALL", "--security-opt=no-new-privileges",
    "--env", "KSCRIPT_ENV=prod", IMAGE,
]
SITE = ["kscript", "run", "web.kscript", "--serve", "--listen", "127.0.0.1:9090", "--env", "local", "--locked"]
EXPECTED = "\n".join("[" + ", ".join(args) + "]" for args in (
    SELECT, LOCAL, PRODUCTION, BUILD, DOCKER, ["DB_PASSWORD"], SITE,
))


def check(kscript, root):
    planner = shutil.copytree(EXAMPLE, root / "planner")
    shutil.copytree(PACKAGE, planner / PACKAGE.name)
    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"))
    env.pop("KSCRIPT_ENV", None)

    def cli(*args, cwd=planner, error=None, ambient=None):
        child_env = dict(env, KSCRIPT_ENV=ambient) if ambient else env
        proc = subprocess.run([kscript, *args], capture_output=True, cwd=cwd,
                              env=child_env, timeout=120)
        # A newer `check` ends with 1 for mistakes, where it ended with 3.
        refused = (1, 3) if args[0] == "check" else (3,)
        assert proc.returncode in (refused if error else (0,)), (args, proc)
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, (args, doc)
        else:
            return doc["result"]

    def native(name, expected=None, entry="plans.test.kscript"):
        exe = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", entry, "--out", exe, "--env", "ci", "--locked")
        proc = subprocess.run([exe], cwd=root, capture_output=True, env=env, timeout=10)
        if expected is None:
            assert proc.returncode and b"KS_THROW" in proc.stderr, proc
        else:
            assert proc.returncode == 0 and proc.stdout.decode() == expected + "\n", proc

    # Verify the committed development lock and the application's production boundary.
    committed(kscript, planner, "lock", ENTRY, "--env", "local", env=env, name="kscript.dev.lock")
    graph = cli("tree", ENTRY, "--why", NAME, "--env", "local", "--locked")
    assert graph["effectiveGrants"] == [] and graph["origin"] == "local", graph
    cli("run", ENTRY, "--env", "prod", "--locked", error="KS_IMPORT")
    cli("run", ENTRY, "--env", "ci", "--locked", ambient="prod", error="KS_ENVIRONMENT")
    blocked = root / "blocked"
    cli("build", ENTRY, "--out", blocked, "--locked", ambient="dev", error="KS_IMPORT")
    for label in ("dev", "ci", "providers"):
        assert cli("lib", "get", "--omit=" + label)["omitted"] == [NAME]
        cli("run", ENTRY, "--env", "local", "--locked", error="KS_IMPORT")
        cli("build", ENTRY, "--out", blocked, "--env", "ci", "--locked", error="KS_IMPORT")
    assert not blocked.exists()
    assert cli("lib", "get", "--omit=local")["selected"] == [NAME]
    cli("check", ENTRY, "--env", "local", "--locked")
    assert cli("run", ENTRY, "--env", "local", "--locked")["output"] == EXPECTED
    native("plan", EXPECTED, ENTRY)

    # Exercise only the fixed KScript vectors above in a separate target project.
    # The test never dispatches generated text, a shell or a container runtime.
    target = root / "target"
    target.mkdir()
    shutil.copyfile(planner / "kscript.json", target / "kscript.json")
    shutil.copytree(PACKAGE, target / PACKAGE.name)
    (target / "job.kscript").write_text('echo "done"\n', encoding="utf-8")
    assert cli(*SELECT[1:], cwd=target)["selected"] == [NAME]
    cli("lock", "job.kscript", "--env", "local", cwd=target)
    assert cli(*LOCAL[1:], cwd=target)["output"] == "done"
    assert cli(*PRODUCTION[1:], cwd=target)["omitted"] == [NAME]
    cli("lock", "job.kscript", "--env", "prod", cwd=target)
    cli(*BUILD[1:], cwd=target)
    worker = target / "worker"
    if os.name == "nt":
        worker = worker.rename(target / "worker.exe")
    proc = subprocess.run([worker], cwd=root, env=env, capture_output=True, timeout=10)
    assert proc.returncode == 0 and proc.stdout == b"done\n", proc

    probe_file = "plans.test.kscript"

    def probe(script):
        (planner / probe_file).write_text(f'import "{NAME}" as providers\n' + script, encoding="utf-8")

    # The example above uses "environment". Lock the disposable probes once
    # with the package tests' own alias to exercise both spellings.
    probe("")
    cli("lock", probe_file, "--env", "dev")

    # On host builds, exercise the site's flag ordering and loopback-only listener.
    if cli("context")["host"]:
        from web import listening, send, verify

        web = root / "site"
        web.mkdir()
        shutil.copytree(PACKAGE.parent / "kscript-http", web / "kscript-http")
        manifest = {"schemaVersion": 1, "dependencies": {"kscript/http": {"path": "kscript-http"}}}
        (web / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
        (web / "web.kscript").write_text(
            'import "kscript/http" as http\nif not http.respond(http.receive(), 200, "ready") => throw Response "Cannot send response"\n',
            encoding="utf-8")
        cli("lock", "web.kscript", "--env", "local", cwd=web)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        args = [item.replace(":9090", f":{port}") for item in SITE]
        probe(f'echo providers.host(providers.run(providers.setup("local"), "site", "web.kscript", '
              f'port: {port}), "local")')
        assert cli("run", probe_file, "--env", "local", "--locked")["output"] == "[" + ", ".join(args) + "]"
        with listening([kscript, *args[1:]], web) as (_, address):
            assert address == ("127.0.0.1", port)
            verify(send(address, b"GET /up HTTP/1.1\r\nHost: localhost\r\n\r\n"), 200, b"ready")

    # Run the package cases in both a locked application and its standalone build.
    cases = (PACKAGE / "src" / "setup.test.kscript").read_text(encoding="utf-8")
    names = re.findall(r"^fn (test[A-Z]\w*)\(\)", cases, re.MULTILINE)
    assert names and cases.startswith('import "./index.kscript" as providers\n')
    calls = "\n".join(name + "()" for name in names)
    probe(cases.split("\n", 1)[1] + "\n" + calls + f"""
let script = providers.run(providers.setup("job"), "script", "job.kscript")
assert(providers.host(script, "local") == {json.dumps(LOCAL)})
assert(providers.host(providers.run(script, "service"), "local") == {json.dumps(LOCAL)})
let dev = providers.development("jobs/job-2.kscript", omit: ["web", "web"])
assert(dev.environment == "local" and dev.provider == "local")
assert(dev.select == ["kscript", "lib", "get", "--omit=web"])
let prod = providers.deployment("job.kscript", "{IMAGE}")
assert(prod.environment == "prod" and prod.provider == "docker")
assert(prod.select == ["kscript", "lib", "get", "--omit=dev,local,ci"])
assert(prod.build == {json.dumps(BUILD)})
assert(prod.argv == {json.dumps(DOCKER)})
assert(providers.development("job.kscript").argv == {json.dumps(LOCAL)})
let more = providers.deployment("job.kscript", "{IMAGE}", omit: ["dev", "batch"])
assert(more.select == ["kscript", "lib", "get", "--omit=dev,local,ci,batch"])
echo "ok"
""")
    assert cli("run", probe_file, "--env", "dev", "--locked")["output"] == "ok"
    native("options", "ok")

    job = 'providers.setup("shop")'
    site = f'providers.run({job}, "site")'
    invalid = {
        "block": [
            'providers { name: "bad name" }', 'providers { name: "job", health: "/up" }',
            'providers { name: "job", entry: "../job.kscript" }',
            'providers { name: "web", services: {db: "db:tag"} }',
            'providers { name: "web", require: ["TOKEN=value"] }',
        ],
        "setup": [
            f'providers.host({job}->set("entry", "../escape.kscript"), "local")',
            'providers.setup("bad name")', f'providers.host({job}, "stage")',
            f'providers.run({job}, "invalid")', f'providers.run({job}, "service", port: 1)',
            f'providers.run({job}, "site", port: 0)', f'providers.run({site}, port: 65536)',
            f'providers.run({job}, restart: "never")', f'providers.check({job}, "/")',
            f'providers.check({site}, "/up", every: 0)', f'providers.check({site}, "/up", timeout: 3601)',
            f'providers.check({site}, "/up", tries: 101)', f'providers.check({site}, "/../admin")',
            f'providers.check({site}, "//host")', f'providers.check({site}, "/up?token=value")',
            f'providers.service({job}, "worker", "{IMAGE}")', f'providers.service({job}, "db", "db:tag")',
            f'providers.service({job}, "-db", "{IMAGE}")', f'providers.without({job}, ["db;id"])',
            f'providers.env({job}, ["TOKEN=value"])', f'providers.env({job}, ["KSCRIPT_ENV"])',
            f'providers.env({job}, ["lower"])', f'providers.env({job}, ["1NUM"])',
            f'providers.env({job}, {json.dumps(["KEY" + str(i) for i in range(65)])})',
        ],
        "entry": [f"providers.development({json.dumps(path)})" for path in (
            "../job.kscript", "/job.kscript", "a//b.kscript", "job.kscript;id",
            "a\\b.kscript", "--env.kscript", "job.txt", ".kscript", "a" * 64 + ".kscript",
        )],
        "image": [f'providers.deployment("job.kscript", {json.dumps(image)})' for image in (
            "acme/worker:latest", IMAGE[:-1], IMAGE + "a", IMAGE[:-1] + "G",
            IMAGE.replace("worker", "worker:latest"), "user:secret@" + IMAGE,
            IMAGE.replace("registry.example.org", "localhost"), IMAGE.replace("acme", ".."),
            "--privileged " + IMAGE, IMAGE + "\n", IMAGE.replace("sha256", "sha1"),
        )],
        "label": [f'providers.deployment("job.kscript", "{IMAGE}", omit: {json.dumps(labels)})'
                  for labels in (["--env"], [""], ["x,y"], ["x "], ["DEV"], ["web"] * 33)],
    }
    for kind, calls in invalid.items():
        for index, call in enumerate(calls):
            probe("echo " + call)
            cli("run", probe_file, "--env", "local", "--locked", error="KS_THROW")
            if index == 0:
                native("bad-" + kind)

    for call, code in (
        ('providers { kind: "site" }', "KS_MISSING"),
        ('providers { name: "site", kind: "unknown" }', "KS_ENUM"),
        ('providers { name: "site", port: 65536 }', "KS_PORT"),
        ('providers { name: "site", require: [42] }', "KS_TYPE"),
        ('providers { name: "site", before: "id" }', "KS_LABEL"),
        ('providers { name: "site", name: "other" }', "KS_DUPLICATE"),
        ('providers.development("job.kscript", omit: [42])', "KS_TYPE"),
        ('providers.development("job.kscript", before: "id")', "KS_LABEL"),
        (f'providers.deployment("job.kscript", "{IMAGE}", env: "dev")', "KS_LABEL"),
        (f'providers.env({job}, set: {{TOKEN: "value"}})', "KS_LABEL"),
        (f'providers.run({job}, before: "id")', "KS_LABEL"),
        ('providers.checkImage("x")', "KS_PRIVATE"),
        ('hostRead("job.kscript")', "KS_CALL"),
    ):
        probe("echo " + call)
        cli("check", probe_file, "--env", "dev", "--locked", error=code)
    print("Named, local and production plans passed on VM and standalone with no grants. "
          f"Checked labels, locked target commands and {sum(map(len, invalid.values()))} "
          f"invalid inputs ({len(invalid)} also on standalone). Docker was not invoked.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
