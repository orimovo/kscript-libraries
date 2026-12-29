"""What `kscript make app` writes, for every set of choices.

Run `python3 -B tests/new_projects.py KSCRIPT SERVICES [postgresql://USER@127.0.0.1:PORT/NAME]`.
Each project must compile, read as the formatter writes it, and pass its own
tests, also after more was added. Projects then answer requests on the VM and
as built programs. PostgreSQL needs the third argument, or `initdb` on this
machine. Needs no network and no account.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import itertools
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import newer

SUFFIX = ".exe" if os.name == "nt" else ""
WINDOWS = os.name == "nt"
DATABASES = ["sqlite", "postgres", "none"]
tried = Counter()
COUNTING = threading.Lock()


def count(what, more=1):
    with COUNTING:
        tried[what] += more


class Install:
    """A folder with kscript and everything that a release puts beside it."""

    def __init__(self, cli, provider, work):
        self.work = work
        self.bin = work / "bin"
        self.bin.mkdir(mode=0o700)
        self.cli = Path(shutil.copy2(cli, self.bin / f"kscript{SUFFIX}"))
        formatter = Path(cli).with_name(f"kscript-fmt{SUFFIX}")
        if formatter.is_file():
            shutil.copy2(formatter, self.bin)
        self.provider = Path(shutil.copy2(provider, self.bin / f"kscript-services{SUFFIX}"))
        catalogue = self.bin / "kscript-libraries-v1.json"
        newer.catalogue(catalogue)
        system = {"Darwin": "macos", "Linux": "linux", "Windows": "windows"}[platform.system()]
        cpu = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}[platform.machine().lower()]
        sums = {
            catalogue.name: sha256(catalogue.read_bytes()).hexdigest(),
            f"kscript-services-{system}-{cpu}{SUFFIX}": sha256(self.provider.read_bytes()).hexdigest(),
        }
        index = {"schemaVersion": 1, "registry": "orimovo/kscript-libraries", "channel": "prerelease",
                 "tag": "catalog/1.1", "sha256": sums}
        (self.bin / "kscript-registry-v1.json").write_text(json.dumps(index), encoding="utf-8")
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("KSCRIPT_ENV", "KSCRIPT_CATALOG", "KSCRIPT_TEST_POSTGRES", "DATABASE_URL")}
        self.env |= {"KSCRIPT_HOME": str(work / "home")}

    def run(self, *args, cwd=None, status=0, env=None):
        # The released compiler has no sign-in in `make app`, so no flag to leave it out.
        if args[:2] == ("make", "app") and "--no-auth" in args and not self.signs_in():
            args = tuple(word for word in args if word != "--no-auth")
        done = subprocess.run([self.cli, *args, "--json"], cwd=cwd or self.work, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=600, env=self.env | (env or {}))
        assert (done.returncode == 0) == (status == 0), (args, done.stdout[-3000:], done.stderr[-2000:])
        data = json.loads(done.stdout)
        return data["result"] if status == 0 else data["diagnostics"][0]


    def signs_in(self):
        if not hasattr(self, "_signs_in"):
            probe = [self.cli, "make", "app", "probe", "--api", "--no-auth", "--dry-run", "--json"]
            found = subprocess.run(probe, cwd=self.work, capture_output=True, stdin=subprocess.DEVNULL, timeout=600, env=self.env)
            self._signs_in = found.returncode == 0
        return self._signs_in


class Project:
    def __init__(self, install, name, *choices):
        self.install, self.root = install, install.work / name
        shown = install.run("make", "app", name, *choices, "--dry-run")
        assert not self.root.exists()
        self.made = install.run("make", "app", name, *choices)
        assert shown["files"] == self.made["files"] and shown["next"] == self.made["next"], shown
        assert not any(word in json.dumps(shown) for word in self.secrets()), "a preview shows a secret"

    def run(self, *args, **more):
        return self.install.run(*args, cwd=self.root, **more)

    def secrets(self):
        values = self.root / ".env"
        if not values.exists():
            return []
        assert WINDOWS or values.stat().st_mode & 0o777 == 0o600
        return re.findall(r"DATABASE_PASSWORD=(.+)", values.read_text(encoding="utf-8"))

    def sources(self):
        found = [path for path in self.root.rglob("*.kscript") if "libraries" not in path.relative_to(self.root).parts]
        return [str(path.relative_to(self.root)) for path in found]

    def check(self, service):
        """Compiles with the locks as they are, reads well, and passes its tests."""
        self.run("check", "main.kscript", "--locked")
        for file in self.sources():
            shown = self.run("fmt", file, "--env", "dev")["formatted"]
            text = (self.root / file).read_text(encoding="utf-8")
            assert shown == text, (file, shown, text)
        result = self.run("test", *(["--service", "local"] if service else []), "--locked")
        assert result["failed"] == 0 and result["passed"] > 0, result
        return result["passed"]


def choice(kind, database, cache, port):
    words = [f"--{kind}"]
    # The default is tried without its flag.
    words += [] if database == "sqlite" else ["--database", database]
    words += ["--cache"] if cache else []
    words += ["--port", str(port)] if port else []
    return words


def matrix(install, quick, share=0, of=1):
    """Every set of choices, and then the commands that a person types next."""
    sets = list(itertools.product(["api", "fullstack"], DATABASES, [False, True], [None, 8123]))
    if quick:
        sets = [("fullstack", "sqlite", True, None), ("fullstack", "none", False, 8123)]

    def one(numbered):
        number, (kind, database, cache, port) = numbered
        project = Project(install, f"set-{number}", *choice(kind, database, cache, port))
        service = database != "none" or cache
        assert ("--service" in project.made["next"][-1]) == service
        manifest = json.loads((project.root / "kscript.json").read_text())
        assert manifest.get("http", {}).get("port") == port, manifest
        assert (project.root / ".env.example").exists() == (database == "postgres")
        first = project.check(service)
        if not port:
            # The same generators, in a project that has everything they need.
            before = {file: (project.root / file).read_text(encoding="utf-8") for file in project.sources()}
            project.run("make", "model", "Book", "title:string", "--all", "--add")
            project.run("make", "route", "/books/:book/cover", "--to", "books.cover", "--api")
            project.run("make", "controller", "Shelves", "--functions", "index")
            for file, text in before.items():
                lines = iter((project.root / file).read_text(encoding="utf-8").splitlines())
                assert all(line in lines for line in text.splitlines()), file
            project.run("lock")
            project.run("lock", "--env", "dev")
            project.run("lock", "--tests")
            assert project.check(True) > first
            count("projects that grew")
        count("sets of choices")

    with ThreadPoolExecutor(os.cpu_count()) as pool:
        list(pool.map(one, list(enumerate(sets))[share::of]))


def refusals(install):
    """Nothing is written for a choice that does not exist."""
    # Older releases reject both server choices. Check the advertised contract
    # independently of the exit status of the generator under test.
    help_text = subprocess.check_output([install.cli, "help", "make"], cwd=install.work,
                                        env=install.env, encoding="utf-8", timeout=60)
    databases = next(line for line in help_text.splitlines() if "--database " in line)
    for name in ("mysql", "mariadb"):
        args = ("make", "app", name, "--api", "--database", name)
        root = install.work / name
        if f"|{name}|" in databases:
            made = install.run(*args)
            assert ".env.example" in made["files"], made
            example = (root / ".env.example").read_text(encoding="utf-8")
            assert f"DATABASE_URL={name}://" in example, name
            count("server projects")
        else:
            assert install.run(*args, status=1)["code"] == "KS_MAKE", name
            assert not root.exists(), name
            count("refusals")
    for words, code in [
        (["--api", "--database", "oracle"], "KS_MAKE"), (["--api", "--deploy", "heroku"], "KS_MAKE"),
        (["--api", "--port", "0"], "KS_MAKE"), (["--api", "--port", "65536"], "KS_MAKE"),
        (["--api", "--port", "+80"], "KS_MAKE"), (["--api", "--auth", "--no-auth"], "KS_MAKE"),
        (["--api", "--web"], "KS_MAKE"), (["--cache"], "KS_MAKE"), (["--web", "--database", "sqlite"], "KS_MAKE"),
        (["--api", "--unknown"], "KS_MAKE"), (["--api", "--cache", "--cache"], "KS_MAKE"), (["other", "--api"], "KS_MAKE"),
    ]:
        found = install.run("make", "app", "refused", *words, status=1)
        assert found["code"] == code, (words, found)
        assert not (install.work / "refused").exists(), words
        count("refusals")
    full = install.work / "full"
    full.mkdir()
    (full / "mine").write_text("mine")
    assert install.run("make", "app", "full", "--api", status=1)["code"] == "KS_CREATE"
    assert [path.name for path in full.iterdir()] == ["mine"]
    if not WINDOWS:
        empty = install.work / "elsewhere"
        empty.mkdir()
        (install.work / "link").symlink_to(empty)
        assert install.run("make", "app", "link", "--api", status=1)["code"] == "KS_CREATE"
        assert not list(empty.iterdir())
    # Questions are for a person at a terminal, so a script gets the program.
    made = install.run("make", "app", "plain")
    assert made["entry"] == "main.kscript" and not (install.work / "plain/routes").exists()


@contextmanager
def serving(command, cwd, env):
    """The address of a server, and what it said before it listened."""
    with tempfile.TemporaryFile("w+") as output:
        child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output,
                                 stderr=subprocess.PIPE, text=True)
        try:
            said = []
            for line in child.stderr:
                found = re.search(r"127\.0\.0\.1:(\d+)", line)
                if found and ("LISTENING" in line or "erving" in line):
                    yield f"http://127.0.0.1:{found[1]}", said
                    return
                said.append(line)
            output.seek(0)
            raise AssertionError((command, said, output.read()))
        finally:
            child.terminate()
            child.wait(10)
            child.stderr.close()


def while_closing(action):
    """For the files of a server that was just ended: its service program can
    still be closing the database, and SQLite's files go one by one."""
    deadline = time.monotonic() + 10
    while True:
        try:
            return action()
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def ask(address, path, data=None, form=None):
    headers = {"Accept": "text/html" if form is not None else "application/json"}
    body = None
    if data is not None:
        body, headers["Content-Type"] = json.dumps(data).encode(), "application/json"
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
    request = urllib.request.Request(address + path, body, headers)
    try:
        with urllib.request.build_opener(Stay).open(request, timeout=20) as reply:
            return reply.status, reply.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def guests(address, pages):
    """Without sign-in a guest reads, and changes nothing."""
    assert ask(address, "/api/notes")[0] == 200
    for data in ({"text": "Milk"}, {}):
        status, body = ask(address, "/api/notes", data)
        assert status == 403, (status, body)
    if pages:
        assert ask(address, "/")[0] == 200 and ask(address, "/", form={"text": "Milk"})[0] == 403
    assert json.loads(ask(address, "/api/notes")[1])["total"] == 0


