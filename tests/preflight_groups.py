"""Expand the literal platform inputs and JSON matrices without a YAML dependency."""
import json
from pathlib import Path
import re

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
CALLER = (WORKFLOWS / "prebuild.yml").read_text()
PACKAGE = (WORKFLOWS / "prebuild-package.yml").read_text()


def groups():
    defaults = dict(re.findall(r"^      (hosts|native):\n        type: string\n        default: '(.+)'$", PACKAGE, re.M))
    for block in CALLER.split("\njobs:")[1].split("\n  package-")[1:]:
        group, settings = block.split(":\n", 1)
        fields = dict(re.findall(r"^      ([a-z]+): (.+)$", settings, re.M))
        yield (group, fields["os"], fields["platform"],
               json.loads(fields.get("hosts", defaults["hosts"]).strip("'")),
               json.loads(fields.get("native", defaults["native"]).strip("'")))
