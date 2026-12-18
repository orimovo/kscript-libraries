"""Plans, refused settings, grants and a real rsync run against a stand-in ssh.
No host, key or secret is real."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
NAMES = ["DROPLET_HOST", "DROPLET_KNOWN_HOSTS", "DROPLET_SSH_KEY", "SITE_ROOT"]
VALUES = {"DROPLET_HOST": "needle-host.example.org", "DROPLET_KNOWN_HOSTS": "needle-known-hosts",
          "DROPLET_SSH_KEY": "needle-private-key", "SITE_ROOT": "/needle-root"}


def check(binary, root):
    app = root / "app"
    app.mkdir()
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    source = readme.split("```kscript\n", 1)[1].split("\n```", 1)[0]
    block = source.split("let target = ", 1)[1].split("\nlet plan", 1)[0].replace("target/site", "site")
    (app / "environments.kscript").write_text(f'import "kscript/static-site" as environment\n{block}\n')
    base = {k: v for k, v in os.environ.items() if not k.startswith("KSCRIPT_") or k == "KSCRIPT_CATALOG"}
    env = {**base, "KSCRIPT_ENV": "ci", "KSCRIPT_HOME": str(root / "config")}
    secret = {**env, **VALUES}

    def cli(*args, error=None, variables=secret):
        proc = subprocess.run([binary, *args], cwd=app, env=variables, timeout=120, capture_output=True)
        out = proc.stdout + proc.stderr
        assert not any(v.encode() in out for v in VALUES.values()), out
        assert (proc.returncode == 0) == (error is None), proc
        doc = json.loads(proc.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, doc
        else:
            return doc["result"]

    cli("lib", "add", "kscript/static-site")
    cli("deploy", "--lock")
    plan = cli("deploy", "--env", "staging", "--plan")
    args = plan["args"]
    assert plan["program"] == "rsync" and plan["input"] == "" and plan["required"] == []
    assert sorted(plan["values"]) == NAMES
    assert args[-2:] == ["${folder:SITE_ROOT}/site/", "ubuntu@${host:DROPLET_HOST}:/opt/example/site/"]
    assert plan["files"] == ["${folder:SITE_ROOT}/site/index.html"]
    rsh = next(a for a in args if a.startswith("--rsh="))
    assert "StrictHostKeyChecking=yes" in rsh and "StrictHostKeyChecking=no" not in rsh
    assert "--max-delete=2000" in args and "--links" not in args and "--archive" not in args

    # Settings that would widen deletion, inject an option or climb out are refused.
    refused = [
        'folder: "/"', 'folder: "/opt"', 'folder: "/opt/site"', 'folder: "/opt/a/.."', 'folder: "opt/a/b"',
        'folder: "/opt/a/b c"', 'source: ".."', 'source: "../site"', 'source: "/etc"', 'rootVar: "DEPLOY_HOST"', 'source: "a/../b"',
        'source: "-e"', 'source: ""', 'source: "a b"', 'user: "root"', 'user: "-l"', 'keyVar: "lower"',
        'keyVar: "A}B"', 'keyVar: "DEPLOY_HOST"', 'name: "../x"', 'maxDelete: -1', 'maxDelete: 0', 'port: 0',
    ]
    for bad in refused:
        fields = {"name": '"staging"', "source": '"site"', "folder": '"/opt/example/site"'}
        key, value = bad.split(": ", 1)
        fields[key] = value
        body = ", ".join(f"{k}: {v}" for k, v in fields.items())
        (app / "bad.kscript").write_text(
            f'import "kscript/static-site" as environment\nlet t = environment {{ {body} }}\necho t.name\n')
        proc = subprocess.run([binary, "run", "bad.kscript", "--env", "ci"], cwd=app, env=env,
                              capture_output=True, timeout=120)
        assert proc.returncode != 0, bad
    (app / "bad.kscript").unlink()

    # A stand-in named rsync records what the host passes after expanding the values.
    mock = root / "rsync"
    mock.write_text(f"""#!{sys.executable} -I
