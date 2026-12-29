"""libraries/rights.json against what the compiler asks of each package.

Needs KSCRIPT_CATALOG. `lib add` says which packages need `service` or
`listen`. `write` and `edit` are asked for only where a program reaches the call,
so each has a program here that does.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DECLARED = json.loads((ROOT / "libraries/rights.json").read_text(encoding="utf-8"))
# A program that needs the right in the package.
PROGRAMS = {
    ("kscript/bucket", "write"): 'import "kscript/bucket" as bucket\n'
        'let done = bucket.open("a")->download("key", "file")\n',
    ("kscript/bucket", "edit"): 'import "kscript/bucket" as bucket\n'
        'let done = bucket.open("a")->downloadOver("key", "file")\n',
    ("kscript/client", "write"): 'import "kscript/client" as client\n'
        'let done = client.download("https://example.org/a", "file")\n',
    ("kscript/client", "edit"): 'import "kscript/client" as client\n'
        'let done = client.downloadOver("https://example.org/a", "file")\n',
}


def run(cli, app, env, *words):
    done = subprocess.run([cli, *words, "--json"], cwd=app, env=env, capture_output=True, text=True, timeout=120)
    return done.returncode, json.loads(done.stdout)


def check(cli, work):
    catalog = json.loads(Path(os.environ["KSCRIPT_CATALOG"]).read_bytes())["files"]
    env = dict(os.environ, KSCRIPT_HOME=str(work / "home"))
    slugs = sorted(key.split("/")[0].removeprefix("kscript-") for key in catalog
                   if key.startswith("kscript-") and key.endswith("/kscript.json"))
    def needs(slug):
        app = work / slug
        app.mkdir()
        code, reply = run(cli, app, env, "lib", "add", f"kscript/{slug}")
        assert code == 0, (slug, reply)
        # A tool, such as kscript/ide, is no dependency of a project.
        return reply["result"].get("needs", [])

    asked = {}
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        for items in pool.map(needs, slugs):
            for item in items:
                asked.setdefault(item["package"], set()).update(item["needs"])
    declared = {name: {right for right in rights if right in ("service", "listen")}
                for name, rights in DECLARED.items()}
    declared = {name: rights for name, rights in declared.items() if rights and name.removeprefix("kscript/") in slugs}
    assert asked == declared, {name: (sorted(asked.get(name, ())), sorted(declared.get(name, ())))
                               for name in asked.keys() | declared.keys() if asked.get(name) != declared.get(name)}

    others = {(name, right) for name, rights in DECLARED.items() for right in rights if right not in ("service", "listen")}
    assert others == set(PROGRAMS), others ^ set(PROGRAMS)
    for (name, right), program in PROGRAMS.items():
        app = work / f"{name.removeprefix('kscript/')}-{right}"
        app.mkdir()
        code, reply = run(cli, app, env, "lib", "add", name)
        assert code == 0, reply
        path = app / "kscript.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        line = manifest["dependencies"][name]
        line["service"] = True
        for wanted in (False, True):
            if wanted:
                line[right] = True
            path.write_text(json.dumps(manifest), encoding="utf-8")
            (app / "main.kscript").write_text(program, encoding="utf-8")
            code, reply = run(cli, app, env, "lib", "get")
            assert code == 0, reply
            # `lock` compiles the program, and every compiler asks the rights then.
            code, reply = run(cli, app, env, "lock", "main.kscript")
            if wanted:
                assert code == 0, (name, right, reply)
            else:
                assert code != 0 and reply["diagnostics"][0]["code"] == "KS_GRANT", (name, right, reply)
    print(f"Rights: {len(slugs)} packages, {len(DECLARED)} with rights")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        check(str(Path(sys.argv[1]).resolve()), Path(work).resolve())
