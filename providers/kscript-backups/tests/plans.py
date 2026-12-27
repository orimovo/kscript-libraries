"""Offline tests for the four add-ons. Optionally pass --compose /path/to/docker-compose for config validation."""

import argparse
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


LIBRARIES = Path(__file__).resolve().parents[2]
PROVIDERS = ("backups", "caddy", "lets-encrypt", "nginx")
FAKE = "value-must-not-be-in-plan"


def rejected(slug):
    yield 'environment.deploy("different", target)'
    yield 'environment { name: "--other", image: target.image, ' + {
        "caddy": 'domains: ["localhost"]',
        "nginx": 'port: 8888',
        "lets-encrypt": 'domains: ["example.org"], email: target.email, webroot: target.webroot, agreeTerms: true',
        "backups": 'database: "shop"',
    }[slug] + " }"
    fields = {"image": ["db:latest", "untrusted/worker@sha256:" + "a" * 64,
                        "site.example/../db@sha256:" + "1" * 64,
                        "site.example/db@sha256:" + "X" * 64]}
    if slug in ("caddy", "nginx"):
        yield "environment.config(custom)"
        yield """environment.deploy("staging", target->set("networks", ['${HOME}']))"""
        fields.update(
            memory=[0, 4097], appPort=[0, 65536], service=["worker", "--help"],
            upstream=["localhost:9000", "up\nstream", "bad$HOST", "app;exit"],
            serve=[{"docs": "/var/run/docker.sock"}, {"../../docs": "files"}, {"/": "data"},
                   {"docs": "bad:name"}, {"docs": 1}, {"/docs": "one", "docs/": "two"}],
            networks=[["bad/network"], ["one", "one"], ["$HOME"], ["a\nB"]], useImageConfig=[True])
    if slug in ("lets-encrypt", "caddy"):
        yield """environment.deploy("staging", target->set("domains", ['example.org {']))"""
        fields.update(domains=[[], [""], ["-flag"], ["bad..org"], ["bad\nheader.com"],
                               ["*.org"], ["example.org", "example.org"], ["a." + "a" * 64],
                               ["127.0.0.1"], ["a.com:80"], ["bad$HOME.org"]],
                      email=["bad", "ops@@example.org", "ops@bad.", "x\nfoo@a.org", "a..b@example.org"])
    if slug == "nginx":
        fields.update(port=[0, 80, 65536], webroot=["../root"])
    if slug == "caddy":
        fields["serve"].append({"docs": "staging_caddy-data"})
    if slug == "lets-encrypt":
        fields["domains"].append(["localhost"])
        fields["email"].append("")
        fields.update(webroot=["", "/var/www", "staging_certificates", "staging_staging-certificates"],
                      agreeTerms=[False], every=[3599, 604801])
    if slug == "backups":
        fields.update(
            kind=["sqlite", "postgres;exit"], keep=[-1, 0, 1001], every=[59, 31536001], beforeDeploy=[False],
            network=["./sock"], folder=["..", "a/b"], service=["-h", "a b", "backups"],
            user=["root", "-u", "untrusted\nuser"], database=["", "bad name", "x;echo", "host=other"],
            passwordEnv=["PATH", "LD_PRELOAD", "DOCKER_PASSWORD", "COMPOSE_PASSWORD", "A$_PASSWORD"],
            bucket=["missing-keys", "ab"], accessKeyEnv=["A_KEY"], secretKeyEnv=["B_KEY"],
            endpoint=["https://unexpected.example.org"], prefix=["folder"])
        for key, value in [("endpoint", "http://example.org"), ("endpoint", "https://a.org/path"),
                           ("endpoint", "https://user@a.org"), ("prefix", "../keys"), ("bucket", "bad/bucket"),
                           ("accessKeyEnv", "BACKUP_SECRET_KEY"), ("secretKeyEnv", "S_KEY:-leak")]:
            yield f'environment.deploy("mysql", mysql->set("{key}", "{value}"))'
    for field, values in fields.items():
        for value in values:
            yield f'environment.deploy("staging", target->set("{field}", {json.dumps(value)}))'


