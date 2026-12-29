"""Schedule service and package commands by their test_list.sh names."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

COMMAND = ["bash", "tools/test_services.sh", "toolchain/target/release/kscript",
           "target/native/kscript-services-linux-x64"]


def inventory(command=COMMAND):
    with tempfile.TemporaryDirectory() as folder:
        listing = Path(folder) / "inventory"
        env = dict(os.environ, KSCRIPT_SERVICE_LIST=str(listing), KSCRIPT_CATALOG="catalogue")
        subprocess.run(command, env=env, check=True)
        names = listing.read_text().splitlines()
        if not names or len(set(names)) != len(names):
            raise ValueError("Empty or duplicate tests")
        return dict.fromkeys(names, {})


def execute(selected, command=COMMAND):
    with tempfile.TemporaryDirectory() as folder:
        inputs = Path(folder) / "selected"
        report = Path(folder) / "timings"
        inputs.write_text("".join(name + "\n" for name in selected))
        env = dict(os.environ, KSCRIPT_SERVICE_SELECTION=str(inputs), KSCRIPT_SERVICE_TIMINGS=str(report))
        subprocess.run(command, env=env, check=True)
        durations = {}
        for line in report.read_text().splitlines():
            seconds, name = line.split("\t", 1)
            if name in durations:
                raise ValueError(f"Duplicate test result: {name}")
            durations[name] = float(seconds)
        if set(selected) != durations.keys():
            raise ValueError(f"Test coverage mismatch: {set(selected) ^ durations.keys()}")
        return durations


def run_shard(selected):
    """Run independent fixtures beside the other commands on this Linux worker."""
    if len(selected) != len(set(selected)):
        raise ValueError("Duplicate service assignment")
    # Each invocation of test_services.sh creates a private PostgreSQL cluster
    # and a separate timing file. Keep Redis launchers, Docker and new tests
    # together. Stable editor builds write one shared catalogue.
    isolated = {"tests/make_files.py", "tests/storage.py",
                "tests/rooms.py", "tests/client_waits.py", "tests/ai_slow.py",
                "tests/database_command.py", "tests/readme_examples.py"}
    # Some new-project cases choose a port before starting the server.
    # Only these parts can safely run beside a Redis launcher.
    projects = ("tests/new_projects.py --only=deployments-", "tests/new_projects.py --only=matrix-")
    other, independent = [], []
    for name in selected:
        safe = name.partition(" ")[0] in isolated or name.startswith(projects)
        group = independent if safe else other
        group.append(name)
    if not other or not independent or os.getenv("STABLE_EDITOR") == "true":
        return execute(selected)

    with ThreadPoolExecutor(max_workers=1) as pool:
        background = pool.submit(execute, independent)
        timings = execute(other)
        timings.update(background.result())
        return timings


if __name__ == "__main__":
    if sys.argv[1] == "list":
        Path(os.environ["SCURRY_ARCHIVE"]).write_text(json.dumps(inventory()))
    elif sys.argv[1] == "run":
        plan = json.loads(Path(os.environ["SCURRY_PLAN"]).read_text())
        observed = run_shard(plan[int(os.environ["SCURRY_INDEX"])])
        Path(os.environ["SCURRY_RESULT"]).write_text(json.dumps(observed))
    else:
        raise SystemExit("Expected list or run")
