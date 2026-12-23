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
| Names | Lowercase letters, digits, `.`, `_` and `-`, up to 8 segments. No leading dot, percent escape or link. |
| Types | css, js, mjs, svg, txt, webmanifest, woff, woff2, png, webp, jpg, jpeg, gif, avif, ico. Anything else is 404. |
| Size | Up to 16 MiB per file. |
| `?v=` | 10 or more leading characters of the file's SHA-256 give `public, max-age=31536000, immutable`. Otherwise `no-cache`. |
| Validation | `ETag` with `If-None-Match` answers 304. HEAD sends headers only. |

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

`http.respond(request, status, body, contentType, allow)` defaults to an empty body, `text/plain` and `GET, HEAD`. Use named arguments to skip defaults. Supported response types are `text/plain`, `text/html`, `application/json` and `application/xml`. Supply valid encoded data for that type. Escape untrusted values in HTML. Encoding a response as JSON or XML remains the application's responsibility.

The [status list](src/index.kscript) includes 200, 201, 202, 204, common client errors and 500 and 503. An empty error body uses the status line text. A 405 response includes the validated `allow` list. A HEAD response includes the GET byte length and omits the body. Use an empty body for 204. Existing callers of `http.send(status, html)` can use that HTML shortcut for GET pages. Switch to `respond` for HEAD or other methods.

The adapter sends 500 and 503 as fixed plain-text status messages and discards supplied bodies and cookies on these responses. The one exception is `expose: true` with a non-empty `application/json` body, for an outage you want the client to read. Never set it on a caught error. A handler can still supply a public 4xx response, such as a form with escaped validation messages. Keep stack traces, private paths, request headers and account details out of those messages.

## Headers, cookies and external redirects

These need a compiler with `hostPolicy` support. Defaults are unchanged.

```kscript fragment
http.respond(request, http.tooManyRequests, headers: {"Retry-After": "30"})
http.respond(request, http.ok, "ok", cookies: [{name: "theme", value: "dark", maxAge: 86400, sameSite: http.SameSite.Lax, httpOnly: false}])
```

| `headers:` name | Accepted value |
| --- | --- |
| `Content-Security-Policy` | `default-src 'none'` or a manifest `contentSecurityPolicy` entry |
| `Cache-Control` | `no-store` or a `cacheControl` entry |
| `Referrer-Policy` | `no-referrer` or a `referrerPolicy` entry |
| `Cross-Origin-Opener-Policy` | `same-origin` or an `openerPolicy` entry |
| `Permissions-Policy` | the default or a `permissionsPolicy` entry |
| `Retry-After`, `RateLimit-Limit`, `-Remaining`, `-Reset` | up to 9 digits |
| `RateLimit`, `RateLimit-Policy` | up to 256 printable characters |
| `WWW-Authenticate` | `Bearer realm="…"` or `Basic realm="…"`, on 401 only |

Any other name, a repeated name, a control or non-ASCII character or a longer value throws `HttpResponse`. A 500 or 503 keeps only `Retry-After` and `RateLimit*`.

`cookies:` takes up to 8 `http.Cookie` records. `Secure` and `Path=/` are fixed, `sameSite` defaults to `Strict` (or `Lax`), `httpOnly` defaults to `true` and `maxAge` is at most one year. `domain` must be a `cookieDomains` entry. Names starting `__Host-kscript` are reserved for `setCookie:`. A reply with any cookie needs `no-store` or a `private…` cache value.