def opened(root):
    """The owner lets guests change notes, as the guide of the project says."""
    file = root / "policies/note.kscript"
    text = file.read_text(encoding="utf-8")
    assert text.count("=> false") == 3, text
    file.write_text(text.replace("=> false", "=> true"), encoding="utf-8")


def notes(address, text, pages):
    """Saves a note and reads it, with a request and with the form."""
    assert ask(address, "/api/health") == (200, "ok")
    status, body = ask(address, "/api/notes", {"text": text})
    assert status == 201, (status, body)
    number = json.loads(body)["id"]
    assert json.loads(ask(address, f"/api/notes/{number}")[1])["text"] == text
    assert ask(address, "/api/notes", {})[0] == 422
    if pages:
        assert ask(address, "/", form={"text": f"<b>{text}</b>"})[0] == 303
        status, page = ask(address, "/")
        assert status == 200 and f"&lt;b&gt;{text}&lt;/b&gt;" in page and f"<li>{text}</li>" in page, page
        assert ask(address, "/", form={"other": "1"})[0] == 422


def own_service(project, provider, settings):
    """The configuration that a person writes for a server."""
    folder = project.root.with_name(project.root.name + "-service")
    folder.mkdir(mode=0o700)
    program = Path(shutil.copy2(provider, folder))
    config = folder / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps(settings(folder)), encoding="utf-8")
    return program