def check_proxy(slug, example, local, front, custom):
    initial = example["services"][slug]
    assert initial["read_only"] and initial["mem_limit"] == "128m"
    assert front["networks"]["shared-0"] == {"external": True, "name": "shop_default"}
    assert "ports" not in local["services"][slug]
    assert "configs" not in custom and "configs" not in custom["services"][slug]
    service = front["services"]["shop-front"]
    assert service["networks"] == ["default", "shared-0"] and service["mem_limit"] == "256m"
    assert front["volumes"]["assets-downloads"] == {"external": True, "name": "shop_files"}
    text = front["configs"]["proxy"]["content"].replace("$$", "$")
    config = example["configs"]["proxy"]["content"]
    if slug == "caddy":
        assert initial["ports"] == ["80:80", "443:443"]
        assert initial["volumes"] == ["caddy-data:/data", "caddy-config:/config"]
        assert example["volumes"] == {"caddy-data": {}, "caddy-config": {}}
        assert "acme-staging-v02.api.letsencrypt.org/directory" in config and "email ops@example.org" in config
        assert "example.org, www.example.org {" in text and "reverse_proxy shop-web:9000" in text
        assert "handle_path /downloads/* {" in text and "file_server browse" in text
        assert "assets-docs:/srv/docs:ro" in service["volumes"]
    else:
        assert "ports" not in initial and service["ports"] == ["80:8888"]
        assert "proxy_pass $$app;" in config and "set $$app http://worker:8080;" in config
        assert "listen 8888;" in text and "resolver 127.0.0.11" in text
        assert "location /downloads/ { autoindex on; }" in text and "disable_symlinks on;" in text
        assert "X-Forwarded-For $remote_addr;" in text and "/.well-known/acme-challenge/" in text
        assert "assets-docs:/usr/share/nginx/html/docs:ro" in service["volumes"]
        assert "challenges:/webroot:ro" in service["volumes"]
        assert not custom["services"][slug]["read_only"]


def fixture(app, spec, failure="", **overrides):
    """Run only the reviewed fixed scripts with fake tools and disposable paths."""
    tools = app / "tools"
    tools.mkdir(exist_ok=True)
    (app / "tmp").mkdir(exist_ok=True)
    for name in ["pg_dump", "mysqldump", "mariadb-dump", "certbot", "rclone", "sleep"]:
        path = tools / name
        path.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$@" > "./' + name + '.args"\n'
            + ('exit 77\n' if name == "sleep" else
               'echo "fixture dump"\nif [ "$FAIL" = "' + name + '" ]; then exit 1; fi\n'))
        path.chmod(0o700)
    compressor = tools / "gzip"
    compressor.write_text('#!/bin/sh\nif [ "$FAIL" = gzip ]; then exit 1; fi\n'
                          'if [ "$FAIL" = corrupt ] && [ "$1" = -c ]; then echo corrupt; exit 0; fi\n'
                          'exec /usr/bin/gzip "$@"\n')
    compressor.chmod(0o700)
    args = spec["entrypoint"].copy()
    assert args[:3] == ["/bin/sh", "-eu", "-c"]
    args[3] = args[3].replace("$$", "$").replace("/backups/", "./backups/").replace("/tmp/", "./tmp/")
    env = dict(spec["environment"], PATH=str(tools) + ":/usr/bin:/bin", FAIL=failure)
    return subprocess.run(args + spec["command"], cwd=app, env={**env, **overrides},
                          capture_output=True, timeout=5)


def check_certificates(app, staging, production):
    spec = staging["services"]["certbot"]
    once = production["services"]["certbot"]
    assert spec["environment"] == {"EVERY": "86400"}
    assert spec["volumes"] == ["staging-certificates:/etc/letsencrypt", "challenges:/webroot"]
    assert staging["volumes"]["challenges"] == {"external": True, "name": "site-challenges"}
    assert "https://acme-staging-v02.api.letsencrypt.org/directory" in spec["command"]
    assert "https://acme-v02.api.letsencrypt.org/directory" in once["command"]
    assert once["entrypoint"] == ["certbot"] and "certificates:/etc/letsencrypt" in once["volumes"]
    assert once["command"][-4:] == ["--domain", "example.org", "--domain", "www.example.org"]
    assert "--keep-until-expiring" in spec["command"] and "--agree-tos" in spec["command"]
    if os.name == "posix":
        assert fixture(app, spec).returncode == 77 and (app / "tmp/issued").exists()
        assert (app / "certbot.args").read_text().splitlines() == spec["command"]
        assert fixture(app, spec, "certbot").returncode == 77 and not (app / "tmp/issued").exists()


