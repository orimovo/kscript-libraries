"""Run with python3 -B tests/openapi.py /path/to/kscript /path/to/kscript-services."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from web import listening


TESTS = Path(__file__).resolve().parent
PACKAGE = TESTS.parent / "libraries" / "kscript-openapi"
SUFFIX = ".exe" if os.name == "nt" else ""
IMPORTS = '''import "./contract.kscript" as contract
import "kscript/openapi" as api
import "kscript/router" as router
let routes = contract.routes()
'''
INVALID = [
    'api.document(routes, " ", "1")',
    'api.document(routes, "Notes", "")',
    'api.routesJson([api.operation(router.get("/", "root"), "a"->repeat(513))])',
    'api.listing([api.operation(router.get("/../x", "bad"))])',
    'api.table([api.operation(router.get("/", "bad name"))])',
    'api.table([api.operation(router.get("/", "home"), status: 422)])',
    'api.routesJson([routes[0], api.operation(router.get("/", "show"))])',
    'api.document([routes[0], routes[0]], "Notes", "1")',
    'api.document([routes[0], api.operation(router.post("/teams/:team/notes/:other", "put"))], "Notes", "1")',
    'api.request(routes, "missing", {})',
    'api.request(routes, "home", {}, "bad")',
    'api.request(routes, "home", {extra: "a"})',
    'api.request(routes, "show", {team: "a"})',
    'api.request(routes, "show", {team: "a", id: 5})',
] + [
    f'api.request(routes, "show", {{team: "a", id: "{value}"}})'
    for value in ("new", "..", "a/b", "x?admin", "%2F", "")
]


def run(app, command, error=None):
    result = subprocess.run(command, cwd=app, capture_output=True, timeout=120)
    if error:
        assert result.returncode and error.encode() in result.stdout + result.stderr, result
    else:
        assert result.returncode == 0, result
    return result.stdout.decode("utf-8")


def project(root, name, cli):
    app = root / name
    app.mkdir()
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    manifest = json.loads(readme.split("```json\n")[1].split("\n```")[0])
    deps = manifest["dependencies"]
    if name == "client":
        deps["kscript/client"] = {"path": "kscript-client"}
        deps["kscript/service"] = {"path": "kscript-service"}
    for item in deps.values():
        shutil.copytree(PACKAGE.parent / item["path"], app / item["path"])
    shutil.copyfile(TESTS / "openapi-contract.kscript", app / "contract.kscript")
    config = app / "kscript.json"
    config.write_text(json.dumps(manifest), encoding="utf-8")
    if name == "client":
        shutil.copyfile(TESTS / "openapi-client.test.kscript", app / "main.test.kscript")
        run(app, [cli, "lock", "main.test.kscript"], "KS_GRANT")
        deps["kscript/client"]["service"] = True
        config.write_text(json.dumps(manifest), encoding="utf-8")
    return app


def programs(app, cli, name, source):
    (app / "main.test.kscript").write_text(source, encoding="utf-8")
    run(app, [cli, "lock", "main.test.kscript"])
    run(app, [cli, "check", "main.test.kscript", "--locked"])
    exe = app / (name + SUFFIX)
    run(app, [cli, "build", "main.test.kscript", "--out", exe, "--locked"])
    return [([cli, "run", "main.test.kscript"], ["--locked"]), ([exe], [])]


def unique(pairs):
    obj = dict(pairs)
    assert len(obj) == len(pairs), pairs
    return obj


def verify(output):
    *lines, rows, spec = output.split("\n")
    rows = json.loads(rows, object_pairs_hook=unique)
    spec = json.loads(spec, object_pairs_hook=unique)
    assert lines == [f"{row['method']} {row['path']} {row['name']}" for row in rows]
    assert [row["name"] for row in rows] == ["show", "home", "save", "preview", "remove", "form"]
    assert spec["openapi"] == "3.0.3"
    assert spec["info"] == {"title": 'Notes "},"paths":{}\n雪', "version": "1\\2\t3"}
    paths = spec["paths"]
    assert set(paths) == {"/", "/teams/{team}/notes/{id}", "/teams/{team}/notes/new"}
    assert paths["/"]["get"]["operationId"] == "home"
    path = paths["/teams/{team}/notes/{id}"]
    assert path["parameters"] == [
        {"name": name, "in": "path", "required": True, "schema": {"type": "string"}}
        for name in ("team", "id")
    ]
    assert set(path) == {"parameters", "get", "post", "head", "delete"}
    summary = 'Read "雪" \\ {assert(false)}' + "".join(map(chr, range(32)))
    assert path["get"]["summary"] == rows[0]["summary"] == summary
    assert "requestBody" not in path["get"]
    content = {"text/plain": {"schema": {"type": "string"}}}
    assert path["post"]["requestBody"] == {"required": False, "content": content}
    for row in rows:
        key = row["path"].replace(":team", "{team}").replace(":id", "{id}")
        operation = paths[key][row["method"].lower()]
        assert operation["operationId"] == row["name"]
        response = {"description": "Success"}
        if row["status"] != 204 and row["method"] != "HEAD":
            response["content"] = content
        assert operation["responses"] == {str(row["status"]): response}


def exports(root, cli):
    app = project(root, "exports", cli)
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    example = readme.split("```kscript\n")[1].split("\n```")[0]
    for command, flags in programs(app, cli, "example", example):
        out = run(app, command + flags)
        spec = json.loads(json.loads(out)["result"]["output"] if flags else out)
        assert spec["paths"]["/notes/{id}"]["post"]["operationId"] == "save"
    script = IMPORTS + "echo api.listing(routes)\necho api.routesJson(routes)\necho contract.document()\n"
    outputs = []
    for command, flags in programs(app, cli, "export", script):
        out = run(app, command + flags)
        outputs.append(json.loads(out)["result"]["output"] if flags else out.rstrip("\n"))
    assert outputs[0] == outputs[1]
    verify(outputs[0])
    graph = run(app, [cli, "tree", "main.test.kscript", "--why", "kscript/openapi", "--locked"])
    assert json.loads(graph)["result"]["effectiveGrants"] == []

    wildcard = IMPORTS + '''let files = [api.operation(router.get("/files/:rest*", "file"))]
assert(api.request(files, "file", {rest: "a/b"}).path == "/files/a/b")
assert(api.request(files, "file", {rest: ""}).path == "/files")
assert(api.request([api.operation(router.get("/:rest*", "all"))], "all", {rest: ""}).path == "/")
echo api.document(files, "Files", "1")
'''
    for command, flags in programs(app, cli, "wildcard", wildcard):
        out = run(app, command + flags)
        spec = json.loads(json.loads(out)["result"]["output"] if flags else out)
        item = spec["paths"]["/files/{rest}"]["parameters"][0]
        assert (item["name"], item["required"]) == ("rest", True) and item["description"], item

    cases = [(expression, "KS_THROW") for expression in INVALID] + [
        ('api.request([api.operation(router.get("/f/:rest*", "f"))], "f", {rest: "a/"})', "KS_THROW"),
        ('api.table([api.operation(router.get("/f/:x", "a")), api.operation(router.post("/f/:x*", "b"))])', "KS_THROW"),
        ('api.operation(router.route("TRACE", "/", "home"))', "KS_ENUM"),
        ('api.table([router.get("/", "home")])', "KS_FIELD"),
    ]
    for index, (expression, code) in enumerate(cases):
        for command, flags in programs(app, cli, f"bad{index}", IMPORTS + "echo " + expression):
            run(app, command + flags, code)
    for expression, code in [('api.operation("GET")', "KS_TYPE"), ('api.describe(routes[0])', "KS_PRIVATE"),
                             ('hostRead("secret")', "KS_CALL")]:
        (app / "main.test.kscript").write_text(IMPORTS + "echo " + expression, encoding="utf-8")
        run(app, [cli, "check", "main.test.kscript", "--locked"], code)
    (app / "main.test.kscript").write_text(script, encoding="utf-8")
    with (app / PACKAGE.name / "src/index.kscript").open("a", encoding="utf-8") as output:
        output.write("\n// altered\n")
    run(app, [cli, "run", "main.test.kscript", "--locked"], "KS_LOCK_DRIFT")
    print(f"OpenAPI exports and {len(cases)} rejected inputs passed on locked VM and standalone.", flush=True)


def round_trip(root, cli, provider):
    server = project(root, "server", cli)
    client = project(root, "client", cli)
    service = root / ("kscript-services" + SUFFIX)
    shutil.copy2(provider, service)
    config = root / "kscript-services.json"
    config.touch(mode=0o600)
    src = (TESTS / "openapi-server.test.kscript").read_text(encoding="utf-8")
    template = (TESTS / "openapi-client.test.kscript").read_text(encoding="utf-8")
    for index, (command, flags) in enumerate(programs(server, cli, "site", src)):
        with listening(command + ["--serve", "--listen", "127.0.0.1:0"] + flags, server) as (proc, address):
            port = str(address[1])
            config.write_text(json.dumps({"origins": ["http://127.0.0.1:" + port]}), encoding="utf-8")
            source = template.replace("TEST_PORT", port)
            call, lock = programs(client, cli, f"client{index}", source)[index]
            run(client, call + lock, "KS_GRANT")
            run(client, call + ["--service", service] + lock)
            assert proc.poll() is None
    print("OpenAPI client and server round trips passed on locked VM and standalone.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")
        cli = args.kscript.resolve(strict=True)
        exports(root, cli)
        round_trip(root, cli, args.provider.resolve(strict=True))
