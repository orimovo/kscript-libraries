"""Say which KScript a catalogue works with, from a compile check with the newest release.

    python3 -B tools/works_with.py CATALOGUE_FOLDER --release 0.22.1 --kscript /path/to/kscript

Prints `kscript=>=0.22.1` when that release compiles every library of the
catalogue, and `kscript=>0.22.1` when it does not, or when the check could not
run. `kscript update` of a release outside that range keeps the libraries it
has. This proves that the libraries compile with the release, not that they
behave: other-kscript.yml reports behaviour, and stops nothing.

The release is built from its tag without a publisher key. A published binary
refuses a catalogue that is not signed yet. The check never fails a run.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

CATALOG = "kscript-libraries-v1.json"
RIGHTS = "kscript-rights-v1.json"
EDITOR = "kscript-ide.vsix"
# Loaded by the CLI as its own tool: `--verify-libraries` compiles it.
TOOLS = {"kscript/mcp"}
# The forms that go into a path or into a line that GitHub reads.
NAME = re.compile(r"kscript/[a-z0-9]+(-[a-z0-9]+)*")
KEY = re.compile(r"kscript-[a-z0-9]+(-[a-z0-9]+)*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)+")
CODE = re.compile(r"KS_[A-Z0-9_]+")


class NotRun(Exception):
    """Nothing is known of the libraries."""


def reply(kscript, args, cwd, env):
    """The codes of a failed command, or none when it passed."""
    try:
        done = subprocess.run([kscript, *args], cwd=cwd, env=env, capture_output=True, encoding="utf-8", timeout=120)
        if done.returncode == 0:
            return []
        codes = [item["code"] for item in json.loads(done.stdout)["diagnostics"]]
        if not all(CODE.fullmatch(code) for code in codes):
            raise ValueError("Not a diagnostic code")
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        raise NotRun(f"kscript {args[0]}: {type(error).__name__}") from error
    # A published binary, or a broken setup: nothing was compiled.
    if not codes or set(codes) & {"KS_CATALOG", "KS_CATALOG_SIGNATURE", "KS_IDE_INTEGRITY", "KS_USAGE"}:
        raise NotRun(f"kscript {args[0]}: {', '.join(codes) or 'no diagnostic'}")
    return codes


def check(folder, kscript):
    """The libraries of the catalogue that this KScript does not compile."""
    catalogue = (folder / CATALOG).resolve()
    files = json.loads(catalogue.read_bytes())["files"]
    rights = json.loads((folder / RIGHTS).read_bytes())["packages"] if (folder / RIGHTS).is_file() else {}
    with tempfile.TemporaryDirectory() as directory:
        app = Path(directory)
        env = {key: value for key, value in os.environ.items() if not key.startswith("KSCRIPT_")}
        env |= {"KSCRIPT_CATALOG": str(catalogue), "KSCRIPT_HOME": str(app / "home")}
        # The CLI reads the editor extension beside itself.
        (app / "bin").mkdir()
        kscript = shutil.copy(kscript, app / "bin")
        if (folder / EDITOR).is_file():
            shutil.copy(folder / EDITOR, app / "bin")
        names = {}
        for key, text in files.items():
            if not key.startswith("kscript-"):
                continue
            # Never a path out of the folder of the application.
            if not KEY.fullmatch(key):
                raise NotRun("the catalogue holds a file with an unsafe name")
            (app / key).parent.mkdir(parents=True, exist_ok=True)
            (app / key).write_text(text, encoding="utf-8", newline="")
            if key.endswith("/kscript.json"):
                name = json.loads(text)["name"]
                if not isinstance(name, str) or not NAME.fullmatch(name):
                    raise NotRun("the catalogue holds a package with a name of another form")
                names[name] = key.removesuffix("/kscript.json")
        if not names:
            raise NotRun("the catalogue holds no library")
        dependencies = {name: {"path": path} | {right: True for right in rights.get(name, {}).get("rights", [])}
                        for name, path in names.items()}
        (app / "kscript.json").write_text(json.dumps(dict(schemaVersion=1, dependencies=dependencies)),
                                          encoding="utf-8")
        failed = {}
        if codes := reply(kscript, ["--verify-libraries"], app, env):
            failed["the built-in tools"] = codes
        for name in sorted(set(names) - TOOLS):
            # Only a test may import a library for tests.
            file = "main.test.kscript" if name.startswith("kscript/test-") else "main.kscript"
            (app / file).write_text(f'import "{name}" as library\n', encoding="utf-8")
            if codes := reply(kscript, ["check", file, "--json"], app, env):
                failed[name] = codes
            (app / file).unlink()
    return failed


def judge(folder, release, kscript):
    """The range, and the warning that goes with a release that is left out."""
    later = f">{release}"
    try:
        if not kscript or not Path(kscript).is_file():
            raise NotRun(f"there is no KScript {release} to check with")
        failed = check(folder, Path(kscript).resolve())
    except (NotRun, OSError, ValueError, KeyError) as error:
        said = " ".join(str(error).split())
        return later, (f"::warning title=KScript {release} was not checked::{said}. The catalogue says {later}, "
                       f"so `kscript update` of {release} takes no newer libraries. Repair the check.")
    if not failed:
        return f">={release}", None
    listed = "; ".join(f"{name} ({', '.join(codes[:2])})" for name, codes in failed.items())
    return later, (f"::warning title=These libraries need a KScript after {release}::{listed}. "
                   f"`kscript update` of {release} takes no newer libraries.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--release", required=True)
    parser.add_argument("--kscript", default="", help="Built from the tag of the release, without a publisher key")
    args = parser.parse_args(argv)
    value, warning = judge(args.folder, args.release, args.kscript)
    if warning:
        print(warning, file=sys.stderr)
    print(f"kscript={value}")


if __name__ == "__main__":
    main()