def commands(readme):
    return [line for block in re.findall(r"```sh\n(.*?)```", readme, re.S) for line in block.splitlines()]


def one_command(install):
    """A new project, then one command: the notes are saved and still there after a restart."""
    project = Project(install, "shop", "--fullstack", "--no-auth")
    cli = str(install.cli)
    serve = project.made["next"][-1].split()
    assert serve == ["kscript", "serve", "--service", "local"], serve
    # The guide in the project says the same.
    text = (project.root / "README.md").read_text(encoding="utf-8")
    assert " ".join(serve) in commands(text) and "{{" not in text, text
    line = [cli, *serve[1:], "--port", "0"]
    closed = project.root.with_name(f"shop-closed{SUFFIX}")
    project.run("build", "main.kscript", "--out", str(closed), "--locked")
    with serving(line, project.root, install.env) as (address, said):
        assert any("0001_create_notes" in each for each in said), said
        guests(address, True)
        count("servers")
    while_closing(lambda: shutil.rmtree(project.root / ".kscript/services"))
    assert not (project.root / ".kscript/services").exists()
    opened(project.root)
    with serving(line, project.root, install.env) as (address, said):
        assert any("0001_create_notes" in each for each in said), said
        notes(address, "Milk", True)
        count("servers")
    with serving(line, project.root, install.env) as (address, said):
        assert not any("0001_create_notes" in each for each in said), said
        assert "Milk" in ask(address, "/api/notes")[1]
        count("servers")
    made = project.root / ".kscript/services"
    settings = json.loads((made / "kscript-services.json").read_text(encoding="utf-8"))
    assert sorted(settings) == ["database", "jobs"], settings
    if not WINDOWS:
        modes = while_closing(lambda: [each.stat().st_mode for each in made.iterdir()])
        assert all(mode & 0o077 == 0 for mode in modes), modes
    # A model that came later: its migration runs at the next start.
    project.run("make", "model", "Book", "title:string", "--migration", "--controller")
    project.run("lock")
    project.run("lock", "--env", "dev")
    with serving(line, project.root, install.env) as (address, said):
        assert any("0002_" in each for each in said) and not any("0001_" in each for each in said), said
        # A model without a policy asks nobody, and the command said so.
        assert ask(address, "/api/books", {"title": "Dune"})[0] == 201
    broken = project.root / "database/migrations/0003_broken.kscript"
    broken.write_text('import "kscript/migration" as migration\n\nexport migration broken {\n    rename("nothing", "something")\n}\n')
    project.run("lock", "--env", "dev")
    found = project.run("serve", "--port", "0", "--service", "local", status=1)
    assert found["code"] == "KS_LOCAL_SERVICE" and "0003_broken" in json.dumps(found), found
    broken.unlink()
    project.run("lock", "--env", "dev")
    # Only this service: another one is never changed by a start.
    program = own_service(project, install.provider, lambda folder: {"database": str(folder / "app.db")})
    with serving([cli, "serve", "--port", "0", "--service", str(program)], project.root, install.env) as (address, said):
        # A read of a table that is not there answers as one of a database that is away.
        assert not any("0001_" in each for each in said) and ask(address, "/api/notes")[0] == 503
    # As a built program, with the migrations run by the command.
    project.run("db", "migrate", "--service", str(program))
    env = install.env | {"KSCRIPT_ENV": "prod"}
    with serving([str(closed), "--serve", "--listen", "127.0.0.1:0", "--service", str(program)], install.work, env) as (address, _):
        guests(address, True)
        count("built programs")
    built = project.root.with_name(f"shop-built{SUFFIX}")
    project.run("build", "main.kscript", "--out", str(built), "--locked")
    with serving([str(built), "--serve", "--listen", "127.0.0.1:0", "--service", str(program)], install.work, env) as (address, _):
        notes(address, "Bread", True)
        count("built programs")


