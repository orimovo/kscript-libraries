"""Every test file inside a package, and every example in the documentation of its functions.

`kscript test libraries` leaves out each package that libraries/kscript.json
names, as it does for the dependencies of any project. So each package is named
here, and a test file that did not run is an error. So is a package that no
next release of KScript would take, because the catalogue would leave it out
for ever.

Run with python3 -B tests/library_examples.py /path/to/kscript. With
/path/to/kscript-services behind it, it runs only the examples that ask that
program: a package under test may not ask it, an application may.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from local_packages import LIBRARIES, ROOT, application, drop_range

sys.path.insert(0, str(ROOT / "tools"))
from compiler_range import next_satisfies, satisfies  # noqa: E402

# How many examples of a package ask the service, and so are refused without it.
SERVED = {"kscript-ai": 4, "kscript-mail": 1}


def served(kscript, service, package, refused, root):
    """These examples, as test files of an application with the package."""
    name = package.name.removeprefix("kscript-")
    sources = {}
    for case in refused:
        at = case["diagnostic"]["example"]
        text = Path(at["file"]).read_bytes()[at["start"]:].decode("utf-8")
        body = text[text.index("{") + 1:text.index("\n}")]
        sources[case["name"].partition(":")[2] + ".test.kscript"] = f'import "kscript/{name}" as {name}\n{body}\n'
    app = application(root / name, [name], sources)
    proc = subprocess.run([kscript, "test", ".", "--service", service, "--json"], cwd=app,
                          capture_output=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, (package.name, proc.stdout[-4000:], proc.stderr[-1000:])
    result = json.loads(proc.stdout)["result"]
    ran = {Path(case["file"]).name for case in result["cases"]}
    assert result["failed"] == 0 and ran == sources.keys(), (package.name, ran)
    return result["passed"]


def check_ranges(version):
    """Names each package that waits, and refuses one that waits for no release to come."""
    for path in sorted(LIBRARIES.glob("kscript-*/kscript.json")):
        spec = json.loads(path.read_text(encoding="utf-8"))
        if "kscript" in spec and not satisfies(version, spec["kscript"]):
            print(f"{spec['name']} waits for kscript {spec['kscript']}, not in a catalogue for {version}")
            assert next_satisfies(version, spec["kscript"]), spec["name"]


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    context = json.loads(subprocess.check_output([kscript, "context", "--json"]))
    check_ranges(context["result"]["version"])
    total, service = 0, None
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp).resolve() / "libraries"
        shutil.copytree(LIBRARIES, copy)
        for path in copy.glob("*/kscript.json"):
            drop_range(path)
        if sys.argv[2:]:
            service = shutil.copy2(Path(sys.argv[2]).resolve(), copy.parent)
            settings = copy.with_name("kscript-services.json")
            settings.touch(mode=0o600)
            settings.write_text("{}", encoding="utf-8")
        packages = sorted(path.parent for path in copy.glob("kscript-*/kscript.json"))
        assert SERVED.keys() <= {package.name for package in packages}
        for package in packages:
            if service and package.name not in SERVED:
                continue
            files = sorted(package.glob("src/**/*.test.kscript"))
            proc = subprocess.run([kscript, "test", str(package), "--json"], cwd=copy,
                                  capture_output=True, encoding="utf-8", timeout=120)
            document = json.loads(proc.stdout)
            # A package that only names tests in its text says it in the result.
            codes = {item["code"] for item in document.get("diagnostics", [])} | {document.get("result", {}).get("error")} - {None}
            if not files and codes == {"KS_TEST_EMPTY"}:
                continue
            result = document.get("result", {"cases": []})
            refused = [case for case in result["cases"] if not case["passed"] and case["name"].startswith("example:")
                       and case["diagnostic"]["code"] == "KS_GRANT"]
            assert len(refused) == SERVED.get(package.name, 0), (package.name, proc.stdout[-4000:], proc.stderr[-1000:])
            if service:
                total += served(kscript, service, package, refused, copy.parent)
                continue
            assert proc.returncode == (1 if refused else 0), (package.name, proc.stdout[-4000:], proc.stderr[-1000:])
            ran = {Path(case["file"]).name for case in result["cases"]}
            assert result["failed"] == len(refused) and {path.name for path in files} <= ran, (package.name, ran)
            total += result["passed"]
            print(f"{package.name}: {result['passed']}", flush=True)
    print(f"{total} tests and examples passed")


if __name__ == "__main__":
    main()
