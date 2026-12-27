"""Run with python3 -B tests/bucket.py /path/to/kscript /path/to/kscript-services

kscript/bucket against a loopback S3 server of this test, which checks every
signature itself and keeps the files in memory.
"""

from datetime import datetime, timezone
import hashlib
import hmac
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from urllib.parse import parse_qsl, quote, unquote

LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
KEY_ID, SECRET, REGION = "TESTKEY", "test/secret+1", "eu-test-1"
BIG = os.urandom(1 << 20) * 20 + b"end"
# Smaller than what the library asks for, so that a list has several pages.
PAGE = 2
MAIN = r"""import "kscript/bucket" as bucket
import "kscript/io" as io

fn why(run: fn(): any): string {
    try { run() } catch bucket.BucketError as e { return e.code }
    return "none"
}

let files = bucket.open()
echo "{files->create()}/{files->create()}"
files->put("notes/first.txt", "Tea & <biscuits>")
echo files->read("notes/first.txt")
echo "{files->read("notes/none.txt") == null}/{files->readBytes("none") == null}/{files->info("none") == null}"
echo "{files->exists("notes/first.txt")}/{files->exists("notes")}"
let info = files->info("notes/first.txt")
if info != null { echo "{info.size}/{info.type}/{info.modified}" }
let odd = "pic & co/ü 1+2=3?#.png"
files->putBytes(odd, "iVBORw0KGgoA/w=="->fromBase64() ?? ""->toBytes())
let picture = files->readBytes(odd) ?? ""->toBytes()
echo picture->toBase64()
files->createFolder("notes/old")
files->put("notes/old/a.txt", "a", type: "text/x-own")
for item in files->list("notes") { echo "{item.folder} {item.key} {item.size}" }
for item in files->list() { echo "{item.folder} {item.key}" }
echo "{files->list(deep: true).length}/{files->list(deep: true, limit: 2).length}"
files->copy("notes/first.txt", "copies/first.txt")
files->move("copies/first.txt", "copies/moved.txt")
files->move("copies/moved.txt", "copies/moved.txt")
echo "{files->exists("copies/first.txt")}/{files->read("copies/moved.txt")}"
files->delete("copies/moved.txt")
files->delete("copies/moved.txt")
echo "{files->deleteFolder("notes")}/{files->list(deep: true).length}"

echo why(fn() => files->copy("none", "other"))
echo why(fn() => files->read("../secret"))
echo why(fn() => bucket.open("other")->read("a"))
echo why(fn() => bucket.open("wrong")->read("a"))
echo why(fn() => bucket.open("wrong")->list())
echo why(fn() => bucket.open("gone")->list())
echo why(fn() => bucket.open("closed")->put("a", "b"))
echo why(fn() => files->deleteFolder(""))

echo files->upload("big.bin", fn(from: int) => io.readBytes("big.bin", from: from, length: 1048576))
echo files->upload("small.bin", fn(from: int) => io.readBytes("small.bin", from: from, length: 4))
echo files->upload("empty.bin", fn(from: int) => io.readBytes("empty.bin", from: from, length: 4))
echo why(fn() => files->upload("broken", fn(from: int) => from == 0 ? "a"->toBytes() : throw bucket.BucketError(message: "stop", code: "stop")))
echo "{files->exists("broken")}"
echo why(fn() => files->read("big.bin"))
echo files->download("big.bin", "copy.bin", maxBytes: 100000000)
echo why(fn() => files->download("big.bin", "copy.bin", maxBytes: 100000000))
echo why(fn() => files->download("big.bin", "short.bin", maxBytes: 100))
echo why(fn() => files->download("none", "none.bin"))
echo files->read("small.bin")
echo files->link("small.bin", expires: 1m)
echo files->uploadLink("from-browser.txt")
"""
EXPECTED = [
    "true/false", "Tea & <biscuits>", "true/true/true", "true/false",
    "16/text/plain; charset=utf-8/2015-10-21T07:28:00Z", "iVBORw0KGgoA/w==",
    "true notes/old/ 0", "false notes/first.txt 16",
    "true notes/", "true pic & co/",
    "4/2", "false/Tea & <biscuits>", "3/1",
    "missing", "input", "unknown", "key", "key", "bucket", "denied", "input",
    str(len(BIG)), "11", "0", "stop", "false", "limit",
    str(len(BIG)), "exists", "limit", "missing", "hello uploa",
]


def sign(key, message):
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


class Quiet(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *_):
        """A download over its limit hangs up."""


