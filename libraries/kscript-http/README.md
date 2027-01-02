# Run an HTTP application

For one plain-text route, add `kscript/http@rc` from the matching preview catalogue and save the following as `main.kscript`.

```kscript
import "kscript/http" as http
http.serveText("/status", "ready")
```

Run `kscript lock main.kscript` and then `kscript serve --locked`. Visit [the local endpoint](http://127.0.0.1:8000/status). GET returns the text, HEAD returns its headers, unknown paths return 404 and rejected methods return 405. The default listener uses plain HTTP on loopback without a certificate or file grant. Use a trusted TLS proxy to protect public traffic.

## Serve an application

The [starter](../web.kscript) serves a rendered page at `/`, an `ok` response at `/health` and a plain-text POST endpoint at `/echo`. Only the page handler reads `name.txt`. The [home component](../_components/home.kscript) and [hello card](../_components/hello-card.kscript) render its contents as [escaped text](../kscript-html/README.md).

Responses include `Cache-Control: no-store` to keep sensitive bodies out of HTTP caches unless the application [declares another value](#headers-cookies-and-external-redirects). The public [method enum, status code and request interface](src/types.kscript) ship with the adapter.

Use a host with matching adapter digests and support for `oneOf` refinements. Use the [typed status constants](src/status.kscript) for response codes, such as `http.ok` and `http.forbidden`. From the repository root, run these commands in a POSIX shell.

```sh
cd libraries
data=$(mktemp -d)
printf '%s' 'Jo & <friends>' > "$data/name.txt"
kscript check web.kscript --locked
kscript serve web.kscript --port 8080 --read "$data" --locked
```

From another terminal, check all three routes.

```sh
curl -i http://127.0.0.1:8080/
curl -I http://127.0.0.1:8080/health
curl -i -H 'Content-Type: text/plain' --data-binary 'Joë' http://127.0.0.1:8080/echo
```

Look for `<h1>Hello, Jo &amp; &lt;friends&gt;!</h1>` in the page source. Use Ctrl+C to stop the service. To let the OS choose a port, pass `--port 0` and read the address printed to stderr.

To build a standalone executable, use the Rust compiler and native linker on the build machine. The executable takes the same runtime grants.

```sh
kscript build web.kscript --out ./web --locked
./web --serve --listen 127.0.0.1:8080 --read "$data"
```

Use `web.exe` as the Windows output name. Running the starter without `--serve` handles one request and exits. In that mode, the client must connect and finish sending its headers within five seconds.

## Serve static files

Call `http.serveFile` before routing, and start the server with `--public DIR`.

```kscript
import "kscript/http" as http

let request = http.receive()
if not http.serveFile(request) {
    if not http.respond(request, http.notFound) => throw HttpWrite "Could not send response"
}
```

```sh
kscript serve main.kscript --public public --locked
```

`/static/brand/logo.png` reads `public/brand/logo.png`. Pass `prefix:` to use another path.

| Rule | Behaviour |
| --- | --- |
| Names | As on the disk, such as `Logo@2x.png` or `Über uns.pdf` (`/%C3%9Cber%20uns.pdf`), up to 200 bytes in 8 parts. No part starts with a dot. No links. `kscript.json`, `kscript-services.json` and the like are never served. |
| Types | css, js, mjs, map, json, xml, webmanifest, html, txt, pdf, svg, png, webp, jpg, jpeg, gif, avif, ico, woff2, woff, ttf, otf, mp4, webm, mp3. The browser saves md, csv and zip. Anything else is 404, and your terminal says so while you develop. |
| Size | Any. Above 16 MiB the `ETag` comes from the size and time of the file, and `?v=` does nothing. |
| Parts | `Range` and `If-Range` work, so a player can jump. |
| `?v=` | 10 or more leading characters of the file's SHA-256 give `public, max-age=31536000, immutable`. Otherwise `no-cache`. An answer that sets a cookie is `no-store`. |
| Validation | `ETag` with `If-None-Match` answers 304. HEAD sends headers only. |

With [kscript/routes](../kscript-routes/README.md#serve-static-files) you need no call: `public/robots.txt` is `/robots.txt`. A program that calls `serveFile` or has a files route gets no such address: its files are only where it sends them.

Everything under the folder is public, and `--public` may not overlap `--write`. Replace files by renaming a new one into place.

⚠️ A transfer holds its worker for up to 30 s with a slow client. Use `--workers` and a buffering proxy.

## Write a handler

Call `http.receive()` at the start of the entry script. Give data to other modules as arguments and send one reply from the entry. The following example needs only the listener grant.

```kscript
import "kscript/http" as http

let req: http.Request = http.receive()
if req.status != http.ok {
    if not http.respond(req, req.status) => throw HttpWrite "Could not send response"
} else if req.path != "/message" {
    if not http.respond(req, http.notFound) => throw HttpWrite "Could not send response"
} else if not req->isMethod(http.Method.POST) {
    if not http.respond(req, http.methodNotAllowed, allow: http.Method.POST) => throw HttpWrite "Could not send response"
} else if req.body == "" {
    if not http.respond(req, http.unprocessableContent, "A message is required") => throw HttpWrite "Could not send response"
} else {
    if not http.respond(req, http.created, req.body) => throw HttpWrite "Could not send response"
}
```

Save this handler as `main.kscript`, refresh the lock and run `kscript serve --locked`. A POST to `/message` with body `tea` returns 201 and `tea`. An empty POST returns 422.

`receive()` returns an `http.Request` with these fields.

| Field | Meaning |
| --- | --- |
| `status` | 200 when the request parsed successfully. Return an error status directly before doing application work. |
| `method` | GET, HEAD, POST, PUT, PATCH, DELETE or OPTIONS. The handler decides which methods each route accepts. |
| `path` | Origin-form path starting with `/`. Percent escapes remain encoded. |
| `query` | Raw text after the first question mark, or an empty string. |
| `headers` | Lowercase names and trimmed string values. Read a header with `req->header("Content-Type") ?? ""`. |
| `body` | UTF-8 text of the declared byte length. An absent Content-Length means an empty body. |
| `bytes` | The body when it is not text, such as a picture sent on its own. `body` is then empty, and otherwise this is null. A type that says text, such as JSON or a plain form, must be UTF-8 or answers 400. |
| `parts` | The fields of a [form with files](#take-a-form-with-files). `body` is then empty. |
| `site` | The `http.origin` of `kscript.json` when the request came to it, and an empty text when it came to another host. Null without that key. See [the address of the site](#the-address-of-the-site). |
| `ip`, `scheme`, `visitor` | Who asks. See [Behind a reverse proxy](#deploy-behind-a-reverse-proxy). |
| `crossSite` | A page of another site made the browser send this change. `kscript/routes` and `kscript/web` answer it with 403 for you. |

`request->origin()` is the origin of this site, such as `https://shop.example`. `request->isPreflight()` is true for the question of a browser before a request of another site. `respond` answers it from `corsOrigins`.

`http.respond(request, status, body, contentType, allow)` defaults to an empty body, `text/plain` and `GET, HEAD`. Use named arguments to skip defaults. `contentType` is any type, such as `text/calendar; charset=utf-8`. Supply valid encoded data for that type. Escape untrusted values in HTML. Encoding a response as JSON or XML remains the application's responsibility.

The [status list](src/status.kscript) names 200, 201, 202, 204, the common client errors, 500 and 503. Any other status from 200 to 599 works as a number, such as `410` or `226`. An empty error body uses the status line text. 204 and 304 have no body. A 405 response includes the validated `allow` list. A HEAD response includes the GET byte length and omits the body. Use an empty body for 204. Existing callers of `http.send(status, html)` can use that HTML shortcut for GET pages. Switch to `respond` for HEAD or other methods.

The adapter sends a server error, 500 to 599, as its status line and discards the body and cookies you give it. The one exception is `expose: true` with JSON or plain text that is not empty, for an outage you want the client to read. Never set it for an error that you caught, because its message can hold anything. To let a visitor read an error, [declare it](../kscript-routes/README.md#errors) with `exposed`. A handler can still supply a public 4xx response, such as a form with escaped validation messages. Keep stack traces, private paths, request headers and account details out of those messages.

## Answer with bytes or a file

```kscript
import "kscript/http" as http

let request = http.receive()
let sent = request.path == "/film"
    ? http.respondFile(request, http.file("film.mp4"), show: true)
    : http.respondBytes(request, "date,sum\n2026-12-24,12\n"->toBytes(), "sums.csv")
if not sent => throw HttpWrite "Could not send response"
```

```sh
kscript serve main.kscript --read files --locked
```

| Call | Sends |
| --- | --- |
| `respondBytes(request, data, name, show, status, headers, cookies, setCookie)` | Bytes the program made, up to 1 MiB. ⚠️ A name that ends in `.js` or `.mjs` is sent as `application/octet-stream`, so no page can run it. Scripts of your site belong in `--public` |
| `respondFile(request, file(name), name, show, headers, cookies, setCookie)` | A file of any size below `--read`, and 404 for null. With `Range`, `ETag` and 304, so a film can jump ahead |

| Rule | Behaviour |
| --- | --- |
| Type | From the end of the name, by a closed list: pictures, PDF, sound, video, text, office files, zip and more. Anything else is `application/octet-stream`. See `mediaType` in the [source](src/index.kscript) |
| Name | The browser saves the file under `cleanName(name)`: ASCII letters, digits, `.`, `_` and `-`, at most 64 characters. `Résumé final.PDF` becomes `R-sum-final.pdf` |
| `show` | Opens a png, jpg, gif, webp, avif, pdf, mp3, wav, ogg, m4a, mp4, webm or txt in the browser. Any other type throws, because it could hold a script |
| Which file | Only the application can call `file(name)`. A package gets the `File` it is given and cannot make one |
| A file that changes | 503 when it is no longer what `file(name)` saw |

The server sends the file itself, so a slow client does not hold a worker. The [host rules](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md) for links and names of `--read` hold here too. Check: `python3 -B tests/file_answers.py /path/to/kscript`.

## Take a form with files

[kscript/routes](../kscript-routes/README.md#files-in-a-form) gives a typed handler the files of a `multipart/form-data` form. Use this package alone for a listener without routes. `request.parts` holds a `Part` per field: its `name`, and a `text` or a `file`.

| `Upload` | Gives |
| --- | --- |
| `name` | A clean name with the ending that goes with the contents. The visitor chose it, so two files can share one |
| `type` | What the contents are by their first bytes, such as `image/png`. What the browser said is ignored. HTML and SVG are `text/plain` |
| `size` | In bytes |
| `->bytes()` | All of it, up to 1 MiB |
| `->save(name)` | Keeps it as a new file below `--write`. False when the name is taken |

| Form | Read by |
| --- | --- |
| Up to 1 MiB | `receive()` |
| Larger, up to 1 GiB | `receive(largest)` with room for it, or `accept(request)` once you know who asks. Needs `--write DIR`, where the form waits without a name until its request ends. `request.waiting` is its size until then |

- Under `--serve` the program begins again once a large form is there. What runs before `accept` runs twice, so only look things up there.
- A form that is not well made answers 400: another boundary, a missing end, a part without a name, a name in `filename*` only, base64 contents, more than 256 parts, or part heads of more than 64 KiB together.
- A `text` over 32,768 bytes is null.

⚠️ The type says how a file begins, not that it is harmless. A picture can also be a zip, and an office file can hold macros. To scan files, save them under a folder nobody can fetch from, let a [job](../kscript-job/README.md) run the scanner, and move what is clean with `--edit`.

Check: `python3 -B tests/file_uploads.py /path/to/kscript`.

## Headers, cookies and external redirects

```kscript fragment
http.respond(request, http.tooManyRequests, headers: {"Retry-After": "30", "X-Trace": "a1"})
http.respond(request, http.ok, "ok", cookies: [{name: "theme", value: "dark", maxAge: 86400, sameSite: http.SameSite.Lax, httpOnly: false}])
```

| `headers:` name | Accepted value |
| --- | --- |
| `Content-Security-Policy` | `default-src 'none'` or a manifest `contentSecurityPolicy` entry. `kscript/routes` sends a page with a [live component](../kscript-component/README.md) under `livePolicy`, which needs no entry. A handler that names `livePolicy` for another page needs an entry. A [line for every answer](#for-every-answer) replaces it |
| `Cache-Control` | `no-store` or a `cacheControl` entry |
| `Referrer-Policy` | `same-origin`, `no-referrer` or a `referrerPolicy` entry. ⚠️ With `no-referrer` the forms of the page answer 403 |
| `Cross-Origin-Opener-Policy` | `same-origin` or an `openerPolicy` entry |
| `Permissions-Policy` | the default or a `permissionsPolicy` entry |
| `Retry-After`, `RateLimit-Limit`, `-Remaining`, `-Reset` | A whole number up to 9 digits |
| `WWW-Authenticate` | `Bearer realm="…"` or `Basic realm="…"`, on 401 only |
| Written by the server: `Content-Length`, `Date`, `Connection` and the like | Refused |
| `Content-Type`, `Set-Cookie`, `Location` | Refused. Use `contentType:`, `cookies:` and `location:` |
| `Access-Control-*`, `Cross-Origin-Resource-Policy` | Refused. Use `corsOrigins` below |
| Any other name | Up to 4,096 printable ASCII characters |

A repeated name, a control or non-ASCII character or a longer value throws `HttpResponse`, and the message says what to use instead. A server error keeps the strict policies.

### For every answer

The `http` object in the `kscript.json` of the application holds for every answer, also for files and errors.

```json
{
  "http": {
    "headers": {"Content-Security-Policy": "default-src 'self'", "X-Served-By": "books"},
    "corsOrigins": ["https://app.example.com"],
    "corsPaths": ["/api"],
    "bodyLimit": "64KB",
    "formLimit": "32KB",
    "uploadLimit": "20MB"
  }
}
```

The [HTTP guide](https://github.com/orimovo/kscript-lang/blob/main/docs/http.md#the-same-headers-on-every-answer) explains each key. They need a compiler after 0.16.0.

⚠️ A `Content-Security-Policy` here replaces both built-in policies: the strict one of a page and `livePolicy` of a page with a [live component](../kscript-component/README.md). Without `script-src 'self'` and `connect-src 'self'` the browser client of live components does not run, and their buttons load the page again. A policy that an answer names itself comes first, and a server error keeps the strict one.

Check: `python3 -B tests/http_answers.py /path/to/kscript`.

### Cookies and redirects

`cookies:` takes up to 8 `http.Cookie` records. `Secure` is fixed, `path` defaults to `/`, `sameSite` defaults to `Strict` (or `Lax`, or `None` for a cookie that other sites send, which is never a sign-in cookie), `httpOnly` defaults to `true` and `maxAge` is at most one year. Without `maxAge` the browser forgets the cookie when it closes, and 0 deletes it. A value may hold any text without control characters such as a line break: what a cookie cannot hold is sent as `%XX`, and `http.cookie` gives the text back. `domain` must be a `cookieDomains` entry. Names starting `__Host-kscript` are reserved for `setCookie:`. A reply with any cookie needs `no-store` or a `private…` cache value.

A function that does not write the answer adds a cookie too:

```kscript fragment
http.addCookie({name: "theme", value: "dark", maxAge: 86400})
let theme = http.cookie(request, "theme") ?? "light"
```

| Rule | |
| --- | --- |
| Goes with | The next answer that is sent. A 500 has none |
| The same name again | The last one wins |
| At most | 8 with those of `cookies:` |

`location:` also takes `https://` URLs whose origin is a `redirectOrigins` entry. The [manifest form](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#loosening-http-defaults) is in the security guide. Only the root application can declare it.

## The address of the site

`"http": {"origin": "https://shop.example"}` in the root `kscript.json` names the public address. An environment can have its own. `request.site` then says whether a request came to it.

| Request | `request.site` |
| --- | --- |
| `Host: shop.example` | `https://shop.example` |
| Another name, another port or another spelling | An empty text |
| Without `origin` in `kscript.json` | Null |
| `http://localhost`, `127.0.0.1` or `[::1]`, from this computer, for a program that runs from source with `--env local` or `--env dev` | `http://localhost:8000` |

- The `Host` header is only compared. `X-Forwarded-Host` is never read.
- A request with `Forwarded`, `Via`, `X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto` or `X-Real-IP` is not from this computer.
- Only on such a localhost address, cookies lose `Secure`, and `__Host-NAME` is `local-8000-NAME` in the browser. Your code reads and writes `__Host-NAME`. A built program never does this.

## Deploy behind a reverse proxy

* Keep the listener on loopback when the proxy runs on the same machine. To bind a particular IPv4 interface on a private network, replace `--port` or `--listen` with `--listen-public IPV4:PORT` and restrict ingress to the proxy. Wildcard, multicast and broadcast addresses are rejected. A listener grant provides no filesystem access.
* Name the proxy with `--trust-proxy 127.0.0.1`, or its network, or `env:NAME` for a secret that it sends as `X-Proxy-Secret`. Then `request.ip` is the address of the visitor and `request.scheme` is `https`. Without the flag `X-Forwarded-For` counts for nothing, because anybody can write it. Count visitors by `request.visitor`, which is the /64 network for IPv6.
* Terminate TLS and enforce authentication, size, rate and connection limits at the proxy. Buffer the request there. Forward HTTP/1.1 with the Host header of the visitor and a Content-Length for bodies. Disable upstream retries for non-idempotent operations. The handler cannot assume the client received its reply.
* The service uses one worker by default. Add `--workers 4` after `--serve` to share one listener across up to four workers. Valid counts are 1 to 32. Keep `--locked` last. A worker startup failure can reduce the pool size and is logged to stderr. Use a process supervisor to collect stderr and restart failed processes. A readiness probe can call `/health`. It checks the handler independently of filesystem access.
* With `--serve`, the host reuses the compiled program and listener across idle periods. Each accepted connection gets fresh locals, output and instruction limits. Each invocation runs the entry script from the beginning, so call `receive()` before any file, process or network effects. Multiple workers reject those effects before a connection is accepted. Budget for simultaneous requests accessing the same granted files. Per-request `echo` output is discarded. Runtime failures close only that socket and log the error code to stderr. Configuration and bind failures still stop startup.
* A five-second deadline starts on acceptance in service mode. The host checks network transfers, polls execution every 1,024 steps and checks between synchronous file operations. A blocking file operation or one expensive instruction can overrun the deadline. A stalled or disconnected client cannot renew the deadline with partial writes.
* Request headers are limited to 64 KiB, 100 fields and 8,192 characters per line. Bodies are limited to 917,504 bytes or `bodyLimit`, and [forms with files](#take-a-form-with-files) have their own limit. A text response including headers must fit in 1 MiB. Reject duplicate fields, every transfer encoding but a plain `chunked` (which the server takes apart), any `Expect` but `100-continue` (which the server answers), protocol upgrades and nonempty GET or HEAD bodies. A transport failure such as an incomplete or oversized header frame may close the connection without a response. The package does not support keep-alive, streaming, TLS or HTTP/2.

To upgrade to the 0.2 adapter, update the CLI and the reviewed package together, then regenerate the application's lock with `kscript lock web.kscript` and review the diff. A changed adapter cannot use the raw host calls. From the repository root, run `python3 -B tests/web.py /path/to/kscript` to exercise VM and standalone handlers on loopback.

## The address of a request

| Write | For `GET /books?page=2` |
| --- | --- |
| `request->target()` | `/books?page=2` |
| `request->url()` | `https://shop.example/books?page=2`, with the host that the client wrote |
| `request.route` | The pattern that `routes` chose, such as `/books` |

## Tags of answers that a browser keeps

A `GET` or `HEAD` that answers 200 with a `Cache-Control` other than `no-store` has an `ETag`. A browser that sends it back in `If-None-Match` gets `304` without the body. Allow the value in `cacheControl` of `kscript.json`, such as `private, no-cache`.

## Reading a status

Use `request->header("Authorization")` to look up a field case-insensitively, and `request->isMethod(http.Method.POST)` for the verb. On a `http.StatusCode`, the methods `isInformational()`, `isSuccessful()`, `isRedirect()`, `isClientError()`, `isServerError()` and `isError()` classify a received code. These cover all five status classes. The [constants](src/status.kscript) also include inbound category boundaries. Only an application entry may call this host adapter. Imported libraries can read its constants and types without acquiring host grants.

## Browser responses

All responses disable MIME sniffing, referrer disclosure, camera, microphone and geolocation access. They set same-origin resource and opener policies. The default framing policy is `DENY`. HTML pages disable scripts, forbid changes to the base URL and allow forms to submit only to the same origin. On trusted component pages, `http.respond(request, http.ok, page, "text/html", components: true)` also permits same-origin frames and sets `X-Frame-Options` to `SAMEORIGIN`.

A redirect status (301, 302, 303, 307 or 308) requires `location:`. A 201 may have one, to say where the new thing is, such as `routes.json(person, 201, location: "/people/7")`. Any other status refuses it. A `Location` is checked the same way on both. Without a declared [redirect origin](#headers-cookies-and-external-redirects) the adapter accepts only a path on this origin, such as `/books/7?tab=a`, with at most 2,048 characters of unreserved, reserved or valid `%XX` text. It refuses `//host`, an empty or dot segment, a scheme, a backslash, spaces and control characters. Prefer `ctx->redirect(name, …)` from [kscript/routes](../kscript-routes/README.md#redirect-to-a-named-route), which builds the path from a route name.

This HTTP listener sends no Strict-Transport-Security header by itself. Add it to [`headers`](#for-every-answer) once your whole site uses HTTPS.

For browser authentication, pass the session helper's entire cookie value as `setCookie:`. The adapter accepts only the host-only `__Host-kscript` cookie, with a lowercase 64-character hexadecimal ID, path `/`, a lifetime of 1 to 2,592,000 seconds, `Secure`, `HttpOnly` and `SameSite=Lax` or `Strict`. With `"http": {"sessionSameSite": ["Strict"]}` in the root manifest, the adapter sends `Strict` for this cookie and for `__Host-oidc-session`. Deletion requires an empty ID and zero lifetime. `setCookie:` accepts no extra attributes. Use `cookies:` for other cookies. Serve the public endpoint over HTTPS.

`"http": {"sessionCookie": ["shop"]}` in the root manifest has the browser hold the sign-in cookie as `__Host-shop`. The adapter renames it as it arrives and leaves, so a program and `kscript/auth` still see `__Host-kscript`, and a cookie that a browser sends under that name counts for nothing. `cookies:` cannot set either name. ⚠️ A new name signs every browser out, but the sessions stay valid at the provider until they end. ⚠️ [kscript/socket](../kscript-socket/README.md) reads its headers itself and renames nothing: there the cookie keeps the name the browser has, so `kscript/auth` finds nobody signed in. It needs a compiler that [takes the key](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#serving-http).

## Your own 500 page, and file versions

| Do | How |
| --- | --- |
| Show your page when something fails | `"http": {"errorPage": "errors/500.html"}` in kscript.json. It is read when the program is compiled, up to 64KB. It may load styles and pictures of the site, and runs no script |
| Let browsers keep a public file for a year | `http.assetUrl("site.css")` gives `/static/site.css?v=…` |
| Cache an answer for one person | `->withHeader("Cache-Control", "private, max-age=60")` needs no declaring |

`http.servePage(request, "site/")` serves a folder of pages below `--public`: `/about` is `site/about.html` and `/people/7` is `site/people/[id].html`. In routes, return `routes.pages(request, "site/")` from a `get("/:path*", …)`.

