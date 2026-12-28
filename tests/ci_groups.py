"""Keep caller policy checks separate from the checks on each called matrix."""
from pathlib import Path
import re

DIRECTORY = Path(__file__).resolve().parents[1] / ".github/workflows"
GROUPS = {"build": "library", "companions": "companions", "desktop": "desktop",
          "compiler-tests": "test", "libraries": "windows-packages", "linux-packages": "suite",
          "mac-package-shards": "worker", "service-shards": "worker"}


def jobs(text):
    parts = re.split(r"(?m)^  ([\w-]+):\n", text.split("\njobs:\n", 1)[1])
    return dict(zip(parts[1::2], parts[2::2]))


def called(name, branch=False):
    caller = "branch" if branch else "libraries"
    job = jobs((DIRECTORY / f"{caller}.yml").read_text())[name]
    target = f"branch-{name}" if branch else "ci-" + ("windows-packages" if name == "libraries" else name)
    if re.findall(r"(?m)^    uses: (.+)$", job) != [f"./.github/workflows/{target}.yml"]:
        raise ValueError(f"Missing local call for {caller}/{name}")
    text = (DIRECTORY / f"{target}.yml").read_text()
    if "\non:\n  workflow_call:\n" not in text:
        raise ValueError(f"{target} must be reusable")
    return text


def matrix(name):
    (job_id, body), = jobs(called(name)).items()
    if job_id != GROUPS[name]:
        raise ValueError(f"Unexpected job in {name}")
    return body
