"""Run typed `job` and `worker` blocks on the VM and standalone, with local fakes only.

Run with python3 -B tests/job_blocks.py /path/to/kscript /path/to/kscript-services.
The queue is a private SQLite file.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


LIBS = Path(__file__).resolve().parents[1] / "libraries"
TESTS = Path(__file__).resolve().parent
JOB_LIBS = ("job", "worker", "queue", "calendar", "convert", "json", "csv", "service")
HEAD = 'import "kscript/job" as job\nimport "kscript/queue" as queue\n'
DECL = '''queue Reading {}
queue Mail {}
queue Elsewhere {}
job PlanReading(queues: [Reading, Mail]) {
    title: string, pages: int, note: string?
    fn handle(item: PlanReading): bool { return true }
}
'''
# Each case fails at check time, before any queue or network is touched.
JOB_ERRORS = [
    ('PlanReading->dispatch(title: "Dune", pages: "many", note: null)', "KS_TYPE"),
    ('PlanReading->dispatch(title: "Dune", pages: 3, note: null, colour: 1)', "KS_LABEL"),
    ('PlanReading->dispatch(title: 7, pages: 3, note: null)', "KS_TYPE"),
    # A queue the job does not list, or one chosen at run time, cannot be dispatched to.
    ('PlanReading->dispatch(title: "Dune", pages: 3, note: null, on: Elsewhere)', "KS_ENUM"),
    ('PlanReading->dispatch(title: "Dune", pages: 3, note: null, on: Unknown)', "KS_ENUM"),
    ('PlanReading->dispatch(title: "Dune", pages: 3, note: null, on: 3)', "KS_TYPE"),
]
# A job without its handler is a declaration error.
NO_HANDLER = 'queue Reading {}\njob Lonely(queues: [Reading]) { n: int }\n'
# These fail when the block runs, before any queue is touched.
JOB_RUNTIME = [
    'queue Reading {}\njob Empty(queues: []) { n: int\n    fn handle(item: Empty): bool { return true } }',
    'queue Reading {}\njob Twice(queues: [Reading, Reading]) { n: int\n    fn handle(item: Twice): bool { return true } }',
]


def manifest(names, granted):
    deps = {"kscript/" + name: {"path": "kscript-" + name} for name in names}
    for name in granted:
        deps["kscript/" + name]["service"] = True
    return {"schemaVersion": 1, "dependencies": deps}


def exercise(cli, provider, root):
    private = root / "provider"
    private.mkdir(mode=0o700)
    service = Path(shutil.copy2(provider, private))
    config = private / "kscript-services.json"
    config.touch(mode=0o600)
    env = dict(os.environ, PATH="", KSCRIPT_HOME=str(root / "home"), KSCRIPT_ENV="prod")

    def run(args, cwd, error=None):
        result = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=60)
        if error:
            assert result.returncode and error.encode() in result.stdout + result.stderr, (args, result)
        else:
            assert not result.returncode, (args, result)
        return result.stdout

    def app(name, libs, granted):
        folder = root / name
        folder.mkdir()
        for lib in libs:
            shutil.copytree(LIBS / ("kscript-" + lib), folder / ("kscript-" + lib))
        (folder / "kscript.json").write_text(json.dumps(manifest(libs, granted)), encoding="utf-8")
        return folder

    def lock(folder, source, spec, granted):
        for name in granted:
            spec["dependencies"]["kscript/" + name]["service"] = False
            spec["dependencies"]["kscript/" + name].pop("service")
            (folder / "kscript.json").write_text(json.dumps(spec), encoding="utf-8")
            run([cli, "lock", source], folder, error="KS_GRANT")
            spec["dependencies"]["kscript/" + name]["service"] = True
        (folder / "kscript.json").write_text(json.dumps(spec), encoding="utf-8")
        run([cli, "lock", source], folder)

    granted = ("job", "worker", "queue")
    folder = app("jobs", JOB_LIBS, granted)
    source = folder / "main.test.kscript"
    source.write_text((TESTS / "job-blocks.test.kscript").read_text(encoding="utf-8"), encoding="utf-8")
    lock(folder, source, manifest(JOB_LIBS, granted), granted)
    run([cli, "check", source, "--locked"], folder)
    binary = folder / ("run.exe" if os.name == "nt" else "run")
    run([cli, "build", source, "--out", binary, "--locked"], folder)
    for native, command in enumerate(([cli, "run", source], [binary])):
        flags = [] if native else ["--locked"]
        store = private / f"jobs{native}.db"
        config.write_text(json.dumps({"jobs": str(store)}), encoding="utf-8")
        run(command + flags, folder, error="KS_GRANT")
        assert not store.exists()
        run(command + ["--service", service] + flags, folder)
        assert store.exists()
    for expression, code in JOB_ERRORS:
        source.write_text(HEAD + DECL + "echo " + expression + "\n", encoding="utf-8")
        run([cli, "lock", source], folder, error=code)
    # A missing field is a build error.
    source.write_text(HEAD + DECL + 'echo PlanReading->dispatch(title: "Dune", note: null)\n', encoding="utf-8")
    run([cli, "lock", source], folder, error="KS_FIELD")
    # A job needs its handler, at least one queue and no repeated queue.
    source.write_text(HEAD + NO_HANDLER, encoding="utf-8")
    run([cli, "lock", source], folder, error="KS_")
    for text in JOB_RUNTIME:
        source.write_text(HEAD + text + "\n", encoding="utf-8")
        run([cli, "lock", source], folder)
        run([cli, "run", source, "--service", service, "--locked"], folder, error="KS_THROW")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(directory).resolve())
    print("Typed job and worker blocks passed on the VM and standalone, with denied grants and local fakes")
