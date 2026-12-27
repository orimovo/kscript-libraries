"""Discard completed CI transfers. Never download or execute PR artifacts."""
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlencode


PREFLIGHT = r"scurry-preflight-[0-9a-f]{64}-[0-9]+"
TRANSFERS = {
    "ci.yml": (r"scurry-(?:linux|macos)-host-\d+(?:-result-\d+)?|"
               r"nextest-(?:ubuntu-24\.04|macos-15|windows-2022)-(?:host|default)|"
               r"soak-compiler-\d+|library-service-\d+|macos-binaries-(?:prod|dev)|"
               r"package-(?:ubuntu-24\.04|windows-2022)-(?:dev|minimal|production)"),
    "libraries.yml": (r"scurry-(?:mac-packages|services)-\d+(?:-result-\d+)?|"
                      r"(?:desktop-host-macos-x64|host-linux-x64)-[0-9a-f]{40}"),
    "branch.yml": r"service-tests-\d+",
}


def pages(endpoint):
    path = "repos/" + os.environ["GITHUB_REPOSITORY"] + "/" + endpoint
    return json.loads(subprocess.check_output(["gh", "api", "--paginate", "--slurp", path]))


def artifacts(run, pattern):
    # Snapshot every page before deleting anything, so pagination cannot skip a file.
    path = f"actions/runs/{int(run['id'])}"
    snapshot = pages(path + "/artifacts?per_page=100")
    current, = pages(path)
    if current["status"] != "completed" or current["run_attempt"] != run["run_attempt"]:
        return
    for page in snapshot:
        for item in page["artifacts"]:
            origin = item["workflow_run"]
            if (not item["expired"] and origin["id"] == run["id"]
                    and origin["repository_id"] == origin["head_repository_id"] == run["repository"]["id"]
                    and origin["head_sha"] == run["head_sha"] and re.fullmatch(pattern, item["name"])):
                yield int(item["id"]), item["size_in_bytes"]


def candidates(trigger, repo_id, owner):
    if (trigger["status"] != "completed" or trigger["repository"]["id"] != repo_id
            or (trigger.get("head_repository") or {}).get("id") != repo_id):
        return
    workflow = trigger["path"].removeprefix(".github/workflows/")
    branch = trigger["head_branch"]
    if workflow in TRANSFERS:
        if trigger["conclusion"] == "success" and trigger["event"] in ("push", "workflow_dispatch", "merge_group", "pull_request"):
            yield from artifacts(trigger, TRANSFERS[workflow])
        return
    if workflow not in ("prebuild.yml", "cancel-closed.yml") or trigger["event"] != "pull_request":
        return
    query = urlencode(dict(branch=branch, event="pull_request", per_page=100))
    runs = [run for page in pages("actions/runs?" + query) for run in page["workflow_runs"]
            if run["path"] == ".github/workflows/prebuild.yml" and run["event"] == "pull_request"
            and run["status"] == "completed" and run["head_branch"] == branch
            and (run.get("head_repository") or {}).get("id") == run["repository"]["id"] == repo_id]
    # Query live heads after listing runs so an older completion can't delete a newer push.
    query = urlencode(dict(head=owner + ":" + branch, state="open", per_page=100))
    live = {pr["head"]["sha"] for page in pages("pulls?" + query) for pr in page}
    for run in runs:
        if run["head_sha"] not in live or run["conclusion"] != "success":
            yield from artifacts(run, PREFLIGHT)


def main():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    repo = event["repository"]
    for identifier, size in candidates(event["workflow_run"], repo["id"], repo["owner"]["login"]):
        url = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts/{identifier}"
        result = subprocess.run(["gh", "api", "--method", "DELETE", url], capture_output=True)
        if result.returncode and b"HTTP 404" not in result.stderr:
            raise RuntimeError(f"Could not delete artifact {identifier}")
        print(f"Removed temporary artifact {identifier} ({size} bytes)")


if __name__ == "__main__":
    main()