class Store(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, status, body=b"", **headers):
        self.send_response(status)
        headers.setdefault("Content_Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def error(self, status, code):
        self.answer(status, f'<?xml version="1.0"?><Error><Code>{code}</Code></Error>'.encode())

    def xml(self, text):
        self.answer(200, ('<?xml version="1.0" encoding="UTF-8"?>\n' + text).encode())

    def allowed(self, path, query, body):
        """Signature Version 4, from the request as it arrived."""
        asked = dict(query)
        authorization = self.headers.get("Authorization")
        if authorization:
            algorithm, _, rest = authorization.partition(" ")
            parts = dict(part.strip().split("=", 1) for part in rest.split(","))
            credential, names, signature = parts["Credential"], parts["SignedHeaders"], parts["Signature"]
            when = self.headers["x-amz-date"]
            digest = self.headers["x-amz-content-sha256"]
            assert algorithm == "AWS4-HMAC-SHA256"
            if digest != hashlib.sha256(body).hexdigest():
                return False
        else:
            credential, names = asked["X-Amz-Credential"], asked["X-Amz-SignedHeaders"]
            signature, when, digest = asked.pop("X-Amz-Signature"), asked["X-Amz-Date"], "UNSIGNED-PAYLOAD"
            age = datetime.now(timezone.utc) - datetime.strptime(when, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            assert age.total_seconds() < int(asked["X-Amz-Expires"])
        key_id, day, region, service, end = credential.split("/")
        canonical = "&".join(sorted(f"{quote(n, safe='-._~')}={quote(v, safe='-._~')}" for n, v in asked.items()))
        lines = "".join(f"{name}:{self.headers[name].strip()}\n" for name in names.split(";"))
        request = f"{self.command}\n{path}\n{canonical}\n{lines}\n{names}\n{digest}"
        text = f"AWS4-HMAC-SHA256\n{when}\n{day}/{region}/{service}/{end}\n{hashlib.sha256(request.encode()).hexdigest()}"
        key = f"AWS4{SECRET}".encode()
        for part in (day, region, service, end):
            key = sign(key, part)
        return (key_id, region, service) == (KEY_ID, REGION, "s3") and hmac.compare_digest(sign(key, text).hex(), signature)

    def handle_one(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        path, _, raw = self.path.partition("?")
        query = parse_qsl(raw, keep_blank_values=True)
        # Each byte is written one way only, so that both sides sign the same.
        assert path == quote(unquote(path), safe="/-._~"), path
        store = self.server
        store.seen.append(f"{self.command} {self.path}")
        if not self.allowed(path, query, body):
            return self.error(403, "SignatureDoesNotMatch")
        asked = dict(query)
        bucket, _, key = unquote(path[1:]).partition("/")
        if bucket == "locked-bucket":
            return self.error(403, "AccessDenied")
        if self.command == "HEAD" and not key:
            return self.answer(200 if bucket in store.buckets else 404)
        if self.command == "PUT" and not key:
            # As us-east-1 and RustFS answer: making your own bucket again succeeds.
            if bucket in store.buckets:
                return self.answer(200)
            assert f"<LocationConstraint>{REGION}</LocationConstraint>".encode() in body
            store.buckets[bucket] = {}
            return self.answer(200)
        files = store.buckets.get(bucket)
        if files is None:
            return self.error(404, "NoSuchBucket")
        if self.command == "GET" and not key:
            return self.list(files, asked)
        if self.command in ("GET", "HEAD"):
            if key not in files:
                return self.error(404, "NoSuchKey")
            data, kind = files[key]
            return self.answer(200, data, Content_Type=kind, Last_Modified="Wed, 21 Oct 2015 07:28:00 GMT")
        if self.command == "DELETE":
            if "uploadId" in asked:
                store.uploads.pop(asked["uploadId"], None)
                store.aborted += 1
            else:
                files.pop(key, None)
            return self.answer(204)
        if self.command == "POST" and "uploads" in asked:
            number = str(len(store.uploads) + 1)
            store.uploads[number] = (key, self.headers["Content-Type"], {})
            return self.xml(f"<InitiateMultipartUploadResult><UploadId>{number}</UploadId></InitiateMultipartUploadResult>")
        if self.command == "POST":
            name, kind, parts = store.uploads.pop(asked["uploadId"])
            assert name == key
            sent = body.decode()
            assert [f"<PartNumber>{n}</PartNumber><ETag>{parts[n][1]}</ETag>" in sent for n in sorted(parts)] == [True] * len(parts)
            sizes = [len(parts[n][0]) for n in sorted(parts)]
            assert all(size >= 5 << 20 for size in sizes[:-1]), sizes
            files[key] = (b"".join(parts[n][0] for n in sorted(parts)), kind)
            store.parts = sizes
            return self.xml("<CompleteMultipartUploadResult><ETag>x</ETag></CompleteMultipartUploadResult>")
        if "partNumber" in asked:
            tag = f'"{hashlib.md5(body).hexdigest()}"'
            store.uploads[asked["uploadId"]][2][int(asked["partNumber"])] = (body, tag)
            return self.answer(200, ETag=tag)
        source = self.headers.get("x-amz-copy-source")
        if source:
            origin, _, old = unquote(source[1:]).partition("/")
            if old not in store.buckets.get(origin, {}):
                return self.error(404, "NoSuchKey")
            files[key] = store.buckets[origin][old]
            return self.xml("<CopyObjectResult><ETag>x</ETag></CopyObjectResult>")
        files[key] = (body, self.headers.get("Content-Type", "text/plain"))
        return self.answer(200, ETag='"x"')

    def list(self, files, asked):
        prefix, delimiter = asked.get("prefix", ""), asked.get("delimiter")
        entries = {}
        for key in sorted(files):
            if not key.startswith(prefix):
                continue
            rest = key[len(prefix):]
            if delimiter and delimiter in rest:
                entries[prefix + rest.split(delimiter)[0] + delimiter] = None
            else:
                entries[key] = len(files[key][0])
        after = asked.get("continuation-token", "")
        names = [name for name in sorted(entries) if name > after]
        page, more = names[:PAGE], len(names) > PAGE
        out = f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Prefix>{escape(prefix)}</Prefix>'
        out += f"<IsTruncated>{str(more).lower()}</IsTruncated>"
        if more:
            out += f"<NextContinuationToken>{escape(page[-1])}</NextContinuationToken>"
        for name in page:
            if entries[name] is None:
                out += f"<CommonPrefixes><Prefix>{escape(name)}</Prefix></CommonPrefixes>"
            else:
                out += f"<Contents><Key>{escape(name)}</Key><LastModified>2015-10-21T07:28:00.000Z</LastModified><Size>{entries[name]}</Size></Contents>"
        return self.xml(out + "</ListBucketResult>")

    do_GET = do_HEAD = do_PUT = do_POST = do_DELETE = handle_one


def project(root):
    app = root / "app"
    app.mkdir()
    deps = {}
    for slug in ("bucket", "io", "service"):
        shutil.copytree(LIBRARIES / f"kscript-{slug}", app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    deps["kscript/bucket"].update({"service": True, "write": True, "handlers": True})
    (app / "main.kscript").write_text(MAIN, encoding="utf-8")
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}))
    return app


def main():
    kscript, built = (str(Path(argument).resolve()) for argument in sys.argv[1:3])
    server = Quiet(("127.0.0.1", 0), Store)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        (root / "private").mkdir()
        service = Path(shutil.copy2(built, root / "private"))
        service.chmod(0o700)
        secret = root / "private/secret"
        secret.write_text(SECRET + "\n")
        secret.chmod(0o600)
        place = {"origin": origin, "region": REGION, "bucket": "shop-files", "keyId": KEY_ID, "secretFile": str(secret)}
        buckets = {
            "files": place,
            "wrong": {**place, "secretFile": None, "secret": "not-it"},
            "gone": {**place, "bucket": "no-such-bucket"},
            "closed": {**place, "bucket": "locked-bucket"},
        }
        config = root / "private/kscript-services.json"
        config.write_text(json.dumps({"buckets": buckets}))
        config.chmod(0o600)

        app = project(root)
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
        assert done.returncode == 0, done
        program = app / ("program.exe" if os.name == "nt" else "program")
        subprocess.run([kscript, "build", "main.kscript", "--out", str(program), "--locked"], cwd=app, check=True, capture_output=True)
        for number, command in enumerate(([kscript, "run", "main.kscript"], [str(program)])):
            server.buckets, server.uploads, server.seen, server.parts, server.aborted = {}, {}, [], [], 0
            data = root / f"data{number}"
            data.mkdir()
            read = root / f"read{number}"
            read.mkdir()
            (read / "big.bin").write_bytes(BIG)
            (read / "small.bin").write_bytes(b"hello uploa")
            (read / "empty.bin").write_bytes(b"")
            last = [] if number else ["--locked"]
            done = subprocess.run([*command, "--service", str(service), "--read", str(read), "--write", str(data), *last], cwd=app, capture_output=True, text=True, timeout=240)
            assert done.returncode == 0, (done.stdout, done.stderr)
            lines = done.stdout.splitlines()
            if lines[0].startswith("{"):
                lines = json.loads(lines[0])["result"]["output"].splitlines()
            print(lines) if lines[:-2] != EXPECTED else None
            assert lines[:-2] == EXPECTED, [pair for pair in zip(lines, EXPECTED) if pair[0] != pair[1]] or lines
            assert server.parts == [8 << 20, 8 << 20, len(BIG) - (16 << 20)], server.parts
            assert (data / "copy.bin").read_bytes() == BIG
            assert {item.name for item in data.iterdir()} == {"copy.bin"}
            files = server.buckets["shop-files"]
            assert files["big.bin"][0] == BIG and files["empty.bin"][0] == b""
            assert not server.uploads and "broken" not in files

            # The links work for someone who has neither the key nor KScript.
            link, upload = lines[-2:]
            assert SECRET not in done.stdout + done.stderr and quote(SECRET, safe="") not in link
            with urllib.request.urlopen(link) as answer:
                assert answer.read() == b"hello uploa"
            with urllib.request.urlopen(urllib.request.Request(upload, b"from a browser", method="PUT")):
                pass
            assert files["from-browser.txt"][0] == b"from a browser"
            for changed in (link.replace("small.bin", "big.bin"), link + "x"):
                try:
                    urllib.request.urlopen(changed)
                except urllib.error.HTTPError as error:
                    assert error.code == 403
                else:
                    raise AssertionError(changed)
    server.shutdown()
    print("bucket: VM and standalone passed")


if __name__ == "__main__":
    main()