def check_backups(app, example, mysql, maria, aws):
    once, schedule, later, copy = [doc["services"]["backups"] for doc in [example, mysql, maria, aws]]
    assert once["volumes"] == ["dumps:/backups"] and example["volumes"] == {"dumps": {}}
    assert once["command"] == ["pg_dump", "--clean", "--if-exists", "--no-owner", "--no-password",
                              "-h", "postgres", "-U", "app", "-d", "shop"]
    assert once["environment"]["PGPASSWORD"] == "$" + "{POSTGRES_PASSWORD:?required}"
    assert "healthcheck" not in once and "healthcheck" in schedule
    assert schedule["command"][0] == "mysqldump" and schedule["command"][-5:] == [
        "-h", "shop-db", "-u", "backup", "orders"]
    assert mysql["networks"]["default"] == {"external": True, "name": "shop_default"}
    env = schedule["environment"]
    assert env["EVERY"] == "21600" and env["KEEP"] == "3" and env["DESTINATION"] == "backup:shop-backups/shop/nightly"
    assert env["MYSQL_PWD"] == "$" + "{SHOP_PASSWORD:?required}"
    assert env["RCLONE_CONFIG_BACKUP_PROVIDER"] == "Other"
    assert env["RCLONE_CONFIG_BACKUP_ENDPOINT"] == "https://storage.example.org"
    assert copy["environment"]["RCLONE_CONFIG_BACKUP_PROVIDER"] == "AWS"
    assert later["command"][0] == "mariadb-dump" and later["environment"]["BEFORE_DEPLOY"] == "no"
    if os.name == "posix":
        assert fixture(app, once).returncode == 0
        folder = app / "backups/backups"
        saved, = folder.iterdir()
        assert gzip.decompress(saved.read_bytes()) == b"fixture dump\n"
        assert saved.stat().st_mode & 0o077 == 0
        for failure in ("pg_dump", "gzip", "corrupt"):
            assert fixture(app, once, failure).returncode != 0 and list(folder.iterdir()) == [saved]
        other = folder / "20000101-000000-other-shop-a.sql.gz"
        other.touch()
        oldest = folder / "20000101-000000-shop-scheduled-b.sql.gz"
        oldest.touch()
        assert fixture(app, once, KEEP="1").returncode == 0
        assert other.exists() and not oldest.exists() and len(list(folder.glob("????????-??????-shop-*.gz"))) == 1
        assert fixture(app, copy, "rclone").returncode != 0 and (app / "rclone.args").exists()
        assert fixture(app, schedule).returncode == 77 and (app / "tmp/ready").exists()
        assert "backup:shop-backups/shop/nightly" in (app / "rclone.args").read_text().splitlines()
        assert fixture(app, schedule, "mysqldump").returncode == 77 and not (app / "tmp/ready").exists()
        assert fixture(app, later).returncode == 77 and not (app / "mariadb-dump.args").exists()


