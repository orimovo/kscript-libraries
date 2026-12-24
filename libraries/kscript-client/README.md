# Bounded HTTP client

`kscript/client` sends UTF-8 requests through the optional `kscript-services` provider. The project declares the adapter, the HTTP types and the library that can invoke the adapter. For sibling package directories, add these entries to the application's `dependencies`.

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

`client.get(url, timeout: 3.5s, maxBytes: 524288)` uses the same defaults. A [Response](src/types.kscript) has `ok` for 2xx, a nullable `http.StatusCode`, a UTF-8 body and ordered values for each header name. Use `reply->header("Content-Type")` for the first value or iterate `reply.headers` for all pairs. A completed non-2xx response retains the status, headers and body with code `http`. A failed transfer has null status and no partial data.

| Code | Meaning |
| --- | --- |
| `denied` | Origin outside the grant or service disabled |
| `input`, `limit` | Invalid arguments or exceeded size limit |
| `timeout`, `network` | Deadline, DNS, TLS or connection failure |
| `encoding`, `protocol`, `unavailable` | Unsupported content encoding, invalid UTF-8, malformed reply or local client unavailable |

A `parallel` entry may call `get` and `head`, but not `request` (also with `GET`) or `post`. `GET` is a read by convention only: a server that changes state on `GET` still does. `head` refuses method override headers with `read_only`. This needs KScript 0.12.0 or later and `kscript-services` 0.1.0-rc.15 or later.

An origin grants the whole host, scheme and port. Configure trusted HTTPS origins without paths, queries, wildcards, credentials or fragments. Plain HTTP requires an explicitly listed numeric loopback origin. The provider checks TLS certificates and hostnames, ignores proxies and returns redirects to the caller. It does not retry requests. A failed write may already have taken effect.

One 1–4,000 ms deadline covers DNS through the last body chunk. The enclosing KScript request can expire earlier. Request and response bodies each have a 512 KiB ceiling. The response limit can be lowered with `maxBytes`. URLs use ASCII and at most 8,192 bytes. Both directions allow 64 headers, 8 KiB per name/value pair and 32 KiB total. From `kscript-services` 0.1.0-rc.19 a request without a `User-Agent` header is sent with `User-Agent: KScript`. The client rejects duplicate request headers and reserves framing, connection, encoding negotiation, host and proxy headers. GET and HEAD must have empty request bodies.

The [loopback tests](../../tests/webstack.py) cover both KScript backends, origin checks, grants, chunked bodies, timeouts and TLS refusal.

## Working with responses

Use `client.post(url, body, headers)` or `client.head(url)` with the same timeout, origin and byte limits as `client.request`. A transport failure returns false from `reply->hasResponse()` and all HTTP classification methods. Use `reply->hasStatus(http.notFound)` for a specific code, `reply->isRedirect()`, `reply->isClientError()` or `reply->isServerError()` for a category, and `reply.ok` for success.

Use `reply->jsonString("/items/0/name")` to extract a string by JSON Pointer. A missing field, non-string value, invalid payload, failed request or older provider returns null. The optional 0.1.0-rc.3 provider decodes the bounded UTF-8 body locally. This method never makes another request.
