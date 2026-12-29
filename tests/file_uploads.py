"""Run with python3 -B tests/file_uploads.py /path/to/kscript. Uses loopback only.

Forms with files that reach a typed handler, small ones and ones no value could hold.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

from file_answers import project
from static_files import listening

WHO = """import "kscript/http" as http

export struct User { name: string }
export fn provide(request: http.Request): User? {
    let name = request->header("X-User")
    return name == null ? null : User(name: name)
}
"""
MAIN = """import "./who.kscript" as who
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

struct Photo with [http.Upload] {
    rule size <= 3000000
    rule type in ["image/png", "image/jpeg"]
}
struct Album { title: string, photo: Photo, more?: list<Photo>, note?: http.Upload }
struct Single { file: http.Upload }
struct Any with [http.Upload] { rule size <= 9223372036854775807 }
struct Several { files: list<Any> }

fn add(album: Album): map {
    let kept = album.photo->save("kept-" + album.photo.name)
    return {title: album.title, name: album.photo.name, type: album.photo.type, size: album.photo.size, kept: kept, more: (album.more ?? [])->map(.name), note: album.note?.name}
}
fn single(input: Single): map => {name: input.file.name, type: input.file.type, size: input.file.size}
fn whole(input: Single): web.Response => routes.bytes(input.file->bytes(), input.file.name)
fn outside(input: Single): string => "{input.file->save("../out.bin")}"
fn raw(request: http.Request): string => "{request.body}/{request.bytes?.length}/{request.parts?.length}"
fn page(form: web.Form): web.Response => form->again("<p>{form->message("photo")}</p><i>{form->old("title")}</i><b>{form->old("photo")}</b>")
fn shown(request: http.Request): web.Response {
    let form = web.form(request, keep: ["title", "photo"])
    let album: Album = Album.fromForm(form.values) catch Type => return page(form->refused(err))
    return routes.text(album.title)
}
fn several(input: Several): string => "{input.files.length}"
fn mine(album: Album, id: int, user: who.User): string => "{id} {user.name} {album.photo.size}"
fn trusted(user: who.User): bool => user.name == "ann"
fn policed(album: Album, user: who.User): string->can(trusted) => "{user.name} {album.photo.size}"
fn beside(request: http.Request, album: Album): string => "{request.parts?.length} {album.photo.size}"
fn broken(request: http.Request): bool => request.headers["x-none"] == "1"
fn home(): string => "home"
fn keyed(request: http.Request): bool => request->header("X-Key") == "1"

