"""Every test file inside a package, and every example in the documentation of its functions.

`kscript test libraries` leaves out each package that libraries/kscript.json
names, as it does for the dependencies of any project. So each package is named
here, and a test file that did not run is an error. So is a package that no
next release of KScript would take, because the catalogue would leave it out
for ever.

A bad package does not end the run. The last lines name every bad one, and the
line that starts with `ecosystem-cases` gives each failure to the compiler's
check, which compares them with those of its main.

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
# Starts the line that tools/ecosystem.py of the compiler reads.
CASES = "ecosystem-cases "
# Output that is not the expected JSON, or none in time.
UNREADABLE = (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired)


def problem(package, name, file="", code=None):
    """A failure that no one test case of the package is."""
    return {"file": f"libraries/{package}/{file}", "name": name, "passed": False, "diagnostic": {"code": code}}


def unreadable(package, error):
    return problem(package, f"no readable result: {type(error).__name__}")


def code(case):
    return (case.get("diagnostic") or {}).get("code")


def served(kscript, service, package, refused, root):
    """These examples, as test files of an application with the package.

    Returns how many passed, the failures, and what the run printed.
    """
    name = package.name.removeprefix("kscript-")
    sources, origin = {}, {}
    for case in refused:
        at = case["diagnostic"]["example"]
        text = Path(at["file"]).read_bytes()[at["start"]:].decode("utf-8")
        body = text[text.index("{") + 1:text.index("\n}")]
        source = case["name"].partition(":")[2] + ".test.kscript"
        sources[source] = f'import "kscript/{name}" as {name}\n{body}\n'
        origin[source] = case["name"]
    app = application(root / name, [name], sources)
    proc = subprocess.run([kscript, "test", ".", "--service", service, "--json"], cwd=app,
                          capture_output=True, encoding="utf-8", timeout=120)
    result = json.loads(proc.stdout)["result"]
    ran = {Path(case["file"]).name for case in result["cases"]}
    # The application is in a folder of this run, so a failure is named by the package.
    problems = [problem(package.name, f'{origin.get(Path(case["file"]).name)}: {case["name"]}',
                        code=code(case)) for case in result["cases"] if not case["passed"]]
    problems += [problem(package.name, f"did not run with the service: {origin[source]}")
                 for source in sorted(sources.keys() - ran)]
    if not problems and (proc.returncode or result["failed"] or ran != sources.keys()):
        problems.append(problem(package.name, f"exit {proc.returncode} with the service"))
    return result["passed"], problems, proc


def tested(kscript, service, package, copy):
    """One package: how many tests and examples passed, its failures, and what the run printed."""
    files = sorted(package.glob("src/**/*.test.kscript"))
    proc = subprocess.run([kscript, "test", str(package), "--json"], cwd=copy,
                          capture_output=True, encoding="utf-8", timeout=120)
    document = json.loads(proc.stdout)
    # A package that only names tests in its text says it in the result.
    codes = {item["code"] for item in document.get("diagnostics", [])} | {document.get("result", {}).get("error")} - {None}
    if not files and codes == {"KS_TEST_EMPTY"}:
        return None
    result = document.get("result", {})
    cases = result.get("cases", [])
    failed = [case for case in cases if not case["passed"]]
    refused = [case for case in failed
               if case["name"].startswith("example:") and code(case) == "KS_GRANT"]
    problems = [case for case in failed if case not in refused]
    expected = SERVED.get(package.name, 0)
    if len(refused) != expected:
        problems += refused
        problems.append(problem(package.name, f"{len(refused)} examples ask the service, not {expected}"))
    if "cases" not in result:
        return 0, problems + [problem(package.name, "no test result", code=min(map(str, codes), default=None))], proc
    if service:
        if not refused:
            return 0, problems, proc
        # A red test of the package must not hide what fails only with the service.
        try:
            passed, more, with_service = served(kscript, service, package, refused, copy.parent)
        except UNREADABLE as error:
            passed, more, with_service = 0, [unreadable(package.name, error)], proc
        return passed, problems + more, with_service if more else proc
    ran = {Path(case["file"]).name for case in cases}
    problems += [problem(package.name, "test file did not run", file=path.name)
                 for path in files if path.name not in ran]
    if not problems and (result["failed"] != len(refused) or proc.returncode != (1 if refused else 0)):
        problems.append(problem(package.name, f"exit {proc.returncode}, {result['failed']} failed"))
    return result["passed"], problems, proc


def check_ranges(version):
    """Names each package that waits, and returns those that wait for no release to come."""
    problems = []
    for path in sorted(LIBRARIES.glob("kscript-*/kscript.json")):
        spec = json.loads(path.read_text(encoding="utf-8"))
        if "kscript" in spec and not satisfies(version, spec["kscript"]):
            print(f"{spec['name']} waits for kscript {spec['kscript']}, not in a catalogue for {version}")
            if not next_satisfies(version, spec["kscript"]):
                problems.append(problem(path.parent.name, f"no next release is in {spec['kscript']}"))
    return problems


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    context = json.loads(subprocess.check_output([kscript, "context", "--json"]))
    problems = check_ranges(context["result"]["version"])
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
            proc = None
            try:
                found = tested(kscript, service, package, copy)
                if found is None:
                    continue
                passed, bad, proc = found
            except UNREADABLE as error:
                passed, bad = 0, [unreadable(package.name, error)]
            total += passed
            problems += bad
            if not bad:
                print(f"{package.name}: {passed}", flush=True)
                continue
            print(f"{package.name}: FAILED", flush=True)
            for case in bad:
                print(f"  {case['name']} [{code(case)}]")
            if proc:
                print(proc.stdout[-4000:], proc.stderr[-1000:], sep="\n", flush=True)
    if not problems:
        print(f"{total} tests and examples passed")
        return 0
    names = sorted({case["file"].split("libraries/", 1)[-1].split("/")[0] for case in problems})
    print(f"Failed: {', '.join(names)}")
    # Last, and on one line: only a run that got to every package says it.
    print(CASES + json.dumps([{"file": case["file"], "name": case["name"], "diagnostic": {"code": code(case)}}
                              for case in problems]))
    return 1


if __name__ == "__main__":
    sys.exit(main())