`location:` also takes `https://` URLs whose origin is a `redirectOrigins` entry. The [manifest form](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#loosening-http-defaults) is in the security guide. Only the root application can declare it.

## Deploy behind a reverse proxy

* Keep the listener on loopback when the proxy runs on the same machine. To bind a particular IPv4 interface on a private network, replace `--port` or `--listen` with `--listen-public IPV4:PORT` and restrict ingress to the proxy. Wildcard, multicast and broadcast addresses are rejected. A listener grant provides no filesystem access.
* Terminate TLS and enforce authentication, size, rate and connection limits at the proxy. Buffer the request there. Forward HTTP/1.1 with a single Host header and a Content-Length for bodies. Disable upstream retries for non-idempotent operations. The handler cannot assume the client received its reply.
* The service uses one worker by default. Add `--workers 4` after `--serve` to share one listener across up to four workers. Valid counts are 1 to 32. Keep `--locked` last. A worker startup failure can reduce the pool size and is logged to stderr. Use a process supervisor to collect stderr and restart failed processes. A readiness probe can call `/health`. It checks the handler independently of filesystem access.
* With `--serve`, the host reuses the compiled program and listener across idle periods. Each accepted connection gets fresh locals, output and instruction limits. Each invocation runs the entry script from the beginning, so call `receive()` before any file, process or network effects. Multiple workers reject those effects before a connection is accepted. Budget for simultaneous requests accessing the same granted files. Per-request `echo` output is discarded. Runtime failures close only that socket and log the error code to stderr. Configuration and bind failures still stop startup.
* A five-second deadline starts on acceptance in service mode. The host checks network transfers, polls execution every 1,024 steps and checks between synchronous file operations. A blocking file operation or one expensive instruction can overrun the deadline. A stalled or disconnected client cannot renew the deadline with partial writes.
* Request headers are limited to 64 KiB, 100 fields and 8,192 characters per line. Bodies are limited to 512 KiB. A response including headers must fit in 1 MiB. Reject duplicate fields, transfer encodings, Expect, protocol upgrades, non-UTF-8 bodies and nonempty GET or HEAD bodies. A transport failure such as an incomplete or oversized header frame may close the connection without a response. The package does not support keep-alive, streaming, TLS or HTTP/2.

To upgrade to the 0.2 adapter, update the CLI and the reviewed package together, then regenerate the application's lock with `kscript lock web.kscript` and review the diff. A changed adapter cannot use the raw host calls. From the repository root, run `python3 -B tests/web.py /path/to/kscript` to exercise VM and standalone handlers on loopback.

## Reading a status

Use `request->header("Authorization")` to look up a field case-insensitively, and `request->isMethod(http.Method.POST)` for the verb. On a `http.StatusCode`, the methods `isInformational()`, `isSuccessful()`, `isRedirect()`, `isClientError()`, `isServerError()` and `isError()` classify a received code. These cover all five status classes. The [response writer](src/index.kscript) accepts only the codes it has a reason phrase for. The [constants](src/status.kscript) also include inbound category boundaries. Only an application entry may call this host adapter. Imported libraries can read its constants and types without acquiring host grants.

## Browser responses

All responses disable MIME sniffing, referrer disclosure, camera, microphone and geolocation access. They set same-origin resource and opener policies. The default framing policy is `DENY`. HTML pages disable scripts, forbid changes to the base URL and allow forms to submit only to the same origin. On trusted component pages, `http.respond(request, http.ok, page, "text/html", components: true)` also permits same-origin frames and sets `X-Frame-Options` to `SAMEORIGIN`.

A redirect status (302, 303, 307 or 308) requires `location:`, and any other status refuses it. Without a declared [redirect origin](#headers-cookies-and-external-redirects) the adapter accepts only a path on this origin, such as `/books/7?tab=a`, with at most 2,048 characters of unreserved, reserved or valid `%XX` text. It refuses `//host`, an empty or dot segment, a scheme, a backslash, spaces and control characters. Prefer `ctx->redirect(name, …)` from [kscript/routes](../kscript-routes/README.md#redirect-to-a-named-route), which builds the path from a route name.

This HTTP listener sends no Strict-Transport-Security header. Configure HSTS at the public HTTPS endpoint when appropriate.

For browser authentication, pass the session helper's entire cookie value as `setCookie:`. The adapter accepts only the host-only `__Host-kscript` cookie, with a lowercase 64-character hexadecimal ID, path `/`, a lifetime of 1 to 2,592,000 seconds, `Secure`, `HttpOnly` and `SameSite=Lax` or `Strict`. With `"http": {"sessionSameSite": ["Strict"]}` in the root manifest, the adapter sends `Strict` for this cookie and for `__Host-oidc-session`. Deletion requires an empty ID and zero lifetime. `setCookie:` accepts no extra attributes. Use `cookies:` for other cookies. Serve the public endpoint over HTTPS.