routes {
    get("/", home)
    post("/albums", add)
    post("/single", single)
    post("/whole", whole)
    post("/outside", outside)
    post("/raw", raw)
    post("/shown", shown)
    post("/keyed", add)->use(keyed)
    post("/lower", add)->bodyLimit(2000)
    post("/several", several)
    post("/mine/:id", mine)
    post("/policed", policed)
    post("/broken", add)->use(broken)
    post("/beside", beside)
}
"""
MANY = """import "kscript/http" as http
let request = http.receive(20000000)
let kept = (request.parts ?? [])->filter(fn(part: http.Part) => part.file == null and part.text != null)
http.respond(request, request.status, "{kept.length}")
"""
PNG = b"\x89PNG\r\n\x1a\n\x00\xff"
JPG = b"\xff\xd8\xff\xe0\x00"
# What a visitor calls a file, what is in it, and what the program sees.
KINDS = [
    ("a.png", PNG, "a.png", "image/png"),
    ("shell.php", PNG, "shell.png", "image/png"),
    ("../../etc/passwd", b"\x00\x01", "passwd.bin", "application/octet-stream"),
    ("C:\\Users\\ann\\cat.JPEG", JPG, "cat.jpg", "image/jpeg"),
    ("Résumé final.PDF", b"%PDF-1.7\n\xff", "R-sum-final.pdf", "application/pdf"),
    ("page.html", b"<script>alert(1)</script>", "page.txt", "text/plain"),
    ("drawing.svg", b"<svg onload=alert(1)>", "drawing.txt", "text/plain"),
    ("list.csv", "a,é\n".encode(), "list.csv", "text/csv"),
    ("list.csv", b"a,\xe9\n", "list.bin", "application/octet-stream"),
    ("data.json", b"{}", "data.json", "application/json"),
    ("letter.docx", b"PK\x03\x04\xff", "letter.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("letter.exe", b"PK\x03\x04\xff", "letter.zip", "application/zip"),
    ("old.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "old.xls", "application/vnd.ms-excel"),
    ("a", b"GIF89a\xff", "a.gif", "image/gif"),
    ("a", b"RIFF\x00\x00\x00\xffWEBPVP8 ", "a.webp", "image/webp"),
    ("a", b"RIFF\x00\x00\x00\xffWAVEfmt ", "a.wav", "audio/wav"),
    ("a", b"RIFF\x00\x00\x00\xffAVI LIST", "a.bin", "application/octet-stream"),
    ("a", b"\x00\x00\x00\x20ftypavif\xff", "a.avif", "image/avif"),
    ("a", b"\x00\x00\x00\x20ftypheic\xff", "a.heic", "image/heic"),
    ("a", b"\x00\x00\x00\x20ftypisom\xff", "a.mp4", "video/mp4"),
    ("a", b"\x00\x00\x00\x20ftypqt  \xff", "a.mov", "video/quicktime"),
    ("a", b"ID3\x04\xff", "a.mp3", "audio/mpeg"),
    ("a", b"\xff\xfb\x90\x00", "a.mp3", "audio/mpeg"),
    ("a", b"OggS\x00\xff", "a.ogg", "audio/ogg"),
    ("a", b"\x1aE\xdf\xa3\xffB\x82\x84webm", "a.webm", "video/webm"),
    ("a", b"\x1aE\xdf\xa3\xffB\x82\x88matroska", "a.bin", "application/octet-stream"),
    ("a.tar.gz", b"\x1f\x8b\x08\xff", "a.tar.gz", "application/gzip"),
    ("CON.txt", b"x", "file.txt", "text/plain"),
    ("empty.csv", b"", "empty.csv", "text/csv"),
    ("a.csv\\\"; name=\\\"b", b"x", "a.txt", "text/plain"),
]


def text(name, value):
    return f'Content-Disposition: form-data; name="{name}"', value


def file(name, given, data, kind="image/png"):
    return f'Content-Disposition: form-data; name="{name}"; filename="{given}"\r\nContent-Type: {kind}', data


def form(*parts, mark="----WebKitFormBoundaryx7", end=b"--\r\n"):
    body = b""
    for head, value in parts:
        value = value if isinstance(value, bytes) else value.encode()
        body += f"--{mark}\r\n{head}\r\n\r\n".encode() + value + b"\r\n"
    return body + f"--{mark}".encode() + end


def post(address, target, body, kind="multipart/form-data; boundary=----WebKitFormBoundaryx7", headers=None, sends=None):
    """Sends all of the body, or its first bytes, and reads the reply."""
    lines = [f"POST {target} HTTP/1.1", "Host: localhost", f"Content-Length: {len(body)}"]
    # Full uploads read through EOF. Leave deliberate partial requests alone.
    if sends is None:
        lines.append("Connection: close")
    lines += [f"Content-Type: {kind}"] if kind else []
    lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
    with socket.create_connection(address, timeout=60) as stream:
        stream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + body[:sends])
        reply = b""
        while chunk := stream.recv(65536):
            reply += chunk
    head, _, body = reply.partition(b"\r\n\r\n")
    return int(head.split()[1]), head.lower(), body


def problems(address, target, *parts):
    status, _, body = post(address, target, form(*parts))
    assert status == 422, (status, body)
    return [item["path"] for item in json.loads(body)["problems"]]


def small(address, data):
    status, _, body = post(address, "/albums", form(text("title", "Trip é"), file("photo", "a.png", PNG)))
    assert status == 200, (status, body)
    assert json.loads(body) == {"title": "Trip é", "name": "a.png", "type": "image/png", "size": len(PNG), "kept": True, "more": [], "note": None}
    assert (data / "kept-a.png").read_bytes() == PNG
    # The next file of that name is not kept, and the first one stays.
    status, _, body = post(address, "/albums", form(text("title", "b"), file("photo", "a.png", PNG + b"2")))
    assert status == 200 and json.loads(body)["kept"] is False
    assert (data / "kept-a.png").read_bytes() == PNG

    for given, contents, name, kind in KINDS:
        status, _, body = post(address, "/single", form(file("file", given, contents, "image/png")))
        assert (status, json.loads(body)) == (200, {"name": name, "type": kind, "size": len(contents)}), (given, status, body)
    contents = bytes(range(256)) * 9 + b"\r\n--\r\n----WebKitFormBoundary\r\n"
    status, _, body = post(address, "/whole", form(file("file", "x", contents)))
    assert (status, body) == (200, contents)

    title, photo = text("title", "t"), file("photo", "a.jpg", JPG)
    # One or several, none, and the empty field of a browser where nobody chose.
    empty = file("more", "", b"", "application/octet-stream")
    for sent, more in [([], []), ([empty], []), ([file("more", "b.png", PNG)], ["b.png"]), ([file("more", "b.png", PNG), file("more", "c", JPG)], ["b.png", "c.jpg"])]:
        status, _, body = post(address, "/albums", form(title, photo, *sent, file("note", "n.md", b"# n"), file("other", "o", b"o")))
        assert status == 200 and json.loads(body)["more"] == more and json.loads(body)["note"] == "n.md", (more, body)

    assert problems(address, "/albums", title) == ["photo"]
    assert problems(address, "/albums", title, file("photo", "", b"")) == ["photo"]
    assert problems(address, "/albums", title, text("photo", "a.png")) == ["photo"]
    assert problems(address, "/albums", file("title", "a.png", PNG), photo) == ["title"]
    assert problems(address, "/albums", title, file("photo", "a.png", b"%PDF-1.7")) == ["photo"]
    assert problems(address, "/albums", title, photo, file("more", "a.png", PNG), file("more", "a.png", b"text")) == ["more[1]"]
    assert problems(address, "/albums", title, photo, photo) == ["photo"]
    # JSON cannot pass for a file.
    forged = {"title": "t", "photo": {"name": "a.png", "type": "image/png", "size": 3, "part": 0}}
    status, _, body = post(address, "/albums", json.dumps(forged).encode(), "application/json")
    assert status == 422 and {item["path"].split(".")[0] for item in json.loads(body)["problems"]} == {"photo"}, body


def pages(address):
    accept = {"Accept": "text/html"}
    status, head, body = post(address, "/shown", form(text("title", "Trip"), file("photo", "a.png", b"%PDF-1.7")), headers=accept)
    assert status == 422 and b"content-type: text/html" in head, (status, head)
    message = body[len("<p>"):body.index(b"</p>")]
    assert message and body.endswith(b"<i>Trip</i><b></b>") and b"PDF" not in body, body
    status, _, body = post(address, "/shown", form(text("title", "Trip"), file("photo", "a.png", PNG)), headers=accept)
    assert (status, body) == (200, b"Trip"), (status, body)


def malformed(address):
    good = file("file", "a.png", PNG)
    disposition = "Content-Disposition: form-data; name=\"file\"; filename=\"a.png\""
    bodies = [
        form(good)[:-4], form(good) + b"more", b"x" + form(good), form(good, mark="other"), b"",
        form(("Content-Type: image/png", PNG)), form(("nothing", PNG)), form(good, end=b"\r\n"),
        form((disposition + "\r\n" + disposition, PNG)),
        form((disposition + "\r\nContent-Transfer-Encoding: base64", b"iVBOR")),
        form(("Content-Disposition: attachment; name=\"file\"; filename=\"a\"", PNG)),
        form(("Content-Disposition: form-data; filename=\"a\"", PNG)),
        form(("Content-Disposition: form-data; name=\"file\"; filename=\"a", PNG)),
        form(("Content-Disposition: form-data; name=\"file\"; name=\"b\"; filename=\"a\"", PNG)),
        form(("Content-Disposition: form-data; name=\"file\"; filename*=UTF-8''a.png", PNG)),
        form(text("file", b"\xff\xfe")), form(*[text("a", "x")] * 257),
        form(*[text("a" * 7000, "x")] * 10),
    ]
    for body in bodies:
        status, _, reply = post(address, "/single", body)
        assert status == (422 if body == b"" else 400), (status, body[:200], reply)
    for kind in ("multipart/form-data", "multipart/form-data; boundary=", "multipart/form-data; boundary=\"a b\"", "multipart/form-data; boundary=" + "a" * 71):
        assert post(address, "/single", form(good), kind)[0] == 400, kind
    # Quoted, in another order, and with the spelling of other clients.
    for kind in ("Multipart/Form-Data; Boundary=\"----WebKitFormBoundaryx7\"", "multipart/form-data; charset=utf-8; boundary=----WebKitFormBoundaryx7"):
        assert post(address, "/single", form(good), kind)[0] == 200, kind
    plain = ("content-disposition: Form-Data; name=file; filename=a.png; filename*=utf-8''b.png\r\nContent-Transfer-Encoding: binary", PNG)
    assert json.loads(post(address, "/single", form(plain))[2])["name"] == "a.png"
    # Too much text for a form. A file does not count.
    assert post(address, "/albums", form(text("title", "x" * 8192), file("photo", "a", PNG)))[0] == 413
    assert post(address, "/albums", form(*[text("a", "x")] * 129))[0] == 413
    assert post(address, "/albums", form(text("title", "x" * 40000), file("photo", "a", PNG)))[0] == 413


def bodies(address):
    """Contents that are no form."""
    assert post(address, "/raw", PNG, "image/png")[2] == b"/10/null"
    assert post(address, "/raw", PNG, None)[2] == b"/10/null"
    assert post(address, "/raw", b"plain", "image/png")[2] == b"plain/null/null"
    assert post(address, "/raw", form(text("a", "b"), text("c", "d")))[2] == b"/null/2"
    for kind in ("application/json", "text/plain", "application/x-www-form-urlencoded", "application/problem+json"):
        assert post(address, "/raw", PNG, kind)[0] == 400, kind
    largest = b"\xff" * 917_504
    status, _, body = post(address, "/raw", largest, "image/png")
    assert (status, body) == (200, b"/917504/null"), (status, body)
    padding = {f"X-{number}": "a" * 8000 for number in range(7)}
    assert post(address, "/raw", largest, "image/png", padding)[0] == 200
    assert post(address, "/raw", largest + b"x", "image/png")[0] == 413


def stays(data, wanted):
    """On Windows the file that a large body waits in goes a moment after the answer."""
    for _ in range(40):
        found = set(data.iterdir())
        if found == wanted:
            return
        time.sleep(0.05)
    raise AssertionError({"found": sorted(path.name for path in found), "wanted": sorted(path.name for path in wanted)})


def large(address, data):
    big = PNG + os.urandom(2_900_000)
    before = {path for path in data.iterdir() if not path.name.startswith(".kscript-")}
    sent = form(text("title", "Big"), file("photo", "big.png", big), file("note", "n", b"\xff" * 900_000))
    status, _, body = post(address, "/albums", sent)
    assert status == 200 and json.loads(body)["kept"], (status, body)
    assert (data / "kept-big.png").read_bytes() == big
    stays(data, before | {data / "kept-big.png"})
    # One file is too large for its type, and the others make room for it.
    assert problems(address, "/albums", text("title", "t"), file("photo", "a", PNG + b"\0" * 3_000_000)) == ["photo"]
    # A whole file as a value, which the answer has around it a little more.
    full = os.urandom((1 << 20) - 1000)
    assert post(address, "/whole", form(file("file", "x", full)))[0::2] == (200, full)
    # More than all of its files may hold, and a route without files.
    for target, size in [("/single", (1 << 20) + 70_000), ("/shown", 2 << 20), ("/raw", 2 << 20), ("/nowhere", 2 << 20)]:
        status, _, _ = post(address, target, form(file("file", "x", b"\0" * size)))
        assert status == 413, (target, status)
    status, _, body = post(address, "/lower", sent)
    assert status == 413 and json.loads(body)["limit"] == 2000, (status, body)
    assert post(address, "/lower", b"\0" * (4 << 20), "image/png")[0] == 413
    # A guard answers before anybody sends a file.
    started = time.monotonic()
    assert post(address, "/keyed", sent, sends=100)[0] == 403
    assert time.monotonic() - started < 3
    assert post(address, "/keyed", sent, headers={"X-Key": "1"})[0] == 200
    # So do the other parameters of the handler and its own policy, in any order.
    for target, user, status in [("/mine/7", None, 401), ("/mine/x", "ann", 404), ("/policed", None, 401), ("/policed", "bob", 403)]:
        started = time.monotonic()
        assert post(address, target, sent, headers={"X-User": user} if user else {}, sends=100)[0] == status, target
        assert time.monotonic() - started < 3
    size = str(len(big)).encode()
    assert post(address, "/mine/7", sent, headers={"X-User": "ann"})[0::2] == (200, b"7 ann " + size)
    assert post(address, "/policed", sent, headers={"X-User": "ann"})[0::2] == (200, b"ann " + size)
    # The files of a list count too, and a limit no form can have.
    assert post(address, "/several", form(*[file("files", "x", big)] * 2))[0::2] == (200, b"2")
    assert post(address, "/albums", sent[:-4] + b"----")[0] == 400
    stays(data, before | {data / "kept-big.png"})


def crowded(address):
    """Eight forms wait at once, and one more is asked to come again."""
    sent = form(text("title", "t"), file("photo", "a.png", PNG + bytes(1_500_000)))
    head = f"POST /albums HTTP/1.1\r\nHost: localhost\r\nContent-Type: multipart/form-data; boundary=----WebKitFormBoundaryx7\r\nContent-Length: {len(sent)}\r\n\r\n"

    def until(wanted, seconds=30):
        """The host sees a connection come or go a moment later, and later on a busy runner."""
        end = time.monotonic() + seconds
        while True:
            status, fields, _ = post(address, "/albums", sent)
            if status == wanted:
                return fields
            if time.monotonic() > end:
                raise AssertionError(status)
            time.sleep(0.05)

    def full():
        """Whether one more was asked to come again while others wait."""
        waiting = []
        try:
            for _ in range(12):
                waiting.append(socket.create_connection(address, timeout=60))
                waiting[-1].sendall(head.encode())
            # The host cuts off a form that sends nothing for five seconds, which
            # frees its place, so ask for less long than that.
            assert b"retry-after:" in until(503, 4)
            return True
        except AssertionError as error:
            if error.args != (200,):
                raise
            return False
        finally:
            for stream in waiting:
                stream.close()

    # A busy runner can spend those five seconds elsewhere: begin again then.
    end = time.monotonic() + 30
    while not full():
        assert time.monotonic() < end, "one more was never asked to come again"
    until(200)


def patient(address):
    """A slow visitor does not hold the only worker."""
    sent = form(text("title", "Slow"), file("photo", "slow.png", PNG + bytes(1_500_000)))
    with socket.create_connection(address, timeout=60) as stream:
        head = f"POST /albums HTTP/1.1\r\nHost: localhost\r\nContent-Type: multipart/form-data; boundary=----WebKitFormBoundaryx7\r\nContent-Length: {len(sent)}\r\n\r\n"
        stream.sendall(head.encode())
        for start in range(0, len(sent), 500_000):
            stream.sendall(sent[start:start + 500_000])
            time.sleep(0.2)
            started = time.monotonic()
            with socket.create_connection(address, timeout=60) as other:
                other.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
                assert other.recv(65536).startswith(b"HTTP/1.1 200")
            assert time.monotonic() - started < 2
        assert stream.recv(65536).startswith(b"HTTP/1.1 200")


def many(kscript, root):
    """The texts of one form stay below a total, however large each one may be."""
    app = project(root, MANY, listen="kscript/http")
    manifest = json.loads((app / "kscript.json").read_text())
    (app / "kscript.json").write_text(json.dumps({**manifest, "http": {"formLimit": "896KB"}}))
    data = root / "many"
    data.mkdir()
    subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True)
    sent = form(*[text(f"t{number}", "x" * 300_000) for number in range(10)], file("photo", "a.png", PNG))
    with listening([kscript, "run", "main.kscript", "--listen", "127.0.0.1:0", "--write", str(data), "--locked"], app) as address:
        assert post(address, "/", sent)[0::2] == (200, b"3")


SLOW = """import "kscript/http" as http
import "kscript/routes" as routes
import "acme/nap" as nap

