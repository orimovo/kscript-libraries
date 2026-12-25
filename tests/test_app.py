"""kscript/test-app: a test asks the app of its project, and kscript/test shows both values of a failed check.

Run with python3 -B tests/test_app.py /path/to/kscript [SERVICE]. Loopback only.
With the service program it signs a made-up person in instead.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile

from local_packages import LIBRARIES, ROOT, application, drop_range
from web import listening

EDGE = '''import "kscript/test" as test
import "kscript/test-app" as app

fn testReply() {
    let reply = app.get("/people", headers: {"Accept": "text/html", "X-Note": 7})
    test.contains(reply->header("Content-Type") ?? "none", "application/json")
    test.equal(reply->header("nothing"), null)
    test.equal(reply.bytes->utf8Text(), reply.body)
}
fn testAnswers() {
    test.equal(app.post("/people", "tea").status, 422)
    test.equal(app.delete("/people").status, 405)
    test.equal(app.request("HEAD", "/people").body, "")
}
fn testValues() { test.equal(app.get("/people").status, 500) }
fn badLine() { app.get("/people", headers: {"X-Note": "a\\r\\nHost: other"}) }
fn testHeaderLine() { badLine() }
fn testHeaderName() { app.get("/people", headers: {"X Note": "a"}) }
fn testPathLine() { app.get("/people HTTP/1.1\\r\\nX: y") }
fn testPath() { app.get("people") }
fn testMethod() { app.request("GET /people", "/") }
fn testTwoBodies() { app.post("/people", "tea", json: {a: 1}) }
'''
REFUSED = {"testHeaderLine", "testHeaderName", "testPathLine", "testPath", "testMethod", "testTwoBodies"}

# A visitor and a test send each of these, and get the same answer.
CHECKED = '''import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

struct Person { name: string with { max: 5 }, key?: hidden string }
fn known(request: http.Request): bool => request->header("X-User") == "ann"
fn secret(): string => "secret"
fn add(person: Person): web.Response => routes.json(person->toJson())
fn raw(request: http.Request): web.Response => routes.text(request.body)
fn see(request: http.Request): web.Response => routes.json(request.headers->toJson())
fn broken(): string => throw Broken(message: "no")
fn cookie(): web.Response => routes.text("set")->addCookie({name: "s", value: "abc", maxAge: 60})

routes {
    get("/mine", secret)->use(known)
    group("/staff", use: known) { get("/list", secret) }
    post("/people", add)
    post("/raw", raw)->bodyLimit(8)
    get("/see", see)
    get("/broken", broken)
    get("/cookie", cookie)
}
'''
JSON, FORM = {"Content-Type": "application/json"}, {"Content-Type": "application/x-www-form-urlencoded"}
REQUESTS = [
    ("GET", "/mine", {}, "", 403),
    ("GET", "/mine", {"X-User": "bob"}, "", 403),
    ("GET", "/mine", {"X-User": "ann"}, "", 200),
    ("GET", "/staff/list", {}, "", 403),
    ("GET", "/staff/nothing", {}, "", 404),
    ("POST", "/people", JSON, '{"name":"Bob"}', 200),
    ("POST", "/people", JSON, '{"name":"Bobbette"}', 422),
    ("POST", "/people", JSON, "{", 400),
    ("POST", "/people", {}, '{"name":"Bob"}', 422),
    ("POST", "/people", FORM, "name=Bob&key=x", 200),
    ("POST", "/raw", {}, "12345678", 200),
    ("POST", "/raw", {}, "123456789", 413),
    ("POST", "/raw", {"Content-Length": "3"}, "tea", 400),
    ("POST", "/raw", {"Transfer-Encoding": "chunked"}, "tea", 400),
    ("POST", "/raw", {"Expect": "100-continue"}, "tea", 417),
    ("DELETE", "/people", {}, "", 405),
    ("TRACE", "/see", {}, "", 405),
    ("HEAD", "/see", {}, "", 200),
    ("GET", "/see", {"Host": "a b"}, "", 400),
    ("GET", "/see", {"X-User": "a", "x-user": "b"}, "", 400),
    ("GET", "/see", {"X-Long": "a" * 9000}, "", 431),
    ("GET", "/see", {"Cookie": "a=b"}, "", 200),
    ("GET", "/s%65e", {}, "", 400),
    ("GET", "/../see", {}, "", 400),
    ("GET", "/broken", {}, "", 500),
    ("GET", "/cookie", {}, "", 200),
]

SECRET = "s3cr3tvalue"
HELPERS = f'''import "kscript/test" as test
import "kscript/test-app" as app
import "acme/key" as env

struct Login {{ name: string = "ann", key?: hidden string }}
struct Vault {{ owner: string = "ann", code?: private string }}
type Pin with [string] {{ hidden: true, max: 4 }}
fn key(): hidden string => "{SECRET}"
fn login(): Login => Login(key: key())
fn refused() => throw Refused(message: "no", key: key())
'''
# One failed check each. None may show the secret.
FAILURES = {
    "Plain": "test.equal(key(), null)",
    "Text": 'test.equal("x", key())',
    "List": "test.equal([key()], null)",
    "Struct": "test.equal(login(), null)",
    "StructList": "test.equal({all: [login()]}, null)",
    "TwoStructs": 'test.equal(login(), Login(key: "x"))',
    "Null": 'test.equal(Login(), Login(name: "bo"))',
    "Private": f'test.equal(Vault(code: "{SECRET}"), null)',
    "Type": "let pin: Pin = key()\n    test.equal(pin, null)",
    "Error": "let e = refused() catch Refused => err\n    test.equal(e, null)",
    "Thrown": "refused()",
    "Different": "test.different(key(), 1)",
    "Contains": 'test.contains(key(), "x")',
    "Part": 'test.contains("x", key())',
    "Starts": 'test.startsWith(key(), "x")',
    "Ends": 'test.endsWith("x", key())',
    "Environment": "test.equal(env.key(), null)",
    "Json": 'test.equal(app.post("/login", json: login()).body, "")',
    "Revealed": 'test.equal(app.post("/login", json: {key: key()->reveal()}).body, "")',
    "Header": 'app.get("/", headers: {"X-Key": key()})',
    "Path": "let path: any = key()\n    app.get(path)",
}
KEEPS = '''import "kscript/routes" as routes
struct Login { name: string = "ann", key?: hidden string }
fn keep(login: Login): string {
    echo login
    return "kept"
}
routes { post("/login", keep) }
'''


def guide():
    """The programs and the commands of the README."""
    text = (LIBRARIES / "kscript-test-app/README.md").read_text(encoding="utf-8")
    code = re.findall(r"^```kscript\n(.*?)^```$", text, re.M | re.S)
    assert len(code) == 2, code
    lines = "".join(re.findall(r"^```sh\n(.*?)^```$", text, re.M | re.S)).splitlines()
    return code, [line.split()[1:] for line in lines]


def project(root):
    """The example of the guide, with its packages."""
    root.mkdir()
    code, commands = guide()
    # Each package of the test is one that the guide adds.
    assert set(re.findall(r'^import "([^"]+)"', code[1], re.M)) == {c[2] for c in commands if c[:2] == ["lib", "add"]}
    deps, pending = {}, re.findall(r'^import "([^"]+)"', "".join(code), re.M)
    while pending:
        name = pending.pop()
        if name in deps:
            continue
        folder = LIBRARIES / name.replace("/", "-")
        shutil.copytree(folder, root / folder.name)
        # The compiler of the tests has what the package waits for.
        drop_range(root / folder.name / "kscript.json")
        deps[name] = {"path": folder.name}
        pending.extend(json.loads((folder / "kscript.json").read_text(encoding="utf-8"))["dependencies"])
    deps["kscript/routes"]["listen"] = True
    manifest = {"schemaVersion": 1, "main": "main.kscript", "dependencies": deps}
    (root / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "main.kscript").write_text(code[0], encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests/people.test.kscript").write_text(code[1], encoding="utf-8")
    (root / "tests/edge.test.kscript").write_text(EDGE, encoding="utf-8")


def check(kscript, root):
    env = dict(os.environ, KSCRIPT_HOME=str(root.parent / "home"))
    env.pop("KSCRIPT_ENV", None)

    def cli(*args):
        proc = subprocess.run([kscript, *args], cwd=root, env=env, capture_output=True, timeout=120)
        return json.loads(proc.stdout)

    def cases(path):
        return {c["name"]: c for c in cli("test", path, "--locked", "--json")["result"]["cases"]}

    locks = [args for args in guide()[1] if args[0] == "lock"]
    for args in locks:
        reply = cli(*args)
        assert not reply.get("diagnostics"), (args, reply)
    example = cases("tests/people.test.kscript")
    assert len(example) == 3 and all(c["passed"] for c in example.values()), example
    edge = cases("tests/edge.test.kscript")
    failed = {name for name, case in edge.items() if not case["passed"]}
    assert failed == REFUSED | {"testValues"}, edge
    for name in REFUSED:
        # Refused before the app was asked.
        assert edge[name]["diagnostic"]["code"] == "KS_THROW" and not edge[name].get("requests"), edge[name]
    values = edge["testValues"]["diagnostic"]
    assert (values["expected"], values["actual"]) == ("500", "200"), values
    print("A test asked the app of its project, and both values of a failed check were reported")


def run_tests(kscript, root, sources, extra=(), env=None):
    """The cases of these test files, by name."""
    env = dict(env or os.environ, KSCRIPT_HOME=str(root.parent / "home"))
    env.pop("KSCRIPT_ENV", None)
    (root / "tests").mkdir(exist_ok=True)
    for name, text in sources.items():
        (root / "tests" / name).write_text(text, encoding="utf-8")

    def cli(*args):
        return subprocess.run([kscript, *args], cwd=root, env=env, capture_output=True, timeout=120)

    for args in (["lock"], ["lock", "--env", "dev"], ["lock", "--tests"]):
        proc = cli(*args)
        assert proc.returncode == 0, proc.stdout
    proc = cli("test", *extra, "--json")
    shown = proc.stdout + proc.stderr + cli("test", *extra).stdout
    return {case["name"]: case for case in json.loads(proc.stdout)["result"]["cases"]}, shown.decode()


def literal(value):
    return json.dumps(value).replace("{", "\\{")


def check_same_answers(kscript, root):
    """What a test is told is what a visitor gets."""
    application(root, ["routes", "test-app"], {"main.kscript": CHECKED})
    source = 'import "kscript/test-app" as app\n'
    for index, (method, path, headers, body, _) in enumerate(REQUESTS):
        fields = ", ".join(f"{literal(name)}: {literal(value)}" for name, value in headers.items())
        source += (f"fn test_{index}() {{\n    let reply = app.request({literal(method)}, {literal(path)}, "
                   f"{literal(body)}, headers: {{{fields}}})\n"
                   "    echo {status: reply.status, headers: reply.headers, body: reply.body}->toJson()\n}\n")
    cases, _ = run_tests(kscript, root, {"same.test.kscript": source})
    with listening([kscript, "serve", "main.kscript", "--port", "0", "--locked"], root) as (_, address):
        for index, (method, path, headers, body, status) in enumerate(REQUESTS):
            case = cases[f"test_{index}"]
            told = json.loads(case["output"])
            lines = [f"{method} {path} HTTP/1.1", *(f"{name}: {value}" for name, value in headers.items())]
            if "Host" not in headers:
                lines.append("Host: localhost")
            if body or method != "GET":
                lines.append(f"Content-Length: {len(body)}")
            with socket.create_connection(address, timeout=20) as visitor:
                visitor.sendall(("\r\n".join(lines) + "\r\n\r\n" + body).encode())
                answer = b"".join(iter(lambda: visitor.recv(65536), b"")).decode()
            head, _, text = answer.partition("\r\n\r\n")
            first, *rows = head.split("\r\n")
            fields = sorted([row.partition(":")[0].lower(), row.partition(":")[2].strip()] for row in rows)
            assert int(first.split()[1]) == status, (method, path, answer[:400])
            assert (told["status"], sorted(told["headers"]), told["body"]) == (status, fields, text), (told, answer[:400])
    print(f"{len(REQUESTS)} requests of a test got the answer of a visitor")


def check_secrets(kscript, root):
    """No failed check shows a hidden value, and a long one is cut."""
    application(root, ["routes", "test", "test-app"], {"main.kscript": KEEPS})
    package = root / "acme-key"
    (package / "src").mkdir(parents=True)
    (package / "src/index.kscript").write_text('export fn key(): hidden string? => hostEnv("SHOP_KEY")', encoding="utf-8")
    (package / "kscript.json").write_text(json.dumps({
        "schemaVersion": 1, "name": "acme/key", "kind": "library", "version": "1.0.0",
        "exports": {".": "src/index.kscript"}, "dependencies": {}, "capabilities": []}), encoding="utf-8")
    path = root / "kscript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["dependencies"]["acme/key"] = {"path": package.name, "host": ["env:SHOP_KEY"]}
    path.write_text(json.dumps(data), encoding="utf-8")
    # A file each: the compiler refuses some of them.
    sources = {f"{name.lower()}.test.kscript": f"{HELPERS}fn test{name}() {{\n    {body}\n}}\n"
               for name, body in FAILURES.items()}
    long = "a" * 5000
    sources["long.test.kscript"] = f'import "kscript/test" as test\nfn testLong() {{ test.contains("{long}", "b") }}\n'
    cases, shown = run_tests(kscript, root, sources, ["--read-env", "SHOP_KEY"], dict(os.environ, SHOP_KEY=SECRET))
    assert len(cases) == len(sources) and not any(case["passed"] for case in cases.values()), cases
    for name in ("Plain", "Struct", "StructList", "Private", "Error", "Environment", "Json", "Revealed"):
        assert cases[f"test{name}"]["diagnostic"]["actual"], cases[f"test{name}"]
    # The source line of the check stands in the report, so look at everything else.
    values = [line for line in shown.splitlines() if "test.equal(Vault(" not in line and "fn key()" not in line]
    assert SECRET not in "\n".join(values), [line for line in values if SECRET in line]
    assert 2000 <= len(cases["testLong"]["diagnostic"]["actual"]) <= 2001 and long[:2001] not in shown
    print(f"{len(FAILURES)} failed checks showed no secret")


def check_silent(kscript, root):
    """An app that ends without an answer fails the test in the words of the package."""
    application(root, ["http", "test-app"], {"main.kscript": 'import "kscript/http" as http\nlet request = http.receive()\n'})
    data = json.loads((root / "kscript.json").read_text(encoding="utf-8"))
    data["dependencies"]["kscript/http"]["listen"] = True
    (root / "kscript.json").write_text(json.dumps(data), encoding="utf-8")
    source = 'import "kscript/test-app" as app\nfn testSilent() { app.get("/") }\n'
    cases, _ = run_tests(kscript, root, {"silent.test.kscript": source})
    assert cases["testSilent"]["diagnostic"]["code"] == "KS_THROW", cases


# examples/accounts in a test: the proof of a form, its origin, its session and who is signed in.
PERSON = '''import "kscript/test" as test
import "kscript/test-app" as app

const site = "https://accounts.example.test"
fn open(cookie: string = ""): app.Reply {
    return app.get("/", headers: {"Host": "accounts.example.test", "Sec-Fetch-Site": "none", "Cookie": cookie == "" ? "none=1" : cookie})
}
fn send(path: string, csrf: string, cookie: string, origin: string): app.Reply {
    let body = "csrf={csrf}&address=jo%40example.test&password=fixture+passphrase+only"
    return app.post(path, body, headers: {"Host": "accounts.example.test", "Sec-Fetch-Site": "same-origin", "Origin": origin,
        "Content-Type": "application/x-www-form-urlencoded", "Cookie": cookie})
}
fn cookie(reply: app.Reply): string => (reply->header("Set-Cookie") ?? "")->split(";")[0]
fn proof(reply: app.Reply): string => reply.body->split('name="csrf" value="')[1]->slice(0, 64)

fn testSignIn() {
    let guest = open()
    let other = open()
    test.equal(send("/register", proof(guest), "none=1", site).status, 403)
    test.equal(send("/register", proof(other), cookie(guest), site).status, 403)
    test.equal(send("/register", proof(guest), cookie(guest), "https://elsewhere.test").status, 403)
    test.equal(send("/register", proof(guest), cookie(guest), site).status, 202)
    let signed = send("/login", proof(guest), cookie(guest), site)
    test.equal(signed.status, 200)
    test.contains(open(cookie(signed)).body, "jo@example.test")
    // The next request is nobody's again, and so is the session of the guest.
    test.expect(not open().body->contains("jo@example.test"))
    test.expect(not open(cookie(guest)).body->contains("jo@example.test"))
}
fn testNobody() { test.expect(not open().body->contains("jo@example.test")) }
'''


def check_sign_in(kscript, root, service):
    """A session only lives in the cookie that a test sends. The configured data is not touched."""
    example = {path.name: path.read_text(encoding="utf-8") for path in (ROOT / "examples/accounts").glob("*.kscript")}
    application(root, ["auth", "http", "html", "routes", "web", "test", "test-app"], example)
    path = root / "kscript.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["http"] = {"referrerPolicy": ["same-origin"]}
    data["dependencies"]["kscript/auth"]["service"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    provider = root.parent / "provider"
    provider.mkdir(mode=0o700)
    program = Path(shutil.copy2(service, provider))
    real = provider / "real.sqlite"
    config = provider / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"identity": str(real)}), encoding="utf-8")
    cases, _ = run_tests(kscript, root, {"person.test.kscript": PERSON}, ["--service", str(program), "--temp-data"])
    assert len(cases) == 2 and all(case["passed"] for case in cases.values()), cases
    assert not real.exists()
    print("A test signed a person in, and no other request was theirs")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("service", type=Path, nargs="?")
    args = parser.parse_args()
    cli_path = args.kscript.resolve(strict=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve() / "app"
        if args.service:
            check_sign_in(cli_path, root, args.service.resolve(strict=True))
            raise SystemExit
        project(root)
        check(cli_path, root)
        for step in (check_same_answers, check_secrets, check_silent):
            step(cli_path, root.parent / step.__name__)