def at_a_terminal(install):
    """A person who typed only a name is asked, and Enter gives what a script gets."""
    if WINDOWS:
        print("Questions: not tried on Windows, Python has no terminal there")
        return
    import pty

    def typed(name, *lines):
        env = {key: value for key, value in install.env.items() if key != "CI"}
        child, terminal = pty.fork()
        if child == 0:
            os.chdir(install.work)
            os.execve(install.cli, [str(install.cli), "make", "app", name], env)
        os.write(terminal, ("\n".join(lines) + "\n").encode())
        shown = b""
        while True:
            try:
                part = os.read(terminal, 65536)
            except OSError:
                break
            if not part:
                break
            shown += part
        assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0, shown.decode()
        os.close(terminal)
        count("times asked at a terminal")
        return install.work / name

    def files(root):
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    install.run("make", "app", "enter-script")
    assert files(typed("enter", "")).keys() == files(install.work / "enter-script").keys()
    # A wrong word is asked again. Then: a database, a cache, a port, Docker and a target.
    asked = typed("asked", "nothing", "api", "none", "no", "80000", "8123", "no", "fly")
    install.run("make", "app", "asked-script", "--api", "--database", "none", "--port", "8123", "--deploy", "fly")
    ours, theirs = files(asked), files(install.work / "asked-script")
    assert ours.keys() == theirs.keys() and ours["kscript.json"] == theirs["kscript.json"]


