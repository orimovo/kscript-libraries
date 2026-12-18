"""Kill real workers after a durable write, then recover through the locked queue package."""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time


def exercise(cli, provider, work):
    service = Path(shutil.copy2(provider, work))
    config = work / "kscript-services.json"
    config.touch(mode=0o600)
    manifest = work / "kscript.json"
    manifest.write_text('{"schemaVersion":1,"dependencies":{}}', encoding="utf-8")
    grants = ["--service", service]
    source = work / "main.test.kscript"
    env = dict(os.environ, KSCRIPT_HOME=str(work / "home"), PATH="")

    def run(*args, error=None):
        proc = subprocess.run(args, cwd=work, env=env, capture_output=True, timeout=30)
        if args[0] != cli or args[1] == "run":
            assert not re.search(rb"[a-f0-9]{64}", proc.stdout + proc.stderr)
        if error:
            assert proc.returncode and error.encode() in proc.stdout + proc.stderr, proc
        else:
            assert not proc.returncode, proc
        return proc.stdout

    for name in ("service", "queue"):
        run(cli, "lib", "add", f"kscript/{name}@rc")
    run(cli, "lib", "get")
    source.write_text('import "kscript/queue" as queue\necho queue.failedIds("mail")\n', encoding="utf-8")
    run(cli, "lock", source.name, error="KS_GRANT")
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    spec["dependencies"]["kscript/queue"]["service"] = True
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    run(cli, "lib", "get")
    run(cli, "lock", source.name)
    for expression, error in [
        ('queue.failedIds("mail", limit: 101)', "KS_REFINEMENT"),
        ('queue.failedIds("mail", after: -1)', "KS_REFINEMENT"),
        ('queue.inspectFailed("mail", 0)', "KS_REFINEMENT"),
        ('queue.retryFailed("mail", 0)', "KS_REFINEMENT"),
        ('queue.forgetFailed("mail", 0)', "KS_REFINEMENT"),
        ('queue.pruneFailed("mail", olderThan: 366d)', "KS_REFINEMENT"),
        ('queue.schedule("mail", "daily", "text", 0)', "KS_REFINEMENT"),
        ('queue.schedule("mail", "bad task", "text", 1)', "KS_SLUG"),
    ]:
        source.write_text('import "kscript/queue" as queue\necho ' + expression + "\n", encoding="utf-8")
        run(cli, "check", source.name, "--locked", error=error)

    def worker(stage, standalone):
        shutil.copyfile(Path(__file__).with_name(f"queue-{stage}.test.kscript"), source)
        run(cli, "lock", source.name)
        if standalone:
            binary = work / (stage + (".exe" if os.name == "nt" else ""))
            run(cli, "build", source.name, "--out", binary, "--locked")
            return [binary]
        return [cli, "run", source.name]

    for standalone in (False, True):
        flags = [] if standalone else ["--locked"]
        store = work / ("standalone.db" if standalone else "vm.db")
        crash = worker("crash", standalone)
        config.write_text("{}", encoding="utf-8")
        run(*crash, *flags, error="KS_GRANT")
        run(*crash, *grants, *flags, error="KS_THROW")
        assert not store.exists()
        config.write_text(json.dumps({"jobs": str(store)}), encoding="utf-8")
        with subprocess.Popen([*crash, *grants, *flags], cwd=work, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        raise AssertionError(("Worker exited before fault injection", proc.returncode, proc.communicate()))
                    if store.exists():
                        with closing(sqlite3.connect(store)) as db:
                            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='jobs'").fetchone():
                                if db.execute("SELECT 1 FROM jobs WHERE name='outbox'").fetchone():
                                    break
                    time.sleep(0.01)
                else:
                    raise AssertionError("Worker did not commit its first delivery")
            finally:
                proc.kill()
                proc.wait(timeout=5)
        with closing(sqlite3.connect(store)) as db:
            assert db.execute("SELECT count(*) FROM jobs WHERE lease_hash IS NOT NULL").fetchone() == (2,)
        recover = worker("recover", standalone)
        time.sleep(1.1)
        result = run(*recover, *grants, *flags)
        output = result.decode().strip() if standalone else json.loads(result)["result"]["output"]
        assert output == "recovered"
        with closing(sqlite3.connect(store)) as db:
            assert db.execute("SELECT count(*) FROM jobs").fetchone() == (0,)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory).resolve())
    print("Locked queue VM and standalone passed crash, redelivery, failed job operations and scheduling")