def exercise(cli, root, slug, compose):
    app = root / slug
    package = app / ("kscript-" + slug)
    shutil.copytree(LIBRARIES / package.name, package)
    deps = {"kscript/" + slug: {"path": package.name, "labels": ["dev", "ci"]}}
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}), encoding="utf-8")
    entry = app / "main.test.kscript"
    readme = (package / "README.md").read_text(encoding="utf-8")
    snippet = readme.split("```kscript\n", 1)[1].split("\n```", 1)[0]
    env = dict(os.environ, KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="ci", POSTGRES_PASSWORD=FAKE)

    def invoke(command, *args, error=None):
        flags = [] if command == "lock" else ["--locked"]
        result = subprocess.run([cli, command, entry.name, *args, "--env", "ci", *flags], cwd=app,
                                env=env, capture_output=True, timeout=120)
        assert (result.returncode == 0) == (error is None), (slug, result, entry.read_text())
        payload = json.loads(result.stdout)
        if error:
            assert payload["diagnostics"][0]["code"] == error, (payload, entry.read_text())
        else:
            return payload["result"]

    def standalone(name, expected=None):
        binary = app / (name + ".exe" if os.name == "nt" else name)
        invoke("build", "--out", binary)
        proc = subprocess.run([binary], cwd=app, env=env, capture_output=True, timeout=30)
        if expected is None:
            assert proc.returncode and b"KS_THROW" in proc.stderr, proc
        else:
            assert not proc.returncode and proc.stdout.decode().rstrip("\r\n") == expected, proc

    entry.write_text(snippet + "\n", encoding="utf-8")
    invoke("lock")
    assert not invoke("tree", "--why", "kscript/" + slug)["effectiveGrants"]
    invoke("check")
    assert invoke("run")["output"] == ""
    required = ["POSTGRES_PASSWORD"] if slug == "backups" else []
    action = ["run", "--rm", "--no-deps", "-T", "backups"] if slug == "backups" else [
        "up", "--detach", "--no-build", "--wait"]
    args = ["compose", "--project-name", "staging", "--file", "-", *action]
    cases = (package / "tests/plans.test.kscript").read_text(encoding="utf-8")
    source = snippet + f'''
let result = environment.deploy("staging", target)
assert(result->keys()->sortBy(fn(key) => key) == ["args", "input", "program", "required"])
assert(result.args == {json.dumps(args)})
assert(result.required == {json.dumps(required)})
echo result.input
''' + cases
    entry.write_text(source, encoding="utf-8")
    invoke("check")
    output = invoke("run")["output"]
    assert FAKE not in output
    standalone("accepted", output)
    docs = [json.loads(line) for line in output.splitlines()]
    for doc in docs:
        service, = doc["services"].values()
        assert service["pull_policy"] == "never" and service["security_opt"] == ["no-new-privileges:true"]
        assert service["image"].endswith("@sha256:" + "a" * 64)
        if compose:
            command = [compose, "--file", "-", "config", "--quiet"]
            variables = dict(PATH=os.environ["PATH"], HOME=str(app), POSTGRES_PASSWORD=FAKE,
                             MARIADB_PASSWORD=FAKE, SHOP_PASSWORD=FAKE, BACKUP_ACCESS_KEY=FAKE, BACKUP_SECRET_KEY=FAKE)
            config = subprocess.run(command, input=json.dumps(doc).encode(), cwd=app, env=variables,
                                    capture_output=True, timeout=30)
            assert config.returncode == 0, config
            if slug == "backups":
                missing = subprocess.run(command, input=json.dumps(doc).encode(), cwd=app, env={},
                                         capture_output=True, timeout=30)
                assert missing.returncode and b"required" in missing.stderr, missing
    if slug == "backups":
        check_backups(app, *docs)
    elif slug == "lets-encrypt":
        check_certificates(app, *docs)
    else:
        check_proxy(slug, *docs)
    bad = list(rejected(slug))
    for index, expression in enumerate(bad):
        entry.write_text(snippet + "\n" + cases + "\necho " + expression + "\n", encoding="utf-8")
        code = "KS_THROW"
        if any(f'target->set("{field}",' in expression for field in ("memory", "keep", "every", "port")):
            code = "KS_REFINEMENT"
        if 'target->set("appPort",' in expression:
            code = "KS_PORT"
        if 'target->set("kind",' in expression:
            code = "KS_ENUM"
        invoke("run", error=code)
        if index == 0:
            standalone("mismatch")
    # An undeclared key is rejected by 0.7.0 and dropped by later compilers; it must never reach the plan.
    entry.write_text(snippet + "\n" + cases + '''
let kept = environment.deploy("staging", target)
let extra = environment.deploy("staging", target->set("command", "other")) catch Deployment => kept
assert(extra == kept)
echo "dropped"
''', encoding="utf-8")
    assert invoke("run")["output"].splitlines()[-1] == "dropped"
    static = [('environment.deploy("staging", {})', "KS_FIELD"), ('hostProcess(["docker"])', "KS_CALL"),
              ('environment.deploy(1, target)', "KS_TYPE"),
              ('environment { name: "staging", image: target.image, password: "literal" }', "KS_LABEL")]
    for expression, code in static:
        entry.write_text(snippet + "\necho " + expression + "\n", encoding="utf-8")
        invoke("check", error=code)
    return len(bad) + len(static)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("--compose", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        count = sum(exercise(args.kscript.resolve(strict=True), Path(temp).resolve(), slug,
                             args.compose.resolve(strict=True) if args.compose else None) for slug in PROVIDERS)
    print(f"Checked {len(PROVIDERS)} independent add-ons on locked VM and standalone. Rejected {count} invalid cases.")
    if os.name == "posix":
        print("Checked renewal and dump failures, retention, copy and scheduling with disposable fixtures.")
    if args.compose:
        print("Compose config accepted valid documents and rejected missing credential references.")