struct Photo with [http.Upload] { rule size <= 5000000 }
struct Album { title: string, photo: Photo }

fn pause(): map => nap.nap(["-c", "import time; time.sleep(6)"])
fn save(album: Album): string {
    let slept = pause()
    return "{album.photo.size}"
}
routes {
    post("/save", save)->timeout(30s)
    post("/usual", save)
}
"""


def slow(kscript, root):
    """An upload over 1 MiB to a route with ->timeout has that time once all of it is in."""
    app = project(root, SLOW, extra={"nap": "export fn nap(args: list<string>): map => hostProcess(args, 1m)\n"})
    manifest = json.loads((app / "kscript.json").read_text(encoding="utf-8"))
    manifest["dependencies"]["acme/nap"] = {"path": "nap", "host": ["exec"]}
    (app / "kscript.json").write_text(json.dumps(manifest), encoding="utf-8")
    subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True)
    data = root / "slow"
    data.mkdir()
    command = [kscript, "serve", "main.kscript", "--port", "0", "--write", str(data), "--exec", str(Path(sys.executable).resolve()), "--locked"]
    photo = PNG + bytes(1_500_000)
    sent = form(text("title", "t"), file("photo", "a.png", photo))
    with listening(command, app, 1) as address:
        assert post(address, "/save", sent)[0::2] == (200, str(len(photo)).encode())
        # The same upload where the route has no time of its own: 5 seconds.
        assert post(address, "/usual", sent)[0] == 500


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        # A package that may answer requests still cannot keep what they brought.
        keeper = 'import "kscript/http" as http\nexport fn keep(file: http.Upload): bool => file->save("x")\n'
        app = project(root, 'import "acme/keeper" as keeper\nimport "kscript/http" as http\nfor part in http.receive().parts ?? [] { if part.file != null { echo keeper.keep(part.file) } }\n', extra={"keeper": keeper})
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
        assert done.returncode != 0 and json.loads(done.stdout)["diagnostics"][0]["code"] == "KS_GRANT", done
        # Nor can one make a file up.
        maker = 'import "kscript/http" as http\nexport fn make(): http.Upload => http.Upload(name: "x", type: "image/png", size: 1, part: 0)\n'
        (app / "keeper/src/index.kscript").write_text(maker)
        (app / "main.kscript").write_text('import "acme/keeper" as keeper\nimport "kscript/http" as http\necho http.receive().path\n')
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
        assert done.returncode != 0 and json.loads(done.stdout)["diagnostics"][0]["code"] == "KS_PRIVATE", done

        app = project(root, MAIN)
        (app / "who.kscript").write_text(WHO)
        subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True)
        native = root / ("site.exe" if os.name == "nt" else "site")
        subprocess.run([kscript, "build", "main.kscript", "--out", str(native), "--locked"], cwd=app, check=True, capture_output=True)
        served = lambda *grants: [kscript, "serve", "main.kscript", "--port", "0", *grants, "--locked"]
        built = lambda *grants: [str(native), "--serve", "--listen", "127.0.0.1:0", *grants]
        def one(number, command):
            data = root / f"data{number}"
            data.mkdir()
            granted = command("--write", str(data), "--workers", "1")
            with listening(granted, app) as address:
                small(address, data)
                pages(address)
                malformed(address)
                bodies(address)
                large(address, data)
                patient(address)
                crowded(address)
            # So does a program that answers one request and ends, where the
            # form is read without beginning again.
            photo = PNG + bytes(1_500_000)
            sent = form(text("title", "t"), file("photo", "a.png", photo))
            once = [[kscript, "run", "main.kscript"], [str(native)]][number] + ["--listen", "127.0.0.1:0", "--write", str(data)]
            for run in (granted, once + ["--locked"] if number == 0 else once):
                with listening(run, app) as address:
                    assert post(address, "/beside", sent)[0::2] == (200, f"2 {len(photo)}".encode()), run
            # A name outside the folder fails the request, as does the grant.
            with listening(granted, app, 2) as address:
                assert post(address, "/outside", form(file("file", "x", b"x")))[0] == 500
                # The client hears so although it still sends its form.
                assert post(address, "/broken", form(text("title", "t"), file("photo", "a", bytes(2_500_000))))[0] == 500
            assert not (root / "out.bin").exists()
            with listening(command(), app, 1) as address:
                assert post(address, "/albums", form(text("title", "t"), file("photo", "a", PNG)))[0] == 500
                assert post(address, "/single", form(file("file", "x", b"\xff" * (1 << 20))))[0] == 413

        # A folder each for the projects that they make, so the waits overlap.
        for name in ("s", "m"):
            (root / name).mkdir()
        with ThreadPoolExecutor(4) as pool:
            running = [pool.submit(slow, kscript, root / "s"), pool.submit(many, kscript, root / "m"),
                       pool.submit(one, 0, served), pool.submit(one, 1, built)]
            for each in running:
                each.result()
    print("file uploads: VM and standalone passed")


if __name__ == "__main__":
    main()
