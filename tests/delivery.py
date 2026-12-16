"""Exercise deployment, recovery, health and native dialogs with disposable local providers."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading


TESTS = Path(__file__).resolve().parent
LIBRARIES = TESTS.parent / "libraries"
SUFFIX = ".exe" if os.name == "nt" else ""


class Health(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.paths.append(self.path)
        status, body = self.server.reply
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def source(name):
    suffix = ".kscript" if name == "environments" else ".test.kscript"
    return (TESTS / f"delivery-{name}{suffix}").read_text(encoding="utf-8")


def check(kscript, provider, root, http, x11):
    # Install the checkout's exact sources using an isolated developer CLI.
    binary = shutil.copy2(kscript, root / ("kscript" + SUFFIX))
    service = Path(shutil.copy2(provider, root / provider.name))
    config = root / "kscript-services.json"
    packages = ["docker", "providers", "release", "http", "service", "client", "desktop"]
    files = {}
    for package in packages:
        folder = LIBRARIES.parent / "providers" if package == "docker" else LIBRARIES
        path = folder / ("kscript-" + package)
        for file in [path / "kscript.json", *path.glob("src/*.kscript")]:
            files[file.relative_to(folder).as_posix()] = file.read_bytes().decode("utf-8")
    (root / "kscript-libraries-v1.json").write_text(
        json.dumps({"schemaVersion": 1, "files": files}), encoding="utf-8")
    env = dict(os.environ, KSCRIPT_ENV="ci", KSCRIPT_HOME=str(root / "home"),
               NEVER_PASS="private", APP_KEY="fixture secret")

    def run(*args, error=None, profile="ci", cwd=None):
        p = subprocess.run(args, cwd=cwd or app, env=dict(env, KSCRIPT_ENV=profile),
                           capture_output=True, timeout=120)
        assert b"fixture secret" not in p.stdout + p.stderr
        assert (p.returncode == 0) == (error is None), p
        if error:
            assert error.encode() in p.stdout + p.stderr, p
        return p.stdout.decode("utf-8").strip()

    def cli(*args, error=None, profile="ci", cwd=None):
        result = run(binary, *args, error=error, profile=profile, cwd=cwd)
        if not error:
            return json.loads(result)["result"]

    def install(names):
        for name in names:
            info = json.loads(files[f"kscript-{name}/kscript.json"])
            cli("lib", "add", info["name"] + "@" + info["version"])

    def grant(package):
        manifest = app / "kscript.json"
        data = json.loads(manifest.read_bytes())
        data["dependencies"]["kscript/" + package]["service"] = True
        manifest.write_text(json.dumps(data), encoding="utf-8")
        cli("lib", "get")

    def programs(profile):
        cli("lock", "main.test.kscript", profile=profile)
        cli("check", "main.test.kscript", "--locked", profile=profile)
        exe = app / ("main" + SUFFIX)
        cli("build", "main.test.kscript", "--out", exe, "--env", profile, "--locked", profile=profile)
        cli("run", "main.test.kscript", "--locked", error="KS_GRANT", profile=profile)
        run(exe, error="KS_GRANT", profile=profile)
        return (lambda: cli("run", "main.test.kscript", "--service", service, "--locked", profile=profile)["output"],
                lambda: run(exe, "--service", service, profile=profile))

    def drift(package, entry):
        part = app / "libraries" / ("kscript-" + package) / "src/types.kscript"
        original = part.read_bytes()
        part.write_bytes(original + b"\n// modified\n")
        cli("check", entry.name, "--locked", error="KS_LOCK_DRIFT")
        part.write_bytes(original)

    def configure(**settings):
        config.write_text(json.dumps(settings), encoding="utf-8")
        config.chmod(0o600)

    app = root / "planner"
    app.mkdir()
    install(packages[:3])
    entry = app / "environments.kscript"
    site = source("environments").replace("8081", str(http.server_port))
    entry.write_text(site, encoding="utf-8")
    docker = root / ("docker" + SUFFIX)
    run("rustc", TESTS / "delivery-fixture.rs", "-o", docker)
    args = ["--env", "stage", "--exec", docker, "--pass-env", "APP_KEY"]
    cli("rollback", *args, error="KS_LOCK_MISSING")
    cli("rollback", "--env", "../stage", error="KS_COMMAND_USAGE")
    cli("rollback", "--env", "stage", profile="prod", error="KS_TOOL_ENVIRONMENT")
    cli("check", entry.name, profile="prod", error="KS_IMPORT")
    for old, new, code in [
            ('"a"->repeat(64)', '"b"->repeat(64)', "KS_THROW"),
            ('"a"->repeat(64)', '"+"->repeat(64)', "KS_THROW"),
            ('repo + "a"', '"registry.example.org/other/site@sha256:" + "a"', "KS_THROW"),
            ('"build-1"', '"build-2"', "KS_THROW"),
            ('"build-1"', '"  "', "KS_THROW"),
            ('"site", "web.kscript"', '"script", "web.kscript"', "KS_THROW"),
            ('attempts: 2', 'attempts: 11', "KS_REFINEMENT"),
            ('setup(name)', 'setup("wrong")', "KS_THROW"),
            ('setup(name)', 'setup("stage;id")', "KS_THROW")]:
        assert old in site
        entry.write_text(site.replace(old, new), encoding="utf-8")
        cli("rollback", "--env", "stage", "--plan", error=code)
    entry.write_text(site, encoding="utf-8")
    cli("lock", entry.name)
    drift("release", entry)
    cli("rollback", "--env", "stage", "--exec", docker, error="KS_GRANT")
    received = root / "received.json"
    assert not received.exists()

    def apply(command, digest):
        plan = cli(command, "--env", "stage", "--plan", cwd=planner)
        assert plan["required"] == ["APP_KEY"] and plan["program"] == "docker"
        assert cli(command, *args, cwd=planner) == {"program": "docker", "code": 0}
        assert received.read_text(encoding="utf-8") == plan["input"]
        worker = json.loads(plan["input"])["services"]["worker"]
        assert worker["image"] == "registry.example.org/team/site@sha256:" + digest * 64
        assert worker["environment"]["APP_KEY"] == "${APP_KEY:?required}"

    planner = app
    app = root / "probe"
    app.mkdir()
    install(packages[:6])
    (app / entry.name).write_text(site, encoding="utf-8")
    (app / "main.test.kscript").write_text(source("probe"), encoding="utf-8")
    cli("lock", "main.test.kscript", error="KS_GRANT")
    grant("client")
    configure(origins=[f"http://127.0.0.1:{http.server_port}"])
    for probe in programs("ci"):
        apply("deploy", "b")
        http.reply = (200, b"build-2")
        assert probe() == "promoted\nfailed"
        http.reply = (503, b"build-2")
        assert probe() == "rollback\nfailed"
        apply("rollback", "a")
        http.reply = (200, b"build-1")
        assert probe() == "rollback\nrestored"
    assert http.paths == ["/health"] * 6
    app = planner
    (root / "fail").touch()
    cli("rollback", *args, error="KS_COMMAND_EXIT")
    cli("lib", "get", "--omit=dev")
    cli("check", entry.name, error="KS_IMPORT")
    print("Deployment and rollback commands passed with an isolated executable and six loopback probes.")

    app = root / "desktop"
    app.mkdir()
    install(["service", "desktop"])
    entry = app / "main.test.kscript"
    marker = root / "injected"
    example = source("desktop").replace("touch FILE", "touch " + marker.as_posix())
    entry.write_text(example, encoding="utf-8")
    cli("lock", entry.name, error="KS_GRANT")
    grant("desktop")
    cli("lock", entry.name)
    drift("desktop", entry)
    entry.write_text(example.replace("seconds: 1", "seconds: 5"), encoding="utf-8")
    cli("check", entry.name, "--locked", error="KS_REFINEMENT")
    entry.write_text('import "kscript/desktop" as desktop\n'
                     'assert(desktop.alert("T", "M") == desktop.Answer.denied)\n', encoding="utf-8")
    configure()
    cli("run", entry.name, "--service", service, "--locked")
    if x11:
        configure(desktop=dict(backend="x11", display=os.environ["DISPLAY"],
                               xauthority=os.environ["XAUTHORITY"]))
    else:
        # Remote displays fail closed before any subprocess is launched.
        configure(desktop=dict(backend="x11", display="remote:0", xauthority="/dev/null"))
        example = example.replace("Answer.timeout", "Answer.unavailable")
    entry.write_text(example, encoding="utf-8")
    for show in programs("prod"):
        assert show() == "desktop passed" and not marker.exists()
    print("Desktop grants, limits and literal message data passed on locked VM and standalone."
          + (" Ran X11 dialogs under Xvfb." if x11 else " Native rendering skipped. Use --x11 on Linux."))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("service", type=Path)
    parser.add_argument("--x11", action="store_true", help="exercise Linux xmessage under a private Xvfb")
    parser.add_argument("--under-xvfb", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.x11:
        raise SystemExit(subprocess.call(["xvfb-run", "-a", sys.executable, "-B", __file__,
                                         options.kscript, options.service, "--under-xvfb"]))
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Health) as server:
        server.paths = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            check(options.kscript.resolve(strict=True), options.service.resolve(strict=True),
                  Path(tmp).resolve(), server, options.under_xvfb)
        finally:
            server.shutdown()
            thread.join()