import json, sys
from pathlib import Path
args = sys.argv[1:]
rsh = next(a for a in args if a.startswith("--rsh="))
files = [part.split("=", 1)[1].split('"', 1)[0] for part in rsh.split('"') if part.startswith(("IdentityFile=", "UserKnownHostsFile="))]
Path("received.json").write_text(json.dumps([args, files, [Path(f).read_text() for f in files]]))
""")
    mock.chmod(0o700)
    grants = [arg for key in NAMES for arg in ("--pass-env", key)]
    execute = ["deploy", "--env", "staging", "--exec", str(mock)]
    cli(*execute, error="KS_GRANT")
    cli(*execute, *grants[:-2], error="KS_GRANT")
    cli(*execute, *grants, "--pass-env", "EXTRA", error="KS_GRANT", variables={**secret, "EXTRA": "x"})
    for key in NAMES:
        cli(*execute, *grants, error="KS_ENV_MISSING", variables={**secret, key: ""})
    cli(*execute, *grants, error="KS_GRANT", variables={**secret, "DROPLET_HOST": "a\nb"})
    cli(*execute, *grants, error="KS_GRANT", variables={**secret, "SITE_ROOT": "-x"})
    secret["SITE_ROOT"] = VALUES["SITE_ROOT"]
    for key, value in (("DROPLET_HOST", "h:;touch x;#"), ("DROPLET_HOST", "a/b"), ("DROPLET_HOST", "root@h"),
                       ("SITE_ROOT", ".."), ("SITE_ROOT", "/"), ("SITE_ROOT", "/a/..")):
        cli(*execute, *grants, error="KS_GRANT", variables={**secret, key: value})
    # An incomplete build stops before rsync starts, so nothing remote is deleted.
    built = {**secret, "SITE_ROOT": str(app)}
    page = app / "site/index.html"
    page.parent.mkdir()
    cli(*execute, *grants, error="KS_IO", variables=built)
    page.write_text("")
    cli(*execute, *grants, error="KS_IO", variables=built)
    page.unlink()
    page.mkdir()
    cli(*execute, *grants, error="KS_IO", variables=built)
    page.rmdir()
    if os.name != "nt":
        page.symlink_to("/etc/hosts")
        cli(*execute, *grants, error="KS_IO", variables=built)
        page.unlink()
    page.write_text("built")
    assert not (root / "received.json").exists()
    secret["SITE_ROOT"] = str(app)
    assert cli(*execute, *grants)["code"] == 0
    sent, files, contents = json.loads((root / "received.json").read_text())
    assert sent[-2] == f"{app}/site/"
    assert sent[-1] == "ubuntu@needle-host.example.org:/opt/example/site/"
    assert contents == ["needle-private-key\n", "needle-known-hosts\n"]
    assert not any(Path(f).exists() for f in files), "key files must be removed"

    # The reviewed arguments with a real rsync. The stand-in ssh runs the far side locally.
    real = shutil.which("rsync")
    if real is None or os.name == "nt":
        print("static-site passed plans, refusals and grants. No rsync here, so no transfer ran.")
        return
    site, remote = app / "site", root / "remote"
    site.mkdir(exist_ok=True)
    remote.mkdir()
    (site / "index.html").write_text("new")
    (site / "link").symlink_to("/etc/hosts")
    (site / ".env").write_text("private")
    (remote / ".well-known").mkdir()
    (remote / "stale.html").write_text("old")
    fake = root / "fake-ssh"
    fake.write_text(f"""#!{sys.executable} -I
import os, sys
host = next(i for i, a in enumerate(sys.argv) if a.endswith("needle-host.example.org"))
args = sys.argv[host + 1:]
args = [a.replace("/opt/example/site/", {str(remote) + '/'!r}) for a in args]
os.execv({real!r}, [{real!r}, *args[1:]])
""")
    fake.chmod(0o700)
    run = [a.replace("/usr/bin/ssh", str(fake)).replace("${host:DROPLET_HOST}", VALUES["DROPLET_HOST"]).replace("${folder:SITE_ROOT}", str(app))
           for a in args]
    done = subprocess.run([real, *run], cwd="/", env={}, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in remote.iterdir()) == [".well-known", "index.html"], "uploads, deletes stale files, keeps and skips dotfiles and links"
    # A missing source deletes nothing.
    shutil.rmtree(site)
    done = subprocess.run([real, *run], cwd="/", env={}, capture_output=True, timeout=60)
    assert done.returncode != 0 and (remote / "index.html").exists()
    print(f"static-site passed plans, {len(refused)} refused settings, grants and a local rsync transfer.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    options = parser.parse_args()
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    with tempfile.TemporaryDirectory() as tmp:
        check(options.kscript.resolve(strict=True), Path(tmp).resolve())
