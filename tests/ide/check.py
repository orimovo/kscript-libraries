"""Use a developer CLI and Node 18+. Supply --code for a local VS Code extension host test."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
LIB = HERE.parents[1] / "libraries" / "kscript-ide"


def package(root, env):
    vsix = root / "kscript-ide.vsix"
    second = root / "second.vsix"
    for path in (vsix, second):
        subprocess.run([sys.executable, "-B", LIB / "build.py", "--output", path],
                       check=True, env=env, timeout=30)
    assert vsix.read_bytes() == second.read_bytes()
    assert vsix.stat().st_size < 65536
    with zipfile.ZipFile(vsix) as archive:
        assert archive.testzip() is None
        archive.extractall(root)
    source = root / "extension"
    for path in source.rglob("*.json"):
        json.loads(path.read_text(encoding="utf-8"))
    return vsix


def command(root, cli, env):
    # This exercises the KScript handler independently from registration.
    root.mkdir()
    manifest = json.loads((LIB / "kscript.json").read_text(encoding="utf-8"))
    assert manifest["commands"] == {"ide": "command"}
    assert manifest["capabilities"] == []
    shutil.copyfile(LIB / manifest["exports"]["."], root / "ide.kscript")
    (root / "kscript.json").write_text('{"schemaVersion":1,"dependencies":{}}', encoding="utf-8")
    (root / "probe.kscript").write_text("""import "./ide.kscript" as ide
let request = ide.command(["install"])
assert(request.action == "installEditor")
assert(request.editor == "vscode")
for args in [[], ["install", "extra"], ["bad"], [null], [1], ["install; false"]] {
    assert(ide.command(args).error == "Use kscript ide install")
}
echo "ok"
""", encoding="utf-8")

    def run(*args):
        return subprocess.run(args, cwd=root, env=env, check=True, timeout=120, stdout=subprocess.PIPE)

    run(cli, "lock", "probe.kscript", "--env", "dev")
    assert run(cli, "probe.kscript", "--env", "dev", "--locked").stdout.strip() == b"ok"
    binary = root / ("test.exe" if os.name == "nt" else "test")
    run(cli, "build", "probe.kscript", "--out", binary, "--env", "dev", "--locked")
    assert run(binary).stdout.strip() == b"ok"


def editor(root, cli, code, vsix, env, debug):
    data, extensions = root / "user", root / "extensions"
    (data / "User").mkdir(parents=True)
    (data / "User" / "settings.json").write_text(json.dumps({
        "kscript.server.path": str(cli), "extensions.autoUpdate": False,
        "extensions.autoCheckUpdates": False, "telemetry.telemetryLevel": "off",
    }), encoding="utf-8")
    workspace = root / "workspace"
    workspace.mkdir()
    (workspace / "active file.kscript").write_text(
        'let contact: email = "Joan@Example.COM"\necho "🧭"; echo contact.doman', encoding="utf-8")
    common = ["--user-data-dir", data, "--extensions-dir", extensions]
    env = dict(env, KSCRIPT_TEST_CLI=str(cli), KSCRIPT_TEST_DEBUG="yes" if debug else "no")
    launcher = code.parent / "bin" / ("code.cmd" if os.name == "nt" else "code")
    subprocess.run([launcher, *common, "--install-extension", vsix], check=True, timeout=60, env=env)
    installed, = extensions.glob("orimovo.kscript-ide-*")
    # VS Code's integration runner uses in-memory trust storage. Only opt the
    # generated fixture in this disposable window into trusted operations.
    args = [code, *common, "--disable-workspace-trust", f"--extensionDevelopmentPath={installed}",
            f"--extensionTestsPath={HERE / 'host.js'}", "--skip-welcome", "--skip-release-notes",
            "--disable-updates", "--disable-telemetry", "--disable-gpu", workspace]
    if sys.platform == "linux" and not env.get("DISPLAY"):
        args = ["xvfb-run", "-a", *args]
    subprocess.run(args, check=True, timeout=100, env=env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("--code", type=Path, help="VS Code executable from a local test installation")
    parser.add_argument("--editor", action="store_true", help="require the 0.2.0 language server and editor features")
    parser.add_argument("--debug", action="store_true", help="also exercise a debugger-enabled CLI")
    options = parser.parse_args()
    if options.debug and not options.code:
        parser.error("--debug needs --code")
    executable = options.cli.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="kscript ide ") as folder:
        directory = Path(folder).resolve()
        environment = dict(os.environ, KSCRIPT_HOME=str(directory / "config"))
        environment.pop("KSCRIPT_ENV", None)
        environment["KSCRIPT_TEST_EDITOR"] = "yes" if options.editor else "no"
        archive = package(directory, environment)
        command(directory / "command", executable, environment)
        subprocess.run(["node", HERE / "check.js", directory, executable], check=True,
                       timeout=45, env=environment)
        if options.code:
            editor(directory, executable, options.code.resolve(), archive, environment, options.debug)
    print("KScript IDE checks passed")
