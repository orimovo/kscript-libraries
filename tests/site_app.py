"""A small site of its own for tests that serve one, on the VM and as a built program."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time

from http_answers import ask
from web import SOURCE

PAGES = ("routes", "http", "middleware", "policy", "router", "web", "query", "component", "view", "html")


class Running:
    def __init__(self, server, address, lines):
        self.server, self.address, self.lines = server, address, lines

    def ask(self, path, method="GET", headers=None, body=b"", host="localhost"):
        return ask(self.address, path, method, headers, body, host)

    def line(self, seconds=15):
        """The next line of the log."""
        return self.lines.get(timeout=seconds)

    def until(self, text, seconds=20):
        """The first line that holds `text`, which may be a pattern."""
        end, before = time.monotonic() + seconds, []
        while True:
            try:
                before.append(self.lines.get(timeout=max(0.01, end - time.monotonic())))
            except queue.Empty:
                raise AssertionError((text, before, self.server.poll())) from None
            if re.search(text, before[-1]):
                return before[-1]

    def quiet(self):
        """What the log holds now. A short wait lets a late line arrive."""
        time.sleep(0.2)
        found = []
        while not self.lines.empty():
            found.append(self.lines.get())
        return found


class App:
    def __init__(self, kscript, root, files, packages=PAGES, settings=None, entry="main.kscript"):
        self.kscript, self.root, self.entry = kscript, root / "app", entry
        self.root.mkdir()
        self.exe = root / ("site.exe" if os.name == "nt" else "site")
        self.settings = settings or {}
        self.dependencies = {}
        for slug in packages:
            shutil.copytree(SOURCE / ("kscript-" + slug), self.root / ("kscript-" + slug))
            self.dependencies["kscript/" + slug] = {"path": "kscript-" + slug}
        self.dependencies["kscript/routes"]["listen"] = True
        self.environment = {**os.environ, "KSCRIPT_HOME": str(root / "config"), "KSCRIPT_ENV": "dev"}
        for name, text in files.items():
            self.write(name, text)
        self.manifest()

    def allow(self, slug, **rights):
        """Adds a package with rights of its own."""
        shutil.copytree(SOURCE / ("kscript-" + slug), self.root / ("kscript-" + slug), dirs_exist_ok=True)
        self.dependencies["kscript/" + slug] = {"path": "kscript-" + slug, **rights}

    def provider(self, services, **settings):
        """A provider of its own, and the flags that give it to the site."""
        folder = self.root.parent / "provider"
        folder.mkdir(mode=0o700)
        program = folder / Path(services).name
        shutil.copy2(services, program)
        program.chmod(0o700)
        config = folder / "kscript-services.json"
        config.write_text(json.dumps(settings))
        config.chmod(0o600)
        return ["--service", program]

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())

    def manifest(self, **more):
        document = {"schemaVersion": 1, "main": self.entry, "dependencies": self.dependencies, **self.settings, **more}
        self.write("kscript.json", json.dumps(document))

    def cli(self, action, *args, error=None, **environment):
        result = subprocess.run([self.kscript, action, self.entry, *map(str, args)], cwd=self.root, env={**self.environment, **environment},
                                capture_output=True, timeout=240)
        assert (result.returncode == 0) == (error is None), result
        document = json.loads(result.stdout)
        if error:
            assert document["diagnostics"][0]["code"] == error, document
        return document

    def lock(self):
        for name in ("dev", "prod"):
            self.cli("lock", KSCRIPT_ENV=name)

    def build(self, *flags, name=""):
        """The program for production. The answer is its path."""
        exe = self.exe.with_name(name + self.exe.name)
        exe.unlink(missing_ok=True)
        self.cli("build", "--out", exe, *flags, KSCRIPT_ENV="prod")
        return exe

    def vm(self, *flags):
        return [self.kscript, "serve", self.entry, "--port", "0", *map(str, flags)]

    def alone(self, *flags, exe=None):
        return [exe or self.exe, "--serve", "--listen", "127.0.0.1:0", *map(str, flags)]

    @contextmanager
    def running(self, command, **environment):
        with subprocess.Popen(command, cwd=self.root, env={**self.environment, **environment}, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8") as server:
            lines = queue.Queue()
            reader = threading.Thread(target=lambda: [lines.put(line.rstrip("\n")) for line in server.stderr], daemon=True)
            reader.start()
            try:
                found = []
                while True:
                    try:
                        line = lines.get(timeout=60)
                    except queue.Empty:
                        raise AssertionError((command, found, server.poll()))
                    found.append(line)
                    match = re.fullmatch(r"LISTENING 127\.0\.0\.1:(\d+)", line)
                    if match:
                        break
                yield Running(server, ("127.0.0.1", int(match[1])), lines)
            finally:
                if server.poll() is None:
                    server.kill()
                server.wait()
                reader.join(timeout=5)