def plan_of(project, target, database):
    """What is planned for a target, checked against the choices of the project."""
    made = project.run("make", "docker" if target == "docker" else "deploy", *([] if target == "docker" else ["--to", target]), "--add")
    file = f"environments/{'docker' if target == 'docker' else 'production'}.kscript"
    assert file in made["files"] and not any("policies/note.kscript" in note for note in made["notes"]), made
    text = (project.root / file).read_text(encoding="utf-8")
    assert "{{" not in text and not any(word in json.dumps(made) for word in project.secrets())
    for line in made["next"]:
        plan = project.run(*line.split()[1:])
    # A second one is refused, and the first is as it was.
    again = project.run("make", "docker" if target == "docker" else "deploy", status=1)
    assert again["file"].endswith(file) and (project.root / file).read_text(encoding="utf-8") == text
    assert project.run("fmt", file, "--env", "dev")["formatted"] == text
    project.run("check", "main.kscript", "--locked")
    count("plans")
    return made, plan


def recipe(database, cache, text):
    """The image that both `make docker` and `make deploy` describe."""
    stores = (["database"] if database != "none" else []) + (["shared"] if cache else [])
    assert ("/app/service/kscript-services" in text) == bool(stores), text
    assert ("/app/bin/migrate" in text) == (database != "none")
    config = re.findall(r"RUN echo '(.+?)' >", text)
    if not stores:
        assert not config
    else:
        beside = ["databasePasswordFile", "privateNetwork"] if database == "postgres" else []
        assert sorted(json.loads(config[0])) == sorted(stores + beside)
    # An address, and never a password with it.
    assert ("postgresql://app@" in text) == (database == "postgres") and "postgresql://app:" not in text
    assert "USER 65532:65532" in text


def password_file(project, made, database):
    """The password of the database in Docker: made once, and only where Git leaves it alone."""
    file = project.root / ".secrets/DATABASE_PASSWORD"
    if WINDOWS or database != "postgres":
        assert not file.exists()
        return
    text = file.read_text()
    assert len(text) == 48 and int(text, 16) and text not in json.dumps(made) and ".secrets/DATABASE_PASSWORD" in made["files"]
    assert file.stat().st_mode & 0o777 == 0o444 and file.parent.stat().st_mode & 0o777 == 0o700
    environment, ignored = project.root / "environments/docker.kscript", project.root / ".gitignore"
    before = ignored.read_text()

    def again(status="files"):
        environment.unlink()
        result = project.run("make", "docker", "--add")
        assert (".secrets/DATABASE_PASSWORD" in result["files"]) == (status == "files"), result
        assert any("openssl" in note for note in result["notes"]) == (status == "notes"), result

    again("kept")
    assert file.read_text() == text
    file.unlink()
    ignored.write_text(before.replace(".secrets/\n", ""))
    again("notes")
    assert not file.exists()
    ignored.write_text(before)
    # A folder that is a link leads somewhere else.
    file.parent.rmdir()
    outside = project.root.with_name(project.root.name + "-outside")
    outside.mkdir()
    file.parent.symlink_to(outside)
    again("notes")
    assert not list(outside.iterdir())
    file.parent.unlink()
    again()
    assert file.read_text() != text


def fake_docker(project, plan, name):
    """Runs the plan with a stand-in that writes down what it was given."""
    if WINDOWS:
        return None
    log = project.root.with_name(project.root.name + "-docker.json")
    # A folder for each project: the databases run beside each other, and the
    # stand-in of one would write to the log of another.
    stand_in = project.root.with_name(project.root.name + "-tool")
    stand_in.mkdir()
    tool = stand_in / "docker"
    tool.write_text("#!/usr/bin/python3 -I\nimport json, os, sys\n"
                    f"open({str(log)!r}, 'w').write(json.dumps([sys.argv[1:], sys.stdin.read(), sorted(os.environ), os.getcwd()]))\n")
    tool.chmod(0o700)
    shown = project.run("deploy", "--env", name, "--exec", str(tool), "--pass-env", "DEPLOY_ROOT", env={"DEPLOY_ROOT": str(project.root)})
    args, given, env, folder = json.loads(log.read_text())
    assert args == plan["args"] and given == plan["input"], shown
    # The folder of the program is not the project, so the project has a name of its own.
    assert plan["required"] == ["DEPLOY_ROOT"] and "DEPLOY_ROOT" in env and Path(folder) != project.root
    assert not [key for key in env if "DATABASE" in key or "KSCRIPT" in key], env
    document = json.loads(given)
    assert document["services"]["worker"]["build"]["context"] == "${DEPLOY_ROOT:?required}"
    return document


