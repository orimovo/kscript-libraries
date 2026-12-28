"""Use a developer CLI and Node 18+. Supply --code for a local VS Code extension host test."""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
LIB = HERE.parents[1] / "libraries" / "kscript-ide"


def package(root, env, cli):
    subprocess.run([sys.executable, "-B", LIB / "generate.py", cli, "--check"],
                   check=True, env=env, timeout=45)
    vsix = root / "kscript-ide.vsix"
    second = root / "second.vsix"
    for path in (vsix, second):
        subprocess.run([sys.executable, "-B", LIB / "build.py", "--output", path],
                       check=True, env=env, timeout=30)
    assert vsix.read_bytes() == second.read_bytes()
    assert vsix.stat().st_size < 131072
    with zipfile.ZipFile(vsix) as archive:
        assert archive.testzip() is None
        archive.extractall(root)
    source = root / "extension"
    for path in source.rglob("*.json"):
        json.loads(path.read_text(encoding="utf-8"))
    metadata = json.loads((source / "package.json").read_text(encoding="utf-8"))
    icon = (source / metadata["icon"]).read_bytes()
    assert icon[:8] == bytes.fromhex("89504e470d0a1a0a")
    assert int.from_bytes(icon[16:20], "big") >= 128
    assert icon == (LIB / "vscode/icon.png").read_bytes()
    for item in metadata["contributes"]["snippets"] + metadata["contributes"]["grammars"]:
        assert (source / item["path"]).is_file()
    for name in metadata["contributes"]["languages"][0]["icon"].values():
        assert (source / name).is_file()
    assert (source / metadata["contributes"]["viewsContainers"]["activitybar"][0]["icon"]).is_file()
    fixtures = root / "snippet-project"
    fixtures.mkdir()
    (fixtures / "pricing.kscript").write_text("export fn rate(): int => 4", encoding="utf-8")
    shutil.copytree(LIB.parent / "kscript-html", fixtures / "kscript-html")
    (fixtures / "kscript.json").write_text(json.dumps({
        "schemaVersion": 1, "dependencies": {"kscript/html": {"path": "kscript-html"}}
    }), encoding="utf-8")
    snippets = json.loads((source / "snippets.json").read_text(encoding="utf-8"))
    assert all("assert(" not in line for item in snippets.values() for line in item["body"])
    tests = json.loads((source / "tests.json").read_text(encoding="utf-8"))
    assert [item["prefix"] for item in tests.values()] == ["test"]
    for item in [*snippets.values(), *tests.values()]:
        probe = "probe.test.kscript" if item["prefix"] == "test" else "probe.kscript"
        code = re.sub(r"\$\{\d+:([^}]*)\}", r"\1", "\n".join(item["body"]))
        if item["prefix"] == "return":
            code = "fn identity(value: int): int { " + code + " }"
        if item["prefix"] == "html":
            code = 'import "kscript/html" as html\n' + code
        (fixtures / probe).write_text(code + "\n", encoding="utf-8")
        subprocess.run([cli, "check", probe], cwd=fixtures, check=True,
                       stdout=subprocess.PIPE, timeout=10, env=env)
    return vsix


def command(root, cli, env):
    # This exercises the KScript handler independently from registration.
    root.mkdir()
    manifest = json.loads((LIB / "kscript.json").read_text(encoding="utf-8"))
    assert manifest["commands"] == {"ide": "command"}
    assert manifest["capabilities"] == []
    shutil.copyfile(LIB / manifest["exports"]["."], root / "ide.kscript")
    (root / "kscript.json").write_text('{"schemaVersion":1,"dependencies":{}}', encoding="utf-8")
    (root / "probe.test.kscript").write_text("""import "./ide.kscript" as ide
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

    run(cli, "lock", "probe.test.kscript", "--env", "dev")
    assert run(cli, "probe.test.kscript", "--env", "dev", "--locked").stdout.strip() == b"ok"
    binary = root / ("test.exe" if os.name == "nt" else "test")
    run(cli, "build", "probe.test.kscript", "--out", binary, "--env", "dev", "--locked")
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
    if sys.platform == "darwin":
        launcher = code.parent.parent / "Resources/app/bin/code"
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
    parser.add_argument("--editor", action="store_true", help="require editor features and a CLI supporting project navigation")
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
        archive = package(directory, environment, executable)
        command(directory / "command", executable, environment)
        subprocess.run(["node", HERE / "check.js", directory, executable], check=True,
                       timeout=45, env=environment)
        subprocess.run(["node", HERE / "fences.js", directory / "extension"], check=True, timeout=30, env=environment)
        subprocess.run(["node", HERE / "idecommands.js", directory, executable], check=True,
                       timeout=60, env=environment)
        if options.code:
            editor(directory, executable, options.code.resolve(), archive, environment, options.debug)
    print("KScript IDE checks passed")
