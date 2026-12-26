# Bounded HTTP client

`kscript/client` sends HTTP requests through the optional `kscript-services` provider, with text, with [bytes](#pictures-and-other-bytes) or into [a file](#download-into-a-folder). The project declares the adapter, the HTTP types and the library that can invoke the adapter. For sibling package directories, add these entries to the application's `dependencies`.

```json
{
  "kscript/client": {"path": "kscript-client", "service": true},
  "kscript/http": {"path": "kscript-http"},
  "kscript/service": {"path": "kscript-service"}
}
```

Keep the provider in an operator-controlled directory. Save `{"origins":["https://api.example.org"]}` as `kscript-services.json` beside the executable, with mode 0600 on Unix. Run `kscript lock main.kscript`, then `kscript run main.kscript --service /absolute/path/to/kscript-services --locked`.

```kscript
import "kscript/client" as client
import "kscript/http" as http

let reply = client.request(http.Method.POST, "https://api.example.org/notes",
    body: '{"title":"Lunch"}', headers: [["Content-Type", "application/json"]],
    timeout: 2s, maxBytes: 65536)
if reply.ok { echo reply.body }
```

`client.get(url, timeout: 3.5s, maxBytes: 524288, headers: null)` uses the same defaults. A [Response](src/types.kscript) has `ok` for 2xx, a nullable `http.StatusCode`, a UTF-8 body and ordered values for each header name. Use `reply->header("Content-Type")` for the first value or iterate `reply.headers` for all pairs. A completed non-2xx response retains the status, headers and body with code `http`. A failed transfer has null status and no partial data.

| Code | Meaning |
| --- | --- |
| `denied` | Origin outside the grant or service disabled |
| `input`, `limit` | Invalid arguments or exceeded size limit |
| `timeout`, `network` | Deadline, DNS, TLS or connection failure |
| `encoding` | A `Content-Encoding`, or text that is not UTF-8. Ask for [bytes](#pictures-and-other-bytes) |
| `protocol`, `unavailable` | A malformed reply, or a provider that is missing or too old for the call |
| `busy`, `full`, `lost`, `gone` | Only for [slow servers](#wait-for-a-slow-server) |

A `parallel` entry may call `get`, `getBytes` and `head`, but not `request` (also with `GET`), `post` or a download. `GET` is a read by convention only: a server that changes state on `GET` still does. `head` refuses method override headers with `read_only`. This needs KScript 0.12.0 or later and `kscript-services` 0.1.0-rc.15 or later.

An operator can also allow [any public HTTPS address](../../services/README.md#call-any-public-address) or name a [proxy](../../services/README.md#send-requests-through-a-proxy).

An origin grants the whole host, scheme and port. Configure trusted HTTPS origins without paths, queries, wildcards, credentials or fragments. Plain HTTP requires an explicitly listed numeric loopback origin. The provider checks TLS certificates and hostnames, takes no proxy from the environment and returns redirects to the caller, so see [`follow`](#redirects-and-cookies). It does not retry requests, so see [`retry`](#try-again). A failed write may already have taken effect.

One deadline covers DNS through the last body chunk, from 1 ms to 15 minutes. In a web page it is at most 4 seconds. A request body is at most 1 MiB, or 64 MiB [in pieces](#forms-and-large-bodies). A response body is at most 524,288 bytes, or what `maxBytes` says, up to 917,504. Over 524,288 bytes either way needs `kscript-services` 0.1.0-rc.20. URLs use ASCII and at most 8,192 bytes. Both directions allow 64 headers, 8 KiB per name/value pair and 32 KiB total. From `kscript-services` 0.1.0-rc.19 a request without a `User-Agent` header is sent with `User-Agent: KScript`. The client rejects duplicate request headers and reserves framing, connection, encoding negotiation, host and proxy headers. GET and HEAD must have empty request bodies.

## Wait for a slow server

A script or a job gives a longer `timeout:`, up to 15 minutes.

```kscript
import "kscript/client" as client

let report = client.get("https://api.example.org/report", timeout: 2m)
if not report.ok => throw Report "No report: {report.code}"
echo report.body
```

A web page has five seconds. Start the request in one page and read the answer in a later one.

```kscript
import "kscript/client" as client
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

fn begin(): string => client.start(http.Method.GET, "https://api.example.org/report", timeout: 5m)
fn read(task: client.Task): web.Response {
    let answer = client.result(task)
    if answer == null => return routes.text("Not yet", http.accepted)
    return routes.text(answer.body, answer.ok ? http.ok : http.serviceUnavailable)
}

routes {
    post("/report", begin)
    get("/report/:task", read)
}
```

| Rule | |
| --- | --- |
| `start(method, url, body, headers, timeout = 2m, maxBytes)` | Sends now and returns a `Task`. `startBytes` takes bytes |
| `result(task)` | Null while the other server works, then the `Response`. `resultBytes` gives bytes |
| Who may read it | Any worker, for an hour, and for a minute after the first time |
| ⚠️ The task | 64 random characters. Whoever has it can read the answer, so keep it with the person who started it |
| Never sent twice | `lost` means that the service ended while it waited. The request may have arrived |
| Not sent | `start` throws `ClientError` with a `code`: `busy` when 8 already wait, `full` when 64 MiB of answers wait to be read |
| `gone` | The answer is too old, was read, or there never was one |
| In a page | `get`, `post` and `request` with more than 4 seconds throw `ClientError` with the code `page`. Nothing is sent |
| Kept in | The state file of `kscript-services`. The answer is there as plain text, the request never is |

This needs `kscript-services` 0.1.0-rc.23. Check: `python3 -B tests/client_waits.py KSCRIPT SERVICE`.

## Pictures and other bytes

```kscript
import "kscript/client" as client
import "kscript/http" as http

let picture = client.getBytes("https://images.example.org/cat.png")
if not picture.ok => throw Picture "No picture: {picture.code}"
let sent = client.requestBytes(http.Method.PUT, "https://store.example.org/cat.png", picture.body,
    headers: [["Content-Type", picture->header("Content-Type") ?? "image/png"]])
echo "{sent.status}"
```

`getBytes(url, timeout, maxBytes)` and `requestBytes(method, url, body, headers, timeout, maxBytes)` have the limits of `request`. A `BytesResponse` is a `Response` whose `body` is [`bytes`](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#bytes): `body->utf8Text()` gives text, or null, and `body->toBase64()` text for any contents.

## Forms and large bodies

```kscript
import "kscript/client" as client
import "kscript/io" as io

let film = fn(from: int) => io.readBytes("film.mp4", from: from, length: 1048576)
let sent = client.postForm("https://api.example.org/videos", [
    client.field("title", "Lunch"),
    client.file("note", "note.txt", "Tea"->toBytes(), type: "text/plain"),
    client.fileFrom("film", "film.mp4", film, type: "video/mp4"),
])
echo "{sent.status}"
```

| Call | Sends |
| --- | --- |
| `postForm(url, parts, headers, timeout, maxBytes)` | `multipart/form-data` with `field`, `file` and `fileFrom` parts |
| `upload(method, url, pieces, headers, timeout, maxBytes)` | The bytes of `pieces(from)` as the whole body, until a piece is empty |

- Up to 64 MiB in all. A script waits up to `timeout`, 2 minutes if you give none. A page has 4 s.
- A function of yours that reads a file needs `"handlers": true` beside `kscript/client` in `kscript.json`, and `--read`.

## Try again

```kscript
import "kscript/client" as client

let reply = client.retry(fn() => client.get("https://api.example.org/notes"), tries: 4, wait: 1s)
echo "{reply.status} {reply->reason()}"
```

- `retry` sends again after `network`, `timeout`, 429, 502, 503 and 504. It waits `wait`, then twice as long each time, or as long as `Retry-After` says, up to a minute.
- ⚠️ A write that failed may have arrived. Repeat only what is safe to do twice.
- Not in a page: use a [job](../kscript-job/README.md).

## Redirects and cookies

```kscript
import "kscript/client" as client

var jar = client.jar()
let signedIn = client.post("https://app.example.org/login", "user=ada")
jar = jar->keep("https://app.example.org/login", signedIn)
let page = client.follow("https://app.example.org/me", jar: jar)
echo "{page.reply.status} {page.url} {page.redirects}"
```

| Call | Result |
| --- | --- |
| `reply->cookies()` | What the answer sets: `name`, `value`, `path`, `maxAge`, `expires`, `until` (Unix milliseconds), `secure`, `httpOnly` |
| `jar->keep(url, reply)`, `jar->headersFor(url)` | A jar between calls, and the `Cookie` header for a call |
| `follow(url, headers, max = 5, jar, timeout, maxBytes)` | GET through redirects: `reply`, `url`, `redirects`, `jar` |
| `reply->reason()` | The standard words of the status, such as `Not Found` |

- A cookie goes back only to the host and port that set it. `Domain` is not followed.
- A jar stops sending a cookie once its `Max-Age` or `Expires` has passed.
- A cookie without `Path` is for the folder of the address that set it. `cookies()` shows its `path` as `""`.
- Every address of a redirect has to be a granted origin, or a public one with [`anyPublicOrigin`](../../services/README.md#call-any-public-address). ⚠️ With it, check a URL from a user: it and its redirects can name a listed origin, a private one too. Another origin gets none of your headers but `Accept`, `Accept-Language` and `User-Agent`.

Forms, tries, redirects and cookies need `kscript-services` 0.1.0-rc.33. Check: `python3 -B tests/client_web.py KSCRIPT SERVICE`.

## Download into a folder

A file that is too large for a value goes straight into the folder of `--write`, with at most 256 KiB of it in memory.

```kscript
import "kscript/client" as client

let film = client.download("https://media.example.org/film.mp4", "film.mp4", timeout: 10m, maxBytes: 2000000000)
if not film.ok => throw Film "Not downloaded: {film.code}"
echo "{film.size} bytes, {film.sha256}"
```

Give the package the right to save, beside the one for the service, and run `kscript lock main.kscript` again.

```json
{"kscript/client": {"path": "kscript-client", "service": true, "write": true}}
```

```sh
kscript run main.kscript --service /absolute/path/to/kscript-services --write files --locked
```

| Call | A name that is taken | Manifest and flag |
| --- | --- | --- |
| `download(url, to, headers, timeout = 5s, maxBytes = 67108864)` | `exists`, and the other server is not asked | `"write": true`, `--write` |
| `downloadOver(…)`, the same arguments | Replaced once the new file is whole | `"edit": true`, `--edit` |

- A program that calls neither needs neither right.
- The file has its name only when all of it is there and on disk. Whatever goes wrong before that leaves nothing behind.
- `ok` is false for a status other than 2xx, with `code` `http`, the `status` and the headers. A redirect is not followed.
- `sha256` is the digest of what was saved. Compare it with one you got another way when the file matters.
- `timeout` goes up to 15 minutes, `maxBytes` up to 4 GiB. A server that sends nothing for 5 seconds ends in `timeout` too. In a web request the 5 seconds of the request end it, so download large files in a [job](../kscript-job/README.md).
- `disk` means that the folder could not take the file, for example because it is full.
- Nothing continues a download that stopped. A name outside the folder, or a missing flag, stops the program with `KS_GRANT` before the other server is asked.

Bytes and downloads need `kscript-services` 0.1.0-rc.20. An older one answers `unavailable`, and nothing is sent.

## Answer calls in a test

⚠️ From KScript 0.18.0.

```text
import "kscript/client" as client

fn testRates() {
    client.fake([client.reply("https://api.example.com/rates", body: "[1]")])
    assert(loadRates() == [1])
    assert(client.sent()[0].method == "GET")
}
```

| Rule | Detail |
| --- | --- |
| No connection | Once `fake` is called, no web call of this library goes out. No `--service` is needed |
| Match | The whole address, and the method when `reply` names one. The first that fits answers |
| Any other call | Fails the test with `KS_TEST_FAKE`. The report lists what had no reply |
| Downloads | `download` and `downloadOver` fail with `KS_TEST_FAKE` |
| `jsonString` | Reads through the provider as always, so it needs `--service` |
| Ends | With the test case. Only the application may call `fake` and `sent` |

## Checks

`python3 -B tests/client_files.py KSCRIPT SERVICE` covers bytes and downloads. The [loopback tests](../../tests/webstack.py) cover both KScript backends, origin checks, grants, chunked bodies, timeouts and TLS refusal.

## Working with responses

Use `client.post(url, body, headers)` or `client.head(url)` with the same timeout, origin and byte limits as `client.request`. A transport failure returns false from `reply->hasResponse()` and all HTTP classification methods. Use `reply->hasStatus(http.notFound)` for a specific code, `reply->isRedirect()`, `reply->isClientError()` or `reply->isServerError()` for a category, and `reply.ok` for success.

Use `reply->jsonString("/items/0/name")` to extract a string by JSON Pointer. A missing field, non-string value, invalid payload, failed request or older provider returns null. The optional 0.1.0-rc.3 provider decodes the bounded UTF-8 body locally. This method never makes another request.