def deployments(install, quick, only=None):
    """`make docker` and `make deploy` for every target, with every database."""
    def one(database):
        cache = database == "sqlite"
        base = Project(install, f"base-{database}", "--api", "--no-auth", "--database", database, *(["--cache"] if cache else []))
        for target in ["docker", "server", "fly", "kubernetes", "systemd"]:
            root = install.work / f"{target}-{database}"
            shutil.copytree(base.root, root)
            project = object.__new__(Project)
            project.install, project.root = install, root
            made, plan = plan_of(project, target, database)
            if target == "docker":
                name = made["next"][-1].split()[-2]
                assert "DEPLOY_ROOT" in " ".join(made["notes"])
                document = fake_docker(project, plan, name) or json.loads(plan["input"])
                worker = document["services"]["worker"]
                assert document["name"] == name == f"docker{database}" and worker["ports"] == ["127.0.0.1:8000:8000"]
                assert worker["pull_policy"] == "build" and ("volumes" in worker) == (database == "sqlite")
                assert ("postgres" in document["services"]) == (database == "postgres")
                password_file(project, made, database)
                assert "/api/health" in worker["healthcheck"]["test"][-1]
                recipe(database, cache, worker["build"]["dockerfile_inline"])
                ignored = (root / ".dockerignore").read_text().splitlines()
                assert {"**/.env*", "**/.secrets", "**/.git", "**/.kscript"} <= set(ignored)
            elif target == "server":
                assert [step["program"] for step in plan["steps"]] == ["docker"] * 4 + ["ssh"]
                recipe(database, cache, plan["steps"][1]["input"])
                request = json.loads(plan["steps"][-1]["input"])
                worker = request["containers"]["worker"]
                assert ("postgres" in request["containers"]) == (database == "postgres")
                assert request.get("secretFiles") == (["DATABASE_PASSWORD"] if database == "postgres" else None)
                assert worker["publish"] and worker["health"] == "/api/health"
                assert (worker["volumes"] != {}) == (database == "sqlite") and worker["mounts"] == {}
                notes_ = " ".join(made["notes"])
                assert all(name in notes_ for name in plan["passEnv"]), (notes_, plan["passEnv"])
            else:
                program = {"fly": "flyctl", "kubernetes": "kubectl", "systemd": "ssh"}[target]
                assert plan["program"] == program and all(name in " ".join(made["notes"]) for name in plan["required"])
            if target == "server" and database == "sqlite":
                as_the_image_does(project)

    with ThreadPoolExecutor(len(DATABASES)) as pool:
        list(pool.map(one, [only] if only else ["sqlite"] if quick else DATABASES))
    # What follows compares with the projects of SQLite.
    if only not in (None, "sqlite"):
        return
    # Each file that lets everybody change the data is named, also a route that asks nobody.
    open_ = Project(install, "open", "--api", "--no-auth")
    routes = open_.root / "routes/api.kscript"
    named = lambda file: file in " ".join(open_.run("make", "deploy", "--to", "fly", "--add", "--dry-run")["notes"])
    assert not named("policies/note.kscript")
    opened(open_.root)
    assert named("policies/note.kscript") and not named("routes/api.kscript")
    text = routes.read_text(encoding="utf-8").replace("routes {\n", 'routes {\n    post("/clear", clear)\n', 1)
    routes.write_text(text.replace("fn health()", 'fn clear(): string => "gone"\n\nfn health()'), encoding="utf-8")
    assert named("routes/api.kscript")
    # The choices of a new project are the same files.
    new = Project(install, "server-sqlite2", "--api", "--no-auth", "--cache", "--docker", "--deploy", "server")
    for target, file in (("docker", "environments/docker.kscript"), ("server", "environments/production.kscript")):
        ours = (new.root / file).read_text(encoding="utf-8").replace("server-sqlite2", "NAME").replace("server_sqlite2", "NAME").replace("serversqlite2", "NAME")
        other = (install.work / f"{target}-sqlite" / file).read_text(encoding="utf-8")
        for name in (f"{target}-sqlite", f"{target}_sqlite", f"{target}sqlite"):
            other = other.replace(name, "NAME")
        assert ours == other, (ours, other)
    assert new.check(True) > 0
    opened(new.root)
    # Two places to deploy to, and still one that `kscript serve` means.
    with serving([str(install.cli), "serve", "--port", "0", "--service", "local"], new.root, install.env) as (address, _):
        notes(address, "Milk", False)
        count("servers")
    new.run("deploy", "--env", "production", "--plan")


