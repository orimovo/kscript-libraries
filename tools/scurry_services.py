"""Schedule service and package commands by their test_list.sh names."""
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


if __name__ == "__main__":
    if sys.argv[1] == "list":
        Path(os.environ["SCURRY_ARCHIVE"]).write_text(json.dumps(inventory()))
    elif sys.argv[1] == "run":
        plan = json.loads(Path(os.environ["SCURRY_PLAN"]).read_text())
        observed = execute(plan[int(os.environ["SCURRY_INDEX"])])
        Path(os.environ["SCURRY_RESULT"]).write_text(json.dumps(observed))
    else:
        raise SystemExit("Expected list or run")
