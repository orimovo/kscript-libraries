"""Run the locked example and the package tests on the VM and standalone."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


EXAMPLE = Path(__file__).resolve().parent
PACKAGES = EXAMPLE.parents[1] / "libraries"
sys.path.insert(0, str(EXAMPLE.parents[1] / "tests"))
from locks import committed  # noqa: E402


def check(kscript, root):
    app = root / "app"
    shutil.copytree(EXAMPLE, app)
    for name in ("kscript-csv", "kscript-query"):
        shutil.copytree(PACKAGES / name, app / name)

    env = dict(os.environ, KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")
    entry = app / "main.kscript"
    example = entry.read_text(encoding="utf-8")

    def cli(command, *args, error=None):
        run = subprocess.run([kscript, command, entry.name, *args, "--locked"],
                             cwd=app, env=env, capture_output=True, timeout=120)
        doc = json.loads(run.stdout)
        if error:
            assert run.returncode and doc["diagnostics"][0]["code"] == error, run
        else:
            assert run.returncode == 0, run
            return doc["result"]

    committed(kscript, app, "lock", entry.name, env=env)

    def both(name, expected):
        cli("check")
        actual = cli("run")["output"]
        assert actual == expected, (actual, expected)
        binary = root / (name + ".exe" if os.name == "nt" else name)
        cli("build", "--out", binary)
        run = subprocess.run([binary], cwd=root, env=env, capture_output=True, timeout=30)
        assert run.returncode == 0 and run.stdout.decode() == expected + "\n", run

    output = "tag=tea%2Ccoffee&tag=%E9%9B%AA&note="
    both("example", output)
    # Run assertions under the test entry's own lock after verifying the shipped example.
    entry = entry.rename(app / "example.test.kscript")
    subprocess.run([kscript, "lock", entry.name], cwd=app, env=env, check=True,
                   capture_output=True, timeout=120)
    entry.write_text(example + """
let sample = "tag=tea%2Ccoffee&tag=%E9%9B%AA&note="
assert(toCsv(sample) == 'tag,"tea,coffee"' + "\\r\\ntag,雪\\r\\nnote,")
assert(toQuery(toCsv(sample)) == sample)
assert(toCsv("tag=%FF") == null)
assert(toCsv("tag=%00") == null)
assert(toQuery(null) == null)
assert(toQuery('tag,"open') == null)
assert(toQuery("one,column,extra") == null)
assert(toQuery(toCsv("")) == "")
assert(toCsv("tag=tea+time") == "tag,tea+time")
let formData = toCsv("tag=tea+time&tag=%2B", form: true)
assert(formData == "tag,tea time\\r\\ntag,+")
assert(toQuery(formData, form: true) == "tag=tea+time&tag=%2B")
echo "passed"
""", encoding="utf-8")
    both("conversion", "passed")
    total = 0
    for name in ("csv", "query"):
        package = app / ("kscript-" + name)
        dep = cli("tree", "--why", "kscript/" + name)
        assert dep["origin"] == "local" and dep["effectiveGrants"] == [], dep
        # The lock covers package files and imports. Reuse those imports and
        # execute every named test after the example in the temporary entry.
        suites = (package / "src" / f"{name}.test.kscript").read_text(encoding="utf-8")
        header, body = suites.split("\n", 1)
        assert header == f'import "./index.kscript" as {name}'
        names = re.findall(r"^fn (test[A-Z]\w*)\(\)", body, re.MULTILINE)
        assert names
        total += len(names)
        entry.write_text(example + body + "\n".join(f"{n}()" for n in names) + '\necho "passed"\n', encoding="utf-8")
        both(name, "passed")

    for script, error in [
        ('echo hostRead("secret")', "KS_CALL"),
        ('echo csv.control("")', "KS_PRIVATE"),
        ('echo query.unescape("x", false)', "KS_PRIVATE"),
        ('echo csv.decode(42)', "KS_TYPE"),
        ('echo query.encode("x")', "KS_TYPE"),
    ]:
        entry.write_text(example + script + "\n", encoding="utf-8")
        cli("check", error=error)
    entry.write_text(example, encoding="utf-8")
    with (app / "kscript-query/src/index.kscript").open("a", encoding="utf-8") as file:
        file.write("\n// changed\n")
    cli("run", error="KS_LOCK_DRIFT")
    print(f"Locked example and {total} suites passed on VM and standalone without grants. "
          "Checked visibility, types, undeclared effects and lock drift.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        check(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
