"""Run with python3 -B tests/file_answers.py /path/to/kscript. Uses loopback only.

Routes that answer with bytes the program made and with files below --read.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from locks import holds_no_rights
from static_files import fetch, listening

LIBRARIES = Path(__file__).resolve().parents[1] / "libraries"
PACKAGES = "component html http io middleware policy query router routes view web".split()
MAIN = """import "kscript/http" as http
import "kscript/io" as io
import "kscript/routes" as routes
import "kscript/web" as web

fn png(): bytes => "iVBORw0KGgoA/w=="->fromBase64() ?? throw Fixture "Bad fixture"
fn made(name: string): web.Response => routes.bytes(png(), name)
fn named(name: string = ""): web.Response => made(name)
fn shown(name: string): web.Response => routes.bytes(png(), name, show)
fn failed(): web.Response => routes.bytes(png(), "a.png", status: http.serviceUnavailable)
fn dressed(): web.Response => routes.bytes(png(), "a.png", status: http.created)->withHeader("Retry-After", "3")->addCookie({name: "a", value: "b", maxAge: 5})
fn stored(name: string): web.Response => routes.file(http.file(name))->addCookie({name: "a", value: "b", maxAge: 5})
fn renamed(): web.Response => routes.file(http.file("note.txt"), name: "Résumé final.PDF")
fn film(): web.Response => routes.file(http.file("film.mp4"), show: true)
fn changed(): web.Response {
    let found = http.file("changing.txt")
    io.appendText("changing.txt", "more")
    return routes.file(found)
}

