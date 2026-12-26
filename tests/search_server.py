"""Run with python3 -B tests/search_server.py /path/to/kscript /path/to/kscript-services [--real]

kscript/search-server against a loopback server of this test, which keeps what it
was asked. With --real also against the pinned Meilisearch image, in Docker.
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
KEY = "test-key-0123456789abcdef"
# Texts that would open the filter if a quote or a backslash ended its quotes.
TRICK = 'x" OR pages > 0 OR shelf = "'
SLASH = 'a\\" OR pages > 0 OR shelf = "\\'
BACK = "b\\c"
MAIN = r"""import "kscript/search-server" as searchserver

struct Book { id: int, title: string, shelf: string, pages: int, code: hidden string }

let books = searchserver.index("books", url: ORIGIN + "/", key: KEY, timeout: 10s)

fn done(books: searchserver.Index, id: int) {
    var task = books->task(id)
    while task.status == "enqueued" or task.status == "processing" { task = books->task(id) }
    if task.status != "succeeded" => throw Failed "{task.status} {task.error}"
}
fn ids(found: searchserver.Found): list => found.hits->map(fn(hit) => hit.id)

echo books
done(books, books->configure(searchable: ["title"], filterable: ["pages", "shelf"], sortable: ["pages"]))
let rows = [
    Book(id: 1, title: "Dune", shelf: "a", pages: 412, code: "hush"),
    Book(id: 2, title: "Emma", shelf: BACK, pages: 474, code: "hush"),
    Book(id: 3, title: "Dune Messiah", shelf: TRICK, pages: 256, code: "hush")
]
done(books, books->put(rows) ?? 0)
echo books->put([])
echo ids(books->find("Mesiah"))
echo ids(books->find("dune", sort: ["pages:desc"]))
echo ids(books->find(null, filter: "pages > ? AND shelf IN ?", values: [400, ["a", "c"]]))
echo ids(books->find("", filter: "shelf = ?", values: [TRICK]))
echo ids(books->find("", filter: "shelf = ?", values: [SLASH]))
let second = books->find("", sort: ["pages:asc"], limit: 2, page: "2")
echo "{ids(second)} {second.total} {second.page}/{second.lastPage} {second.hasMore}"
echo books->find("emma", page: "-1 OR 1").page
echo ids(books->find("", filter: "shelf = ?", values: [BACK]))
echo ids(books->find("", filter: "shelf = ?", values: [" A "]))
echo books->status().documents
done(books, books->forget(2))
echo books->status().documents
done(books, books->fill([rows[1]]) ?? 0)
echo ids(books->find(""))
done(books, books->clear())
echo books->status().documents