def as_the_image_does(project):
    """Builds both programs as the image does, and starts them in its order."""
    install, bin_ = project.install, project.root.with_name("image")
    opened(project.root)
    bin_.mkdir()
    for entry, name in (("main.kscript", "worker"), ("database/migrate.kscript", "migrate")):
        project.run("build", entry, "--out", str(bin_ / f"{name}{SUFFIX}"), "--env", "prod", "--locked")
    service = str(own_service(project, install.provider, lambda folder: {
        "database": str(folder / "database.sqlite"), "shared": {"path": str(folder / "shared.sqlite")}}))
    env = install.env | {"KSCRIPT_ENV": "prod"}
    empty = project.root.with_name("image-folder")
    empty.mkdir()
    for text in ("Milk", "Bread"):
        subprocess.run([bin_ / f"migrate{SUFFIX}", "--service", service], cwd=empty, env=env, check=True, capture_output=True, timeout=60)
        with serving([str(bin_ / f"worker{SUFFIX}"), "--serve", "--listen", "127.0.0.1:0", "--service", service], empty, env) as (address, _):
            notes(address, text, False)
    count("built programs", 2)


SETUPS = '''import "kscript/run" as environment

environment here(default) { run(as: site, entry: "main.kscript") }

environment production { run(as: site, entry: "main.kscript") }

environment live(extends: production) { run(as: site, entry: "main.kscript") }
'''


def production(install):
    """The local service never starts for production, whoever names it."""
    project = Project(install, "guarded", "--api", "--no-auth")
    opened(project.root)
    made = project.root / ".kscript"
    project.run("lib", "add", "kscript/run")
    (project.root / "environments").mkdir()
    (project.root / "environments/setups.kscript").write_text(SETUPS, encoding="utf-8")
    for lock in (["lock"], ["lock", "--env", "dev"], ["deploy", "--lock"]):
        project.run(*lock)
    line = ["serve", "--port", "0", "--service", "local"]
    for name in ("live", "production"):
        assert project.run(*line, "--env", name, status=1)["code"] == "KS_LOCAL_SERVICE", name
        count("refusals")
    values = project.root / ".env"
    values.write_text("KSCRIPT_ENV=live\n")
    values.chmod(0o600)
    assert project.run(*line, status=1)["code"] == "KS_LOCAL_SERVICE"
    count("refusals")
    values.unlink()
    # Refused before anything was made or migrated. A compiler of kscript-lang#827
    # leaves the file that its `lock` commands take turns with, and nothing else.
    left = [path.name for path in made.iterdir()] if made.exists() else []
    assert left in ([], ["locking"]), left
    with serving([str(install.cli), *line], project.root, install.env) as (address, _):
        notes(address, "Milk", False)
        count("servers")


def without_a_store(install):
    project = Project(install, "hello", "--fullstack", "--database", "none")
    built = project.root.with_name(f"hello-built{SUFFIX}")
    project.run("build", "main.kscript", "--out", str(built), "--locked")
    for line, env in [
        ([str(install.cli), "serve", "--port", "0", "--locked"], install.env),
        ([str(built), "--serve", "--listen", "127.0.0.1:0"], install.env | {"KSCRIPT_ENV": "prod"}),
    ]:
        with serving(line, project.root, env) as (address, _):
            assert ask(address, "/api/health") == (200, "ok") and ask(address, "/api/hello/Joan") == (200, "Hello Joan")
            status, page = ask(address, "/?name=%3Cb%3E")
            assert status == 200 and "<h1>Hello &lt;b&gt;</h1>" in page, page
            count("servers")
    # The port that was chosen, with no flag to repeat.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    own = Project(install, "port", "--api", "--database", "none", "--port", str(port))
    with serving([str(install.cli), *own.made["next"][-1].split()[1:]], own.root, install.env) as (address, _):
        assert address.endswith(f":{port}") and ask(address, "/api/health") == (200, "ok"), address
        count("servers")


@contextmanager
def database(given, password):
    """A PostgreSQL that wants this password, or the one that was given."""
    if given:
        yield given
        return
    folder = shutil.which("pg_config") and subprocess.run(["pg_config", "--bindir"], capture_output=True, text=True).stdout.strip()
    if not folder or not (Path(folder) / "initdb").exists():
        yield None
        return
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        tool = lambda name, *args, typed=None: subprocess.run([Path(folder) / name, *args], check=True, capture_output=True, timeout=60, input=typed)
        # initdb reads it from its input, so that no file holds it.
        tool("initdb", "-U", "app", "--auth=scram-sha-256", "--pwfile=/dev/stdin", "-D", f"{tmp}/data", typed=password.encode())
        tool("pg_ctl", "-D", f"{tmp}/data", "-o", f"-k {tmp} -h 127.0.0.1 -p {port}", "-l", f"{tmp}/log", "-w", "start")
        try:
            yield f"postgresql://app@127.0.0.1:{port}/postgres"
        finally:
            tool("pg_ctl", "-D", f"{tmp}/data", "-m", "fast", "-w", "stop")