routes {
    get("/made/:name", made)
    get("/named", named)
    get("/shown/:name", shown)
    get("/failed", failed)
    get("/dressed", dressed)
    get("/stored/:name", stored)
    get("/renamed", renamed)
    get("/film", film)
    get("/changed", changed)
}
"""
PNG = b"\x89PNG\r\n\x1a\n\x00\xff"
KINDS = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "avif": "image/avif",
    "pdf": "application/pdf", "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "m4a": "audio/mp4",
    "mp4": "video/mp4", "webm": "video/webm", "txt": "text/plain; charset=utf-8",
}
SAVED = {
    "svg": "image/svg+xml; charset=utf-8", "html": "text/html; charset=utf-8",
    # `<script src>` runs a download too, so a script does not say that it is one.
    "js": "application/octet-stream", "mjs": "application/octet-stream",
    "csv": "text/csv; charset=utf-8", "json": "application/json", "zip": "application/zip", "gz": "application/gzip",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "mov": "video/quicktime",
    "exe": "application/octet-stream", "unknown": "application/octet-stream",
}
# A name someone gives, and the one that a browser is told.
NAMES = {
    "../x%2Fetc%2Fpasswd": "passwd",
    "R%C3%A9sum%C3%A9%20final.PDF": "R-sum-final.pdf",
    "..%5Cboot.ini": "boot.ini",
    "a%22%3B%20filename=b.png": "a-filename-b.png",
    "-rf.png": "rf.png",
    ".hidden": "file.hidden",
    "CON.txt": "file.txt",
    "com1.tar.gz": "file.gz",
    "%E5%86%99%E7%9C%9F.jpg": "file.jpg",
    "a" * 90 + ".pdf": "a" * 60 + ".pdf",
}


def check(address, data):
    for name, kind in {**KINDS, **SAVED}.items():
        status, fields, body = fetch(address, f"/made/a.{name}")
        assert (status, body, fields["content-type"]) == (200, PNG, kind), (name, status, fields)
        assert fields["content-disposition"] == f'attachment; filename="a.{name}"', fields
        assert fields["content-security-policy"] == "default-src 'none'; sandbox", fields
        assert fields["x-content-type-options"] == "nosniff" and fields["cache-control"] == "no-store", fields
        assert fields["cross-origin-resource-policy"] == "same-origin" and fields["x-frame-options"] == "DENY", fields
    for name in KINDS:
        status, fields, body = fetch(address, f"/shown/a.{name}")
        assert (status, body) == (200, PNG) and fields["content-disposition"].startswith("inline;"), fields
        assert fields["content-security-policy"] == "default-src 'none'", fields
    for name, clean in NAMES.items():
        fields = fetch(address, f"/named?name={name}")[1]
        assert fields["content-disposition"] == f'attachment; filename="{clean}"', (name, fields)
    status, fields, body = fetch(address, "/made/a.png", "HEAD")
    assert (status, body, fields["content-length"]) == (200, b"", str(len(PNG)))
    # Bytes are sent whole, whatever part was asked for.
    assert fetch(address, "/made/a.png", headers={"Range": "bytes=0-1"})[0::2] == (200, PNG)
    status, fields, body = fetch(address, "/failed")
    assert status == 503 and PNG not in body and "content-disposition" not in fields, body
    status, fields, body = fetch(address, "/dressed")
    assert (status, body, fields["retry-after"]) == (201, PNG, "3") and fields["set-cookie"].startswith("a=b;"), fields

    note = (data / "note.txt").read_bytes()
    status, fields, body = fetch(address, "/stored/note.txt")
    assert (status, body, fields["accept-ranges"]) == (200, note, "bytes") and "set-cookie" in fields, fields
    assert fields["content-disposition"] == 'attachment; filename="note.txt"', fields
    tag = fields["etag"]
    size = len(note)
    for asked, first, last in [("0-0", 0, 0), ("2-5", 2, 5), ("4-", 4, size - 1), ("-3", size - 3, size - 1), ("-999", 0, size - 1), ("3-999", 3, size - 1)]:
        status, fields, body = fetch(address, "/stored/note.txt", headers={"Range": f"bytes={asked}"})
        assert (status, body) == (206, note[first:last + 1]), (asked, status, body)
        assert fields["content-range"] == f"bytes {first}-{last}/{size}" and fields["content-length"] == str(len(body)), fields
    # What cannot be read, several parts, and an old copy get the whole file.
    for headers in [{"Range": value} for value in ("bytes=5-2", "bytes=-", "bytes=a-b", "bytes=0-1,3-4", "lines=0-1", "bytes=9999999999999999-")] + [{"Range": "bytes=0-1", "If-Range": '"old"'}]:
        assert fetch(address, "/stored/note.txt", headers=headers)[0::2] == (200, note), headers
    assert fetch(address, "/stored/note.txt", headers={"Range": "bytes=0-1", "If-Range": tag})[0::2] == (206, note[:2])
    status, fields, body = fetch(address, "/stored/note.txt", headers={"Range": f"bytes={size}-"})
    assert (status, body, fields["content-range"]) == (416, b"", f"bytes */{size}")
    assert fetch(address, "/stored/note.txt", headers={"If-None-Match": tag})[0::2] == (304, b"")
    status, fields, body = fetch(address, "/stored/note.txt", "HEAD", {"Range": "bytes=0-1"})
    assert (status, body, fields["content-length"]) == (200, b"", str(size))
    assert fetch(address, "/stored/empty.bin")[0::2] == (200, b"")
    # A folder and a name nothing has.
    for name in ("folder", "none.txt", "none"):
        assert fetch(address, f"/stored/{name}")[0] == 404, name
    fields = fetch(address, "/renamed")[1]
    assert (fields["content-type"], fields["content-disposition"]) == ("application/pdf", 'attachment; filename="R-sum-final.pdf"')
    # Larger than a file of --public may be, and than any value.
    film = (data / "film.mp4").read_bytes()
    status, fields, body = fetch(address, "/film")
    assert status == 200 and body == film and fields["content-disposition"].startswith("inline;"), fields
    start = len(film) - 7
    assert fetch(address, "/film", headers={"Range": f"bytes={start}-"})[0::2] == (206, film[start:])
    # The file is no longer the one that was looked at.
    status, _, body = fetch(address, "/changed")
    assert status == 503 and b"more" not in body, (status, body)


def refused(address, later):
    """Nothing outside the folder, and no script shown as a page."""
    names = ["%2E%2E%2Fsecret.txt", "c%3A%5Cx"]
    if os.name == "posix":
        names += ["link.txt", "hard.txt"]
    for name in names:
        status, _, body = fetch(address, f"/stored/{name}")
        # kscript-lang#827 finds a second name only as it sends, so it says 503.
        refusals = (503,) if later and name == "hard.txt" else (400, 404, 500)
        assert status in refusals and b"secret" not in body, (name, status, body)
    for name in ("svg", "html", "xml", "js", "zip", "docx", "exe"):
        assert fetch(address, f"/shown/a.{name}")[0] == 500, name


def project(root, main, listen="kscript/routes", extra=None):
    app = root / f"app{len(list(root.iterdir()))}"
    app.mkdir()
    deps = {}
    for slug in PACKAGES:
        shutil.copytree(LIBRARIES / f"kscript-{slug}", app / f"kscript-{slug}")
        deps[f"kscript/{slug}"] = {"path": f"kscript-{slug}"}
    for name, source in (extra or {}).items():
        folder = app / name
        (folder / "src").mkdir(parents=True)
        (folder / "src/index.kscript").write_text(source, encoding="utf-8")
        spec = {"schemaVersion": 1, "kind": "library", "name": f"acme/{name}", "version": "1.0.0",
                "exports": {".": "src/index.kscript"}, "dependencies": {"kscript/http": {"shared": True}}}
        (folder / "kscript.json").write_text(json.dumps(spec))
        deps[f"acme/{name}"] = {"path": name, "listen": True}
    deps[listen]["listen"] = True
    (app / "main.kscript").write_text(main, encoding="utf-8")
    (app / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}))
    return app


def main():
    kscript = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        data = root / "data"
        (data / "folder").mkdir(parents=True)
        (root / "secret.txt").write_text("secret")
        (data / "note.txt").write_bytes(b"hello world")
        (data / "empty.bin").write_bytes(b"")
        (data / "film.mp4").write_bytes(os.urandom(17 * 1024 * 1024 + 3))
        if os.name == "posix":
            (data / "link.txt").symlink_to(root / "secret.txt")
            os.link(root / "secret.txt", data / "hard.txt")
        # A package that may answer requests still cannot pick a file to send.
        sender = 'import "kscript/http" as http\nexport fn send(request: http.Request): bool => http.respondFile(request, http.file("note.txt"))\n'
        app = project(root, 'import "acme/sender" as sender\nimport "kscript/http" as http\necho sender.send(http.receive())\n', extra={"sender": sender})
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
        assert done.returncode != 0 and json.loads(done.stdout)["diagnostics"][0]["code"] == "KS_GRANT", done
        # Nor can it make one up.
        maker = 'import "kscript/http" as http\nexport fn send(request: http.Request): bool => http.respondFile(request, http.File(name: "note.txt", size: 11, changed: 0))\n'
        (app / "sender/src/index.kscript").write_text(maker)
        done = subprocess.run([kscript, "lock", "main.kscript"], cwd=app, capture_output=True, text=True)
        assert done.returncode != 0 and json.loads(done.stdout)["diagnostics"][0]["code"] == "KS_PRIVATE", done

        app = project(root, MAIN)
        subprocess.run([kscript, "lock", "main.kscript"], cwd=app, check=True, capture_output=True)
        native = root / ("site.exe" if os.name == "nt" else "site")
        subprocess.run([kscript, "build", "main.kscript", "--out", str(native), "--locked"], cwd=app, check=True, capture_output=True)
        grants = ["--read", str(data), "--edit", str(data)]
        for command in ([kscript, "serve", "main.kscript", "--port", "0", *grants, "--locked"],
                        [str(native), "--serve", "--listen", "127.0.0.1:0", *grants]):
            (data / "changing.txt").write_bytes(b"first")
            with listening(command, app) as address:
                check(address, data)
        # The server logs a request for a link and one that would show a script.
        # A 503 is not counted as a failed request.
        later = holds_no_rights(app)
        failures = 7 + ((1 if later else 2) if os.name == "posix" else 0)
        with listening([kscript, "serve", "main.kscript", "--port", "0", *grants, "--locked"], app, failures) as address:
            refused(address, later)
        # Without --read there is no file to choose.
        with listening([kscript, "serve", "main.kscript", "--port", "0", "--locked"], app, 1) as address:
            assert fetch(address, "/stored/note.txt")[0] == 500
    print("file answers: VM and standalone passed")


if __name__ == "__main__":
    main()