fn refused(books: searchserver.Index, what: string): string {
    if what == "key" { let done = books->find("x") catch searchserver.SearchServerError => return "{err.code} {err.status}" }
    if what == "filter" { let done = books->find("x", filter: "pages > ?") catch searchserver.SearchServerError => return err.code }
    if what == "values" { let done = books->find("x", values: [1]) catch searchserver.SearchServerError => return err.code }
    if what == "sort" { let done = books->find("x", sort: ["pages:asc,title:desc"]) catch searchserver.SearchServerError => return err.code }
    if what == "id" { let done = books->forget("1/../../keys") catch searchserver.SearchServerError => return err.code }
    if what == "map" { let done = books->find("x", filter: "shelf = ?", values: [{a: 1}]) catch searchserver.SearchServerError => return err.code }
    if what == "single" { let done = books->find("x", filter: "shelf = '?'", values: ["a"]) catch searchserver.SearchServerError => return err.code }
    if what == "double" { let done = books->find("x", filter: "shelf = \"?\"", values: ["a"]) catch searchserver.SearchServerError => return err.code }
    if what == "escaped" { let done = books->find("x", filter: "shelf = \"\\?\"", values: ["a"]) catch searchserver.SearchServerError => return err.code }
    if what == "long" { let done = books->find("x", filter: "shelf = ?", values: ["\\"->repeat(600000)]) catch searchserver.SearchServerError => return err.code }
    if what == "many" {
        var many: list<string> = []
        for i in 0..100 { many = many->push("x"->repeat(1000)) }
        let done = books->find("x", filter: "shelf IN ?", values: [many]) catch searchserver.SearchServerError => return err.code
    }
    if what == "null" { let done = books->forget(null) catch searchserver.SearchServerError => return err.code }
    return "answered"
}
echo refused(searchserver.index("books", url: ORIGIN, key: "wrong-key-0123456789"), "key")
for what in ["filter", "values", "sort", "id", "map", "single", "double", "escaped", "long", "many", "null"] { echo refused(books, what) }
"""
REFUSED = ["invalid_api_key 403", "filter", "filter", "sort", "invalid_document_id", "filter",
           "filter", "filter", "filter", "filter", "filter", "invalid_document_id"]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        data = json.loads(body) if body else None
        self.server.seen.append((self.command, self.path, self.headers.get("Authorization"), data))
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            return self.answer(403, {"code": "invalid_api_key", "message": "words of the server"})
        if self.path.startswith("/tasks/"):
            return self.answer(200, {"status": "succeeded", "error": None})
        if self.path.endswith("/stats"):
            return self.answer(200, {"numberOfDocuments": 7, "isIndexing": False})
        if self.path.endswith("/search"):
            return self.answer(200, {"hits": [{"id": 1}], "totalHits": 3, "totalPages": 2})
        return self.answer(202, {"taskUid": len(self.server.seen)})

    do_GET = do_POST = do_PATCH = do_DELETE = handle_any


def run(kscript, provider, origin, work):
    app, private = work / "app", work / "private"
    app.mkdir(parents=True)
    private.mkdir(mode=0o700)
    deps = {}
    for slug in ("search-server", "client", "http", "service"):
        shutil.copytree(ROOT / "libraries" / f"kscript-{slug}", app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    deps["kscript/client"]["service"] = deps["kscript/search-server"]["service"] = True
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}))
    source = MAIN.replace("ORIGIN", json.dumps(origin)).replace("KEY,", json.dumps(KEY) + ",").replace("TRICK", json.dumps(TRICK)).replace("SLASH", json.dumps(SLASH)).replace("BACK", json.dumps(BACK))
    (app / "main.kscript").write_text(source)
    service = Path(shutil.copy2(provider, private / Path(provider).name))
    config = private / "kscript-services.json"
    config.touch(mode=0o600)
    config.write_text(json.dumps({"origins": [origin]}))
    env = dict(os.environ, KSCRIPT_HOME=str(work / "home"))
    for words in (["lock", "main.kscript"], ["run", "main.kscript", "--service", str(service), "--locked"]):
        done = subprocess.run([str(kscript), *words], cwd=app, env=env, capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, (done.stdout[-3000:], done.stderr[-3000:])
    printed = json.loads(done.stdout.splitlines()[0])["result"]["output"] if done.stdout.startswith("{") else done.stdout
    assert KEY not in done.stdout + done.stderr and "hush" not in printed, printed
    return printed.splitlines()


def fake(kscript, provider, work):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    server.daemon_threads, server.seen = True, []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        lines = run(kscript, provider, f"http://127.0.0.1:{server.server_address[1]}", work)
    finally:
        server.shutdown()
    assert "<hidden>" in lines[0] and lines[1] == "null", lines
    assert lines[-len(REFUSED):] == REFUSED, lines
    changes = [(method, path, data) for method, path, _, data in server.seen if method != "GET" and not path.endswith("/search")]
    assert [(method, path) for method, path, _ in changes] == [
        ("PATCH", "/indexes/books/settings"),
        ("POST", "/indexes/books/documents?primaryKey=id"),
        ("DELETE", "/indexes/books/documents/2"),
        ("DELETE", "/indexes/books/documents"),
        ("POST", "/indexes/books/documents?primaryKey=id"),
        ("DELETE", "/indexes/books/documents")], changes
    assert changes[0][2] == {"searchableAttributes": ["title"], "filterableAttributes": ["pages", "shelf"], "sortableAttributes": ["pages"]}
    assert changes[1][2][0] == {"id": 1, "title": "Dune", "shelf": "a", "pages": 412}, changes[1]
    searches = [data for _, path, _, data in server.seen if path.endswith("/search")]
    assert searches[0] == {"q": "Mesiah", "page": 1, "hitsPerPage": 20}, searches[0]
    assert searches[1]["sort"] == ["pages:desc"]
    assert searches[2] == {"q": "", "page": 1, "hitsPerPage": 20, "filter": 'pages > 400 AND shelf IN ["a", "c"]'}, searches[2]
    for search in searches[3:5]:
        quoted = search["filter"].removeprefix('shelf = "').removesuffix('"')
        # No quote of the text stands without a backslash of its own.
        assert re.fullmatch(r'(\\.|[^"\\])*', quoted), quoted
    assert searches[5]["page"] == 2 and searches[5]["hitsPerPage"] == 2 and searches[6]["page"] == 1, searches[5:7]
    print("kscript/search-server asked a loopback server as expected")


def real(kscript, provider, work):
    images = (ROOT / "libraries/kscript-run/src/images.kscript").read_text()
    image = re.search(r'meilisearchImage: string = "([^"]+)"', images).group(1)
    docker = shutil.which("docker")
    name = f"kscript-search-{os.getpid()}"
    subprocess.run([docker, "run", "--detach", "--rm", "--name", name, "--publish", "127.0.0.1:0:7700",
                    "--env", f"MEILI_MASTER_KEY={KEY}", "--env", "MEILI_NO_ANALYTICS=true", image], check=True, capture_output=True, timeout=600)
    try:
        port = subprocess.run([docker, "port", name, "7700"], check=True, capture_output=True, text=True).stdout.split()[0].rsplit(":", 1)[1]
        origin = f"http://127.0.0.1:{port}"
        for attempt in range(300):
            try:
                urllib.request.urlopen(origin + "/health", timeout=1)
                break
            except OSError:
                time.sleep(0.2)
        lines = run(kscript, provider, origin, work)
    finally:
        subprocess.run([docker, "stop", name], capture_output=True, timeout=120)
    expected = ["null", "[3]", "[1, 3]", "[1]", "[3]", "[]", "[2] 3 2/2 false", "1", "[2]", "[1]", "3", "2", "[2]", "0", *REFUSED]
    assert lines[1:] == expected, lines
    print("kscript/search-server works with the pinned Meilisearch image")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    parser.add_argument("provider", type=Path)
    parser.add_argument("--real", action="store_true")
    args = parser.parse_args()
    cli, provider = args.kscript.resolve(strict=True), args.provider.resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        fake(cli, provider, Path(tmp).resolve() / "fake")
        if args.real:
            real(cli, provider, Path(tmp).resolve() / "real")
