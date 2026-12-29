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
    entries = jobs(called(name))
    if name == "libraries":
        if list(entries) != ["windows-host", "windows-packages"]:
            raise ValueError("Expected the Windows host and package tests")
        return entries["windows-host"] + "\n" + entries["windows-packages"]
    if name == "desktop":
        # Keep policy checks over the complete reusable workflow. The two jobs
        # share one platform matrix, with no dependency on each other.
        if list(entries) != ["desktop", "applications"]:
            raise ValueError("Expected the desktop producer and its application checks")
        return entries["desktop"] + "\n" + entries["applications"]
    (job_id, body), = entries.items()
    if job_id != GROUPS[name]:
        raise ValueError(f"Unexpected job in {name}")
    return body