def postgres(install, given):
    project = Project(install, "orders", "--api", "--no-auth", "--database", "postgres")
    opened(project.root)
    values = project.root / ".env"
    line = [str(install.cli), "serve", "--port", "0", "--service", "local"]
    if WINDOWS:
        assert not values.exists()
        print("PostgreSQL: the local service does not use it on Windows")
        return
    [password] = project.secrets()
    assert len(password) == 48 and ".env" in project.made["files"]
    assert not [file for file in project.root.rglob("*") if file.is_file() and file != values and password.encode() in file.read_bytes()]
    text = values.read_text(encoding="utf-8")
    # `kscript serve` would start PostgreSQL in Docker, and says what that needs.
    found = project.run(*line[1:], status=1)
    assert found["code"] == "KS_GRANT" and password not in json.dumps(found), found
    local = project.root / "environments/local.kscript"
    ours = local.read_text(encoding="utf-8")
    local.write_text(ours.replace('database: "orders"', "external: true"), encoding="utf-8")
    assert local.read_text(encoding="utf-8") != ours
    project.run("deploy", "--lock")
    # A file that others can read, or a database somewhere else, is not used.
    values.chmod(0o644)
    assert project.run(*line[1:], status=1)["code"] == "KS_LOCAL_SERVICE"
    values.chmod(0o600)
    for place in ("db.example.org:5432/orders", "10.0.0.7:5432/orders", "127.0.0.1:5432@db.example.org/orders", "/orders"):
        values.write_text(f"DATABASE_URL=postgresql://app@{place}\nDATABASE_PASSWORD={password}\n")
        found = project.run(*line[1:], status=1)
        assert found["code"] == "KS_LOCAL_SERVICE" and password not in json.dumps(found), found
        count("refusals")
    values.write_text(text)
    values.chmod(0o600)
    with database(given, password) as url:
        if url is None:
            print("::warning title=Skipped test::PostgreSQL: skipped, there is no initdb and no URL was given")
            return
        values.write_text(f"DATABASE_URL={url}?sslmode=disable\nDATABASE_PASSWORD={password}\n")
        with serving(line, project.root, install.env) as (address, said):
            assert any("0001_create_notes" in each for each in said) and password not in "".join(said), said
            notes(address, "Milk", False)
        settings = project.root / ".kscript/services/kscript-services.json"
        assert settings.stat().st_mode & 0o777 == 0o600
        assert not (settings.parent / "database.sqlite").exists()
        count("servers with PostgreSQL")


def everything(install, quick, given):
    # It forks, so it goes before any thread.
    at_a_terminal(install)

    def small():
        refusals(install)
        one_command(install)
        production(install)
        without_a_store(install)
        postgres(install, given)

    # Each makes projects with names of its own.
    with ThreadPoolExecutor(3) as pool:
        for running in [pool.submit(small), pool.submit(deployments, install, quick),
                        pool.submit(matrix, install, quick)]:
            running.result()


# The sets of choices run in this many named shares.
SHARES = 8


def parts(install, quick, given):
    """Every check by its name. A run of one makes what it needs itself."""
    return {
        "terminal": lambda: at_a_terminal(install), "refusals": lambda: refusals(install),
        "one-command": lambda: one_command(install), "production": lambda: production(install),
        "without-a-store": lambda: without_a_store(install), "postgres": lambda: postgres(install, given),
        **{f"deployments-{name}": lambda name=name: deployments(install, quick, name) for name in DATABASES},
        **{f"matrix-{share + 1}": lambda share=share: matrix(install, quick, share, SHARES) for share in range(SHARES)},
    }


def main():
    if sys.argv[1:] == ["--list"]:
        print(*parts(None, False, None))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("cli")
    parser.add_argument("provider")
    parser.add_argument("postgres", nargs="?")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--only", choices=parts(None, False, None), help="one of the names that --list prints")
    args = parser.parse_args()
    if not newer.understands(args.cli):
        return
    with tempfile.TemporaryDirectory() as tmp:
        install = Install(Path(args.cli).resolve(), Path(args.provider).resolve(), Path(tmp).resolve())
        if args.only:
            parts(install, args.quick, args.postgres)[args.only]()
        else:
            everything(install, args.quick, args.postgres)
    print("; ".join(f"{count} {what}" for what, count in tried.items()))


if __name__ == "__main__":
    main()
