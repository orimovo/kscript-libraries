"""Check locked route blocks with a developer CLI and standalone binaries on private loopback."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE.parents[1] / "tests"))
from locks import committed  # noqa: E402
from web import HOST, listening, send, verify

FORM = b"Content-Type: application/x-www-form-urlencoded\r\n"
JSON = b"Content-Type: application/json\r\n"
BROWSER = b"Accept: text/html,application/xhtml+xml;q=0.9,*/*;q=0.8\r\n"


def post(address, path, payload=b"", headers=b"", method=b"POST"):
    """Status, content type and body of one request with a body."""
    head = method + b" " + path + b" HTTP/1.1\r\n" + HOST + headers + b"Content-Length: %d\r\n\r\n" % len(payload)
    raw = send(address, head + payload)
    fields, _, body = raw.partition(b"\r\n\r\n")
    lines = fields.split(b"\r\n")
    mime = next(line[14:] for line in lines if line.startswith(b"Content-Type: "))
    return int(lines[0].split()[1]), mime, body


def refusal(address, path, payload, headers, status=422, error="invalid", method=b"POST"):
    """The JSON of a refused body. Every problem has a message, whose wording is free."""
    found, mime, body = post(address, path, payload, headers, method)
    assert (found, mime) == (status, b"application/json"), (path, payload[:200], found, mime, body[:300])
    document = json.loads(body)
    assert document["error"] == error and document["message"], document
    if error == "invalid":
        first = document["problems"][0]
        assert [document[key] for key in ("path", "expected", "message")] == [
            first[key] for key in ("path", "expected", "message")], document
        assert all(problem["message"] for problem in document["problems"]), document
        return {problem["path"]: problem["expected"] for problem in document["problems"]}
    return document


def exercise(command, cwd, fixture):
    with listening(command, cwd) as (server, address):
        def check(line, status, expected=None, *, allow=None, payload=b"", headers=b"", mime=b"text/plain; charset=utf-8",
                  location=None):
            if payload:
                headers += b"Content-Length: %d\r\n" % len(payload)
            raw = send(address, line + b" HTTP/1.1\r\n" + HOST + headers + b"\r\n" + payload)
            verify(raw, status, expected, mime=mime, allow=allow, head_only=line.startswith(b"HEAD "), location=location)

        if fixture == "readme":
            check(b"GET /status", 200, b"ready")
            body = "Tea & café {request.body}".encode()
            check(b"POST /echo", 200, body, payload=body)
            check(b"POST /echo", 422)
            check(b"HEAD /echo", 405, allow=b"POST")
            check(b"POST /missing", 404)
            check(b"POST /echo", 400, headers=b"Content-Type: text/plain\r\n", payload=b"\xff")
            check(b"POST /echo", 413, headers=b"Content-Length: 917505\r\n")
        elif fixture == "timeout":
            check(b"GET /report", 200, b"ready")
            check(b"GET /quick", 200, b"ready")
        elif fixture == "route-groups":
            version = b"X-API-Version: 1\r\n"
            check(b"GET /ping", 200, b"pong")
            check(b"GET /challenge/7/input", 400)
            check(b"PUT /challenge/7/answer", 400)
            check(b"GET /challenge/7/input", 200, b"Challenge 7", headers=version)
            check(b"PUT /challenge/7/answer", 422, headers=version)
            check(b"PUT /challenge/7/answer", 200, b"7: tea", headers=version, payload=b"tea")
        elif fixture == "groups":
            check(b"GET /restricted", 200, b"ready")
            check(b"HEAD /restricted", 403)
            check(b"PUT /restricted", 403)
            check(b"POST /restricted", 405, allow=b"GET, HEAD, PUT")
            check(b"GET /never", 404)
            check(b"GET /challenge/007/input", 200, b"007")
            check(b"HEAD /challenge/007/input", 200, b"007")
            check(b"POST /challenge/007/input", 405, allow=b"GET, HEAD")
            check(b"PUT /challenge/7/answer", 200, b"7:ok", payload=b"ok")
            check(b"GET /challenge/7/items/a", 200, b"7/a")
            check(b"GET /challenge/7/items/a/secret", 404)
            check(b"GET /challenge/7/status", 200, b"ready")
            check(b"POST /named", 200, b"ready")
            check(b"GET /locked/nested", 429)
            check(b"GET /status", 200, b"ready")
        elif fixture == "wildcard":
            check(b"GET /orbit/new", 200, b"fixed")
            check(b"GET /orbit/A1", 200, b"one [A1]")
            check(b"GET /orbit/A1/x/y", 200, b"A1 [x/y]")
            check(b"GET /files", 200, b"tree []")
            check(b"HEAD /files/x", 200, b"tree [x]")
            check(b"GET /g", 200, b"tree []")
            check(b"POST /files/x", 405, allow=b"GET, HEAD")
            # Split on "/" first, then decode each segment exactly once.
            check(b"GET /orbit/a%20b", 200, b"one [a b]")
            check(b"GET /admin/keys", 403)
            # An escaped unreserved character would name a route the raw path does not show.
            for alias in (b"/%61dmin/keys", b"/admin/%6Beys", b"/%6Frbit/new", b"/orbit/%41", b"/files/a%2E"):
                check(b"GET " + alias, 400)
            # A decoded "/" or C1 control is refused in every segment.
            for alias in (b"/orbit/a%2Fb", b"/orbit/..%2Fx", b"/raw/a%2fb", b"/admin%2Fkeys", b"/orbit/%C2%80", b"/files/%C2%9F"):
                check(b"GET " + alias, 400)
            check(b"GET /caf%C3%A9/@x", 200, b"fixed")
            check(b"GET /orbit/%252e%252e", 200, b"one [%2e%2e]")
            check(b"GET /orbit/caf%C3%A9", 200, "one [caf\u00e9]".encode())
            check(b"GET /orbit/a@b:c", 200, b"one [a@b:c]")
            check(b"GET /a%20b", 200, b"fixed")
            check(b"GET /A%20b", 404)
            check(b"GET /raw/a%20b", 200, b"/raw/a%20b")
            for bad in (b"%", b"%2", b"%zz", b"%ff", b"%C0%AF", b"%E0%80%AF", b"%ED%A0%80", b"%C3", b".", b"..",
                        b"%2e", b"%2E%2e", b"%00", b"%0A", b"%1F", b"%7F", b"%5C"):
                check(b"GET /orbit/" + bad, 400)
                check(b"GET /files/x/" + bad, 400)
                check(b"GET /nowhere/" + bad, 400)
            for bad in (b"/orbit/", b"/orbit//x", b"//orbit", b"/files/x/", b"/nowhere/"):
                check(b"GET " + bad, 400)
            check(b"GET /files/a%2Fb", 400)
            check(b"POST /files/a%2Fb", 400)
            check(b"GET /orbit/A1/a%2Fb", 400)
            check(b"GET /guarded/open/a", 200, b"tree [open/a]")
            check(b"GET /guarded/shut", 403)
            check(b"GET /links", 200, b"/files/a%20b/c%25/%C3%A9 /files /a%20b /caf%C3%A9/@x")
            for method in (b"GET", b"POST", b"PUT", b"PATCH", b"DELETE", b"OPTIONS"):
                check(method + b" /any", 200, method)
            check(b"HEAD /any", 200, b"HEAD")
            check(b"GET /match", 200, b"GET")
            check(b"HEAD /match", 200, b"HEAD")
            check(b"DELETE /match", 200, b"DELETE")
            check(b"POST /match", 405, allow=b"GET, HEAD, DELETE")
        elif fixture == "params":
            check(b"GET /books/7", 200, b"book 7")
            check(b"HEAD /books/7", 200, b"book 7")
            check(b"GET /books/x", 404)
            check(b"GET /books/99999999999999999999", 404)
            # A typed literal that does not fit is not that route: the next one
            # answers, its guards do not run, and nothing else gives a 404.
            check(b"GET /shop/7", 200, b"code 7")
            check(b"GET /item/ABC-12", 200, b"sku ABC-12")
            check(b"GET /item/abc", 200, b"name abc")
            check(b"GET /shop/abc", 200, b"name abc")
            check(b"POST /shop/abc", 405, allow=b"GET, HEAD")
            check(b"GET /guarded/abc", 200, b"name abc")
            check(b"GET /only/abc", 404)
            check(b"POST /only/abc", 404)
            check(b"POST /only/7", 405, allow=b"GET, HEAD")
            check(b"GET /team/4/part/a", 200, b"team 4 a")
            check(b"GET /team/x/part/a", 200, b"other x a")
            check(b"POST /books/7", 405, allow=b"GET, HEAD")
            check(b"GET /tags/rust-lang", 200, b"rust-lang page 1")
            check(b"GET /tags/rust?page=3", 200, b"rust page 3")
            raw = send(address, b"GET /tags/rust?page=x HTTP/1.1\r\n" + HOST + b"\r\n")
            assert raw.startswith(b"HTTP/1.1 422 ") and json.loads(raw.partition(b"\r\n\r\n")[2])["path"] == "page", raw
            check(b"GET /tags/Rust_Lang", 404)
            check(b"GET /search?q=tea%20cup", 200, b"found tea cup")
            # A parameter with a default reads the query and is optional.
            check(b"GET /search", 200, b"found ")
            check(b"GET /search?q=%zz", 400)
            check(b"GET /legacy/7", 200, b"legacy 7")
            check(b"GET /never/x", 404)
            check(b"GET /never", 404)
        elif fixture == "failures":
            check(b"GET /books/1", 200, b"one")
            check(b"GET /books/2", 404)
            check(b"POST /books", 422)
            check(b"POST /books", 200, b"tea", payload=b"tea")
            check(b"GET /admin", 403)
            check(b"GET /broken", 500)
            check(b"GET /count", 500)
            check(b"GET /books/1", 200, b"one")
        elif fixture == "named":
            check(b"GET /books/7", 200, b"/books/7?tab=a%20b")
            check(b"GET /admin/books", 200, b"/admin/books /")
            check(b"GET /empty", 200, b"rejected")
            check(b"GET /encoded", 200, b"/books/x%3Fy rejected rejected")
        elif fixture == "views":
            # A handler returning a view answers HTML with every slot escaped for its context.
            check(b"GET /page", 200, b'<h1 class="b-7">Tea &amp; &lt;Toast&gt;</h1>', mime=b"text/html; charset=utf-8")
            check(b"GET /stray", 500)
            check(b"GET /form", 200, b'<form method="post"><button name="_action" value="up">+</button></form>', mime=b"text/html; charset=utf-8")
        elif fixture == "responses":
            # Text and web.Response handlers produce identical replies.
            for path in (b"/plain", b"/books/7"):
                text = send(address, b"GET /text" + path + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                value = send(address, b"GET /value" + path + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                assert text == value, (text, value)
                for method in (b"GET", b"HEAD"):
                    text = send(address, method + b" /text" + path + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                    value = send(address, method + b" /value" + path + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                    assert text == value, (text, value)
            check(b"GET /text/plain", 200, "café".encode())
            check(b"GET /value/books/7", 200, b"Book 7")
            check(b"GET /json", 200, b'{"ok":true}', mime=b"application/json")
            check(b"POST /made", 201, b"made")
            # An interface parameter is the form body. The query never fills it.
            check(b"POST /store", 303, b"", location=b"/value/books/3", headers=FORM, payload=b"title=T&pages=3")
            assert refusal(address, b"/store?pages=3", b"title=T", FORM) == {"pages": "Pages"}
            for payload in (b"title=T&pages=0", b"title=T&pages=x"):
                assert refusal(address, b"/store", payload, FORM) == {"pages": "Pages"}
            # A repeated field, another media type and no body all reject without running the handler.
            assert refusal(address, b"/store", b"title=T&pages=3&pages=4", FORM) == {"pages": "Pages"}
            refusal(address, b"/store", b"title=T&pages=3", b"", error="unreadable")
            # Every problem is reported, not only the first.
            assert refusal(address, b"/store", b"{}", JSON) == {"pages": "Pages", "title": "string"}
            # A session cookie rides only on a redirect or response, in kscript/auth's exact form.
            cookie = b"Set-Cookie: __Host-kscript=" + b"a" * 64 + b"; Path=/; Max-Age=60; Secure; HttpOnly; SameSite=Strict"
            for line, status in ((b"POST /login", 303), (b"POST /enter", 200)):
                raw = send(address, line + b" HTTP/1.1\r\n" + HOST + b"\r\n")
                assert raw.split(b"\r\n").count(cookie) == 1, raw
                assert raw.startswith(b"HTTP/1.1 %d " % status), raw
            # No cookie on a server error, and a malformed or foreign cookie never leaves the handler.
            assert b"Set-Cookie" not in send(address, b"POST /crash HTTP/1.1\r\n" + HOST + b"\r\n")
            for path in (b"/injected", b"/nul", b"/same-site-none", b"/foreign", b"/domain"):
                raw = send(address, b"POST " + path + b" HTTP/1.1\r\n" + HOST + b"\r\n", denied=True)
                assert b"Set-Cookie" not in raw and b"X-Injected" not in raw and b"evil.example" not in raw, (path, raw)
                assert not raw.startswith((b"HTTP/1.1 200", b"HTTP/1.1 303")), (path, raw)
            # A server error never carries the handler's body.
            check(b"GET /fail", 500)
            assert b"secret detail" not in send(address, b"GET /fail HTTP/1.1\r\n" + HOST + b"\r\n")
            check(b"GET /made", 405, allow=b"POST")
            # Named-route redirects stay on this origin, whatever the request.
            check(b"GET /moved/7", 303, b"", location=b"/value/books/7")
            # A "/" or dot value has no routable URL, so no Location leaves.
            for hostile in (b"%2F%2Fevil.example", b"https://evil.example/", b".."):
                check(b"GET /moved?id=" + hostile, 500)
            check(b"GET /moved?id=https:evil.example%0D%0AX:1", 303, b"",
                  location=b"/value/books/https%3Aevil.example%0D%0AX%3A1")
            check(b"GET /found", 302, b"", location=b"/value/books/x%3Fy?tab=a%20b")
            check(b"HEAD /found", 302, b"", location=b"/value/books/x%3Fy?tab=a%20b")
            check(b"GET /not-redirect", 500)
            # An over-long target is a route error with a bare 500, never an empty reply.
            check(b"GET /moved?id=" + b"%3F" * 700, 500)
        elif fixture == "json":
            kind = JSON

            def body(status, payload, path=b"/store", headers=kind, **expect):
                check(b"POST " + path, status, headers=headers, payload=payload, **expect)

            def invalid(payload, path, expected):
                assert refusal(address, b"/store", payload, kind) == {path.decode(): expected.decode()}

            book = b'{"title":"T","pages":3}'
            for headers in (kind, b"Content-Type: Application/JSON; charset=UTF-8\r\n"):
                body(303, book, headers=headers, expected=b"", location=b"/books/3")
            # JSON has its own types, so a text is not read as a number.
            invalid(b'{"title":"T","pages":"3"}', b"pages", b"Pages")
            invalid(b'{"title":"T","pages":0}', b"pages", b"Pages")
            invalid(b'{"title":"T"}', b"pages", b"Pages")
            check(b"PUT /books/7", 200, b"7 T 3", headers=kind, payload=book)
            # A body works up to the 917,504 bytes the server reads, whatever a character weighs.
            for size, letter in ((9000, "a"), (917504 - 24, "a"), ((917504 - 24) // 2, "\u00e9")):
                body(303, ('{"title":"%s","pages":3}' % (letter * size)).encode(), expected=b"", location=b"/books/3")
            # Not strict JSON, or more values than one body may hold: 400 with a reason, before the handler.
            deep = b'{"title":"T","pages":3,"x":' + b"[" * 60 + b"]" * 60 + b"}"
            many = b'{"title":"T","pages":3,"x":[' + b"1," * 10001 + b"1]}"
            for bad in (b"{", b'{"title":"T","pages":3,}', b'{"title":"T","pages":3,"pages":4}',
                        b"{'title':'T'}", b'{"title":"T","pages":3} x', deep, many, b"", b"nope", b" "):
                refusal(address, b"/store", bad, kind, status=400, error="unreadable")
                raw = send(address, b"PUT /books/7 HTTP/1.1\r\n" + HOST + kind + b"Content-Length: %d\r\n\r\n" % len(bad) + bad)
                assert raw.startswith(b"HTTP/1.1 400 "), raw
            body(400, b"\xff")
            # Valid JSON that is not an object, and other media types, keep answering 422.
            for other in (b"[1]", b"null", b"3", b'"text"'):
                refusal(address, b"/store", other, kind, error="unreadable")
            for headers in (b"", b"Content-Type: text/plain\r\n", b"Content-Type: application/json; charset=latin1\r\n",
                            b"Content-Type: application/problem+json\r\n"):
                refusal(address, b"/store", book, headers, error="unreadable")
                refusal(address, b"/store", b"{", headers, error="unreadable")
            check(b"POST /store", 413, headers=kind + b"Content-Length: 917505\r\n")
            # A lazy guard decides before the body is read, and no preflight grants another origin.
            foreign = kind + b"Origin: https://evil.example\r\n"
            body(403, book, path=b"/guarded", headers=foreign)
            body(403, b"{", path=b"/guarded", headers=foreign)
            body(303, book, path=b"/guarded", headers=kind + b"Origin: https://localhost\r\n",
                 expected=b"", location=b"/books/3")
            preflight = send(address, b"OPTIONS /store HTTP/1.1\r\n" + HOST
                             + b"Origin: https://evil.example\r\nAccess-Control-Request-Method: POST\r\n\r\n")
            assert preflight.startswith(b"HTTP/1.1 204") and b"Access-Control-" not in preflight, preflight
        elif fixture == "forms":
            def chosen(path, payload, status=200, headers=FORM):
                found, mime, body = post(address, path, payload, headers)
                assert (found, mime) == (status, b"application/json"), (payload, found, mime, body)
                return json.loads(body)

            # A field with a default may be left out. A form sends nothing for a box
            # without a tick or a list without a choice, so those stay false and empty.
            filled = {"name": "A", "role": "member", "seats": 2, "gift": True, "tags": [], "note": "none"}
            assert chosen(b"/join", b'{"name":"A"}', headers=JSON) == filled
            given = {"name": "A", "role": "admin", "seats": 5, "gift": False, "tags": ["x"], "note": None}
            assert chosen(b"/join", json.dumps(given).encode(), headers=JSON) == given
            assert chosen(b"/join", b"name=A") == {**filled, "gift": False}
            assert chosen(b"/join", b"name=A&seats=5&gift=on") == {**filled, "seats": 5}
            assert refusal(address, b"/join", b"{}", JSON) == {"name": "Title"}
            assert refusal(address, b"/join", b'{"name":"A","role":null}', JSON) == {"role": "string"}
            # A name sent more than once is a list, on any route.
            assert chosen(b"/plain", b"title=T&tags=a+b&tags=c%26d&colors=red&colors=blue") == {
                "title": "T", "tags": ["a b", "c&d"], "colors": ["red", "blue"]}
            # A field declared as a list takes one value or none too. An unknown field is still dropped.
            assert chosen(b"/choices", b"title=T&tags=a&role=admin&role=owner") == {"title": "T", "tags": ["a"]}
            assert chosen(b"/choices", b"title=T") == {"title": "T", "tags": []}
            assert chosen(b"/boxes", b"title=T&tags=a&ids=7") == {"title": "T", "tags": ["a"], "colors": [], "ids": [7], "gift": False}
            assert chosen(b"/boxes", b"title=T&gift=on&by=5&colors=red&mail=a%40example.test") == {
                "title": "T", "tags": [], "colors": ["red"], "ids": [], "gift": True, "by": 5, "mail": "a@example.test"}
            # A field that may be left out and was left blank was not sent.
            assert chosen(b"/boxes", b"title=T&by=&mail=+&gift=off") == {"title": "T", "tags": [], "colors": [], "ids": [], "gift": False}
            assert refusal(address, b"/boxes", b"title=T&gift=maybe&by=05&mail=a", FORM) == {"gift": "bool", "by": "int", "mail": "email"}
            assert refusal(address, b"/boxes", b'{"title":"T","tags":"a","colors":[],"ids":["1"],"gift":"on"}', JSON) == {
                "gift": "bool", "ids[0]": "int", "tags": "list<string>"}
            assert chosen(b"/choices", b"title=T&ids=7&ids=-3&tags=7")["ids"] == [7, -3]
            assert chosen(b"/choices", b"title=T&tags=7&tags=8")["tags"] == ["7", "8"]
            # A field that is not a list takes one value, and each bad item is named.
            assert refusal(address, b"/choices", b"title=a&title=b&tags=x", FORM) == {"title": "Title"}
            assert refusal(address, b"/choices", b"title=T&colors=red&colors=pink&ids=1&ids=02&ids=99999999999999999999", FORM) == {
                "colors[1]": "Color", "ids[1]": "int", "ids[2]": "int"}
            # A repeated control field is never a list. JSON says what is a list itself.
            refusal(address, b"/choices", b"title=T&_token=a&_token=b", FORM, error="unreadable")
            assert refusal(address, b"/choices", b'{"title":"T"}', JSON) == {"tags": "list<string>"}
            # A query value that does not convert is not reported as a missing one.
            missing = json.loads(post(address, b"/choices", b"{}", JSON)[2])
            wrong = json.loads(send(address, b"GET /paged?page=x HTTP/1.1\r\n" + HOST + b"\r\n").partition(b"\r\n\r\n")[2])
            assert wrong["path"] == "page" and wrong["message"] not in {problem["message"] for problem in missing["problems"]}, wrong
            for path in (b"POST /closed", b"POST /closed/small"):
                check(path, 403, headers=FORM, payload=b"title=T")
            check(b"POST /required", 404, headers=FORM, payload=b"title=T")
            assert chosen(b"/required", b"title=T", headers=FORM + b"X-Tagged: 1\r\n")["tags"] == []
            refusal(address, b"/choices", b"title=T%zz", FORM, error="unreadable")
            for long in (b"title=T&tags=" + b"a" * 8192, b"title=T" + b"&tags=a" * 128):
                refusal(address, b"/choices", long, FORM, status=413, error="unreadable")
            # A lower limit for one route counts bytes and holds for every kind of body.
            fits = b'{"title":"T","tags":["%s"]}'
            assert chosen(b"/small", fits % (b"a" * (200 - len(fits) + 2)), headers=JSON)["title"] == "T"
            for payload, headers in ((fits % (b"a" * (201 - len(fits) + 2)), JSON), (fits % ("\u00e9" * 90).encode(), JSON),
                                     (b"title=T&tags=" + b"a" * 200, FORM)):
                assert refusal(address, b"/small", payload, headers, status=413, error="too_large")["limit"] == 200
            assert refusal(address, b"/small/raw", b"a" * 21, b"", status=413, error="too_large")["limit"] == 20
            check(b"POST /small/raw", 200, b"raw", payload=b"a" * 20)

            def page(payload, status, headers=FORM + BROWSER, path=b"/book"):
                found, mime, body = post(address, path, payload, headers)
                assert (found, mime) == (status, b"text/html; charset=utf-8"), (found, mime, body)
                text = body.decode()
                shown = {name: "".join(re.findall('<p class="%s">(.*?)</p>' % name, text)) for name in ("all", "title", "seats", "from", "password")}
                values = dict(re.findall(r'<input name="(\w+)" value="(.*?)">', text))
                ticked = re.findall(r'name="tags" value="(\w+)" checked', text)
                assert 'type="password" name="password" value=""' in text and 'name="_token" value=""' in text, text
                return values, ticked, shown, text

            # A browser gets the form back, with what was typed and a message at each
            # field. A handler that reads the form and a typed one answer the same.
            secret = b"&password=hunter2&card=4111&_token=" + b"a" * 64
            wrong = b"title=&seats=nine&from=5&to=2&password=hunter2"
            for path in (b"/book", b"/reserve", b"/reserve/later"):
                values, ticked, shown, text = page(b"title=%22%3E%3Cscript%3E&seats=nine&tags=late&from=5&to=2" + secret, 422, path=path)
                assert values == {"title": "&quot;&gt;&lt;script&gt;", "seats": "nine", "from": "5", "to": "2", "card": ""}, values
                assert ticked == ["late"] and shown["seats"] == "One to eight seats", (ticked, shown)
                assert shown["from"] and not shown["title"] and not shown["password"], shown
                assert not any(kept in text for kept in ("hunter2", "4111", "a" * 64, "<script>")), text
                values, ticked, shown, _ = page(b"title=&seats=9", 422, path=path)
                assert (values["title"], values["seats"], ticked) == ("", "9", []), (values, ticked)
                assert shown["title"] and shown["seats"] and shown["password"], shown
                # The application's own check uses the same page.
                values, _, shown, text = page(b"title=Taken&seats=2&from=1&to=2" + secret, 422, path=path)
                assert values["title"] == "Taken" and values["card"] == "" and shown["title"] == "Pick another title", (values, shown)
                assert "hunter2" not in text and "4111" not in text, text
                # A form that could not be read keeps its status and says so once.
                values, _, shown, _ = page(b"title=" + b"a" * 8200, 413, path=path)
                assert shown["all"] and not values["title"], shown
                page(b"title=%zz", 400, path=path)
                check(b"POST " + path, 201, b"booked 2 late", headers=FORM + BROWSER, payload=b"title=T&seats=2&tags=late&from=1&to=2" + secret)
                # Anything else gets JSON, a form sent without a browser included.
                for headers in (FORM, FORM + b"Accept: application/json\r\n"):
                    assert refusal(address, path, wrong, headers) == {"seats": "Seats", "title": "Title", "": "Booking"}
                    assert b"hunter2" not in post(address, path, wrong, headers)[2]
                    assert refusal(address, path, b"title=Taken&seats=2&from=1&to=2&password=hunter2", headers) == {"title": ""}
            # JSON has its own types. A page that reads a form reads nothing else.
            sent = b'{"title":"","seats":"nine","from":5,"to":2,"password":"hunter2","tags":[]}'
            for path in (b"/reserve", b"/reserve/plain/json"):
                assert refusal(address, path, sent, JSON + BROWSER) == {"seats": "Seats", "title": "Title", "": "Booking"}
                assert b"hunter2" not in post(address, path, sent, JSON + BROWSER)[2]
                refusal(address, path, b"[1]", JSON, error="unreadable")
                refusal(address, path, b"{", JSON, status=400, error="unreadable")
            refusal(address, b"/book", sent, JSON, status=415, error="unreadable")
            refusal(address, b"/book", b"title=T", b"Content-Type: text/plain\r\n", status=415, error="unreadable")
            # Without a page, `web.refuse` answers the same JSON, for a browser too.
            assert refusal(address, b"/reserve/plain/json", b"title=Taken&seats=2&from=1&to=2&password=p", FORM + BROWSER) == {"title": ""}
            # The page keeps the headers it chose. A page that fails on purpose keeps its status.
            head = send(address, b"POST /reserve/later HTTP/1.1\r\n" + HOST + FORM + BROWSER + b"Content-Length: %d\r\n\r\n" % len(wrong) + wrong)
            assert head.startswith(b"HTTP/1.1 422 ") and b"Retry-After: 30" in head, head
            assert post(address, b"/reserve/busy", wrong, FORM + BROWSER)[0] == 503
            # A guard answers before the body is read, and no other failure shows the page.
            check(b"POST /reserve/closed", 403, headers=FORM + BROWSER, payload=wrong)
            good = b"&seats=2&from=1&to=2&password=p"
            check(b"POST /reserve", 500, headers=FORM + BROWSER, payload=b"title=Typed" + good)
            check(b"POST /reserve", 422, headers=FORM + BROWSER, payload=b"title=Bare" + good)
            # The first visit is filled from the application, never with a password.
            raw = send(address, b"GET /book HTTP/1.1\r\n" + HOST + b"\r\n").decode()
            assert 'name="title" value="New"' in raw and 'name="seats" value="2"' in raw and "never" not in raw, raw
            assert re.findall(r'name="tags" value="(\w+)" checked', raw) == ["late"], raw
        elif fixture == "resource":
            # Only the actions the module exports are routed, in resource order.
            check(b"GET /books", 200, b"index")
            check(b"GET /books/create", 200, b"create form")
            check(b"POST /books", 200, b"stored")
            check(b"GET /books/7", 200, b"show 7")
            check(b"PUT /books/7", 200, b"updated 7")
            check(b"PATCH /books/7", 200, b"updated 7")
            check(b"GET /books/7/edit", 404)
            check(b"DELETE /books/7", 405, allow=b"GET, HEAD, PUT, PATCH")
            check(b"GET /admin/notes/3", 200, b"show 3")
            check(b"GET /links", 200, b"/shelf /shelf/a%20b /list/7 /list")
            check(b"GET /shelf/x", 200, b"show x")
            check(b"POST /shelf", 405, allow=b"GET, HEAD")
            check(b"PUT /shelf/x", 405, allow=b"GET, HEAD")
            check(b"GET /shelf/create", 200, b"show create")
            check(b"POST /list", 405, allow=b"GET, HEAD")
        elif fixture in ("can", "policy"):
            ann, bob, admin = (b"X-User: %s\r\n" % name for name in (b"ann", b"bob", b"admin"))
            check(b"GET /books/1", 200, b"book 1 by ann")
            for path in (b"/books/9", b"/books/x", b"/books/01"):
                check(b"GET " + path, 404)
                check(b"PUT " + path, 404, headers=ann)
            check(b"PUT /books/1", 200, b"edited 1", headers=ann)
            check(b"PUT /books/2", 403, headers=ann)
            check(b"PUT /books/1", 403, headers=bob)
            check(b"PUT /books/1", 403)
            check(b"DELETE /books/1", 403, headers=ann)
            check(b"DELETE /books/1", 200, b"removed 1", headers=admin)
            check(b"DELETE /books/9", 404, headers=admin)
            # A guard reads the path only: a query value never authorises.
            assert refusal(address, b"/by-id/2?book=1", b"", ann, method=b"PUT") == {"book": ""}
            # A denial is a bare status. The authorize message never leaves.
            reply = send(address, b"DELETE /books/1 HTTP/1.1\r\n" + HOST + ann + b"\r\n")
            assert b"Not authorized" not in reply, reply
        elif fixture == "denied":
            check(b"GET /private", 403)
            check(b"HEAD /private", 403)
            check(b"PUT /private", 403, payload=b"secret")
            check(b"GET /busy", 429)
            check(b"POST /private", 405, allow=b"GET, HEAD, PUT")
            check(b"GET /other", 404)
            check(b"GET /private", 400, headers=HOST)
        else:
            for method in (b"GET", b"HEAD"):
                check(method + b" /notes?q=1", 200, "café".encode())
            for method in (b"POST", b"PUT", b"PATCH", b"DELETE"):
                check(method + b" /notes", 200, method.lower())
            check(b"OPTIONS /other", 200, b"options")
            check(b"GET /special", 200, b"ordinary")
            check(b"HEAD /special", 200, b"special")
            check(b"POST /special", 405, allow=b"HEAD, GET")
            check(b"OPTIONS /notes", 204, b"", allow=b"GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS")
            check(b"GET /Notes", 404)
            # Literals compare with the decoded segment.
            check(b"GET /two%20words", 200, b"literal")
            check(b"GET /two%2520words", 404)
            check(b"GET /notes?bad=%xz", 400)
            check(b"GET /notes", 400, headers=HOST)
            check(b"TRACE /notes", 405, allow=b"GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS")
            assert not send(address, b"GET /notes HTTP/1.1\r\n", denied=True)
            check(b"GET /notes", 200, "café".encode())
        assert server.poll() is None


def run(kscript, root):
    app = root / "app"
    deps = {}
    for slug in ("routes", "http", "middleware", "policy", "router", "web", "query", "json", "view", "html", "component"):
        package = PACKAGE.parent / ("kscript-" + slug)
        shutil.copytree(package, app / package.name)
        deps["kscript/" + slug] = {"path": package.name}
    entry = app / "main.test.kscript"
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")

    def manifest():
        data = {"schemaVersion": 1, "dependencies": deps}
        (app / "kscript.json").write_text(json.dumps(data), encoding="utf-8")

    def cli(action, *args, error=None):
        flags = [] if action == "lock" else ["--locked"]
        result = subprocess.run([kscript, action, entry.name, *args, *flags], cwd=app,
                                capture_output=True, timeout=120)
        assert (result.returncode == 0) == (error is None), result
        doc = json.loads(result.stdout)
        if error:
            assert doc["diagnostics"][0]["code"] == error, doc
        else:
            return doc["result"]

    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    example = readme.split("```kscript\n", 1)[1].split("\n```", 1)[0]
    entry.write_text(example, encoding="utf-8")
    manifest()
    cli("lock", error="KS_GRANT")
    deps["kscript/routes"]["listen"] = True
    manifest()

    for fixture in ("readme", "site", "denied", "groups", "failures", "responses", "views", "named", "params", "can", "policy", "resource", "wildcard", "json", "forms", "timeout", "route-groups"):
        if fixture == "route-groups":
            entry = app / "main.kscript"
            shutil.copytree(PACKAGE.parents[1] / "examples" / fixture, app, dirs_exist_ok=True)
            assert entry.read_text().strip() == readme.split("```kscript\n")[2].split("\n```")[0]
            committed(kscript, app, "lock", entry.name)
        else:
            if fixture != "readme":
                shutil.copyfile(PACKAGE.parents[1] / "tests/fixtures/routes" / (fixture + ".test.kscript"), entry)
            if fixture in ("can", "policy"):
                shutil.copyfile(PACKAGE.parents[1] / "tests/fixtures/routes/shelf.kscript", app / "shelf.kscript")
            if fixture == "resource":
                shutil.copyfile(PACKAGE.parents[1] / "tests/fixtures/routes/books.kscript", app / "books.kscript")
            cli("lock")
        cli("check")
        graph = cli("tree", "--why", "kscript/routes")
        assert graph["listenDelegated"] and not graph["effectiveGrants"], graph
        # A manifest main with a listen delegation serves under run (lang #85),
        # so only the other entry files still need an explicit grant.
        if fixture != "route-groups":
            cli("run", error="KS_GRANT")
        exe = root / (fixture + ".exe" if os.name == "nt" else fixture)
        cli("build", "--out", exe)
        denied = subprocess.run([exe], cwd=root, capture_output=True, timeout=10)
        assert denied.returncode and (b"KS_GRANT" in denied.stderr or b"Start it with --serve" in denied.stderr), denied
        exercise([kscript, "serve", entry.name, "--port", "0", "--locked"], app, fixture)
        exercise([exe, "--serve", "--listen", "127.0.0.1:0"], root, fixture)
        print(f"Verified {fixture} on the locked VM and standalone", flush=True)

    # The application's own files never drift the lock (lang #76), but a changed
    # package under it always does.
    with (app / "policies.kscript").open("a", encoding="utf-8") as policies:
        policies.write("\n// changed after locking\n")
    cli("check")
    with (app / "kscript-policy/src/index.kscript").open("a", encoding="utf-8") as package:
        package.write("\n// changed after locking\n")
    cli("check", error="KS_LOCK_DRIFT")

    imports = 'import "kscript/routes" as routes\n'
    imports += 'import "kscript/policy" as policy\nimport "kscript/http" as http\n'
    for source, error in [
        ('routes Named() { get("/") { return "ok" } }', "KS_SIGNATURE"),
        ('policy Invalid(failure: 200) { fn allowed(request: http.Request): bool => true }', "KS_REFINEMENT"),
        ('policy Invalid { fn allowed(request: string): bool => true }', "KS_SIGNATURE"),
        ('fn ok(): string => "ok"\nroutes { get("/", ok)->require(true) }', "KS_TYPE"),
        ('routes { get(path: 1) { return "ok" } }', "KS_TYPE"),
        ('routes(with: true) { get(path: "/") { return "ok" } }', "KS_TYPE"),
        ('routes { get(path: "/") { return 1 } }', "KS_TYPE"),
        ('routes { get(path: "/") {\nif true { return "a" }\nreturn {status: 200, body: "", contentType: "text/plain", allow: ""}\n} }', "KS_TYPE"),
                # The old context parameter is renamed (F22).
        ('fn ok(ctx: routes.Context): string => "ok"\nroutes { get("/", ok) }', "KS_RENAMED"),
        ('routes { post(path: "/") }', "KS_SIGNATURE"),
        ('routes { unknown(path: "/") { return "ok" } }', "KS_CALL"),
        ('routes { group("/", true) { get("/") { return "ok" } } }', "KS_TYPE"),
        # A decision computed before routing is not a lazy guard.
        ('fn ok(): string => "ok"\nroutes { get("/", ok)->use(true) }', "KS_ARGUMENT"),
        ('fn ok(): string => "ok"\nroutes { get("/", ok)->use(ok) }', "KS_TYPE"),
        ('fn ok(ctx: int): string => "ok"\nroutes { get("/", ok) }', "KS_ROUTE_PARAM"),
        ('fn ok(form: map): string => "ok"\nroutes { get("/:form", ok) }', "KS_TYPE"),
        ('fn ok(ids: list<int>): string => "ok"\nroutes { get("/:ids", ok) }', "KS_TYPE"),
        # `->can` is a lazy guard (F16): a function, a bool result, text or model parameters.
        ('fn ok(): string => "ok"\nroutes { get("/", ok)->can(true) }', "KS_ARGUMENT"),
        ('fn ok(): string => "ok"\nroutes { get("/", ok)->can(ok) }', "KS_TYPE"),
        ('fn g(ids: list<int>): bool => true\nfn ok(): string => "ok"\nroutes { get("/", ok)->can(g) }', "KS_TYPE"),
        ('echo policy.authorize("yes")', "KS_TYPE"),
        ('echo hostReceive("x")', "KS_CALL"),
        # Route names come from source (F12): unknown, duplicate, computed, missing parameter.
        ('fn ok(): string => routes.url(nowhere)\nroutes { get("/", ok)->name(home) }', "KS_NAME"),
        ('fn ok(): string => "ok"\nroutes { get("/", ok)->name(home)\nget("/x", ok)->name(home) }', "KS_DUPLICATE"),
        ('fn ok(): string => "ok"\nlet p = "/"\nroutes { get(p, ok)->name(home) }', "KS_ROUTE_NAME"),
        ('fn ok(): string => routes.url(item)\nroutes { get("/:id", ok)->name(item) }', "KS_ROUTE_PARAM"),
    ]:
        entry.write_text(imports + source, encoding="utf-8")
        cli("lock", error=error)
    request = 'let req = {status: 200, method: "GET", path: "/", query: "", headers: {}, body: ""}\n'
    # Matching the public fields cannot install a method or authorise a request.
    # An omitted `allowed` denies, so a forged value never authorises.
    entry.write_text(imports + request + 'let fake: policy.Policy = {name: "fake", failure: 403}\n'
                     'echo fake->allowed(req)', encoding="utf-8")
    cli("lock")
    assert cli("run")["output"] == "false"
    for source in [
        'policy Invalid(failure: http.ok) { fn allowed(request: http.Request): bool => true }',
        'let _ = routes.block(with: {allowed: false, failure: req.status}, request: req)',
        'let _ = routes.group(routes.block(request: req), "/", {allowed: false, failure: req.status})',
        'let _ = routes.guardUse(routes.get(routes.block(request: req), "/"), false, req.status)',
        'let _ = routes.guardCan(routes.get(routes.block(request: req), "/"), false, req.status)',
    ]:
        entry.write_text(imports + request + source, encoding="utf-8")
        cli("lock")
        cli("run", error="KS_REFINEMENT")
    for source in [
        'let _ = routes.group(routes.block(request: req), "relative")',
        'let _ = routes.get(routes.block(request: req), "/:id/:id")',
        'let _ = routes.get(routes.block(request: req), "relative")',
        'let _ = routes.get(routes.block(request: req), "/?query")',
        'let _ = routes.get(routes.block(request: req), "/#fragment")',
        'let _ = routes.get(routes.block(request: req), "/trailing/")',
        'let _ = routes.match(routes.block(request: req), "/", [])',
        'let _ = routes.get(routes.block(request: req), "/a%20b")',
        'let _ = routes.group(routes.block(request: req), "/%61")',
    ]:
        entry.write_text(imports + request + source, encoding="utf-8")
        cli("lock")
        cli("run", error="KS_THROW")
    with (app / "kscript-routes/src/index.kscript").open("a", encoding="utf-8") as package:
        package.write("\n// changed after locking\n")
    cli("check", error="KS_LOCK_DRIFT")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kscript", type=Path)
    with tempfile.TemporaryDirectory() as tmp:
        run(parser.parse_args().kscript.resolve(strict=True), Path(tmp).resolve())
