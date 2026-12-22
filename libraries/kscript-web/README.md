# Typed request handling

Declare `kscript/web`, `kscript/http`, `kscript/router` and `kscript/query` as application dependencies. Each can point at its local package directory, for example `"kscript/web": {"path": "kscript-web"}`. The entry point owns the listener. The web library only processes values.

```kscript
import "kscript/http" as http
import "kscript/router" as router
import "kscript/web" as web

fn handle(ctx: web.Context): web.Response {
    if not ctx->isReady() { return ctx->error(ctx.status) }
    let id = ctx->id()
    if id == null { return ctx->notFound() }
    let data = ctx->validate([web.rule("page", web.Kind.positive, required: false)])
    if not data.ok { return ctx->error(data.status) }
    let page: int = data.values->get("page", 1)
    return ctx->text("Note {id}, page {page}")
}

fn main() {
    let request = http.receive()
    let routes = router.table([router.get("/notes/:id", "note")])
    let ctx: web.Context = web.dispatch(routes, request)
    let reply = handle(ctx)
    if not http.respond(request, reply.status, reply.body, reply.contentType, reply.allow) => throw HttpWrite "Could not send response"
}
```

Save as `main.kscript`, run `kscript lock main.kscript` and start with `kscript serve --locked`. Visit [the second page](http://127.0.0.1:8000/notes/7?page=2) to see `Note 7, page 2`. Omitting `page` selects page 1. Passing `page=0` returns 422 before the handler reads any values.

* `web.dispatch` selects the most specific path, uses an explicit HEAD or falls back to GET, and preserves malformed request errors, 404 and 405 with Allow. Route names and captured parameters are available in `ctx.name` and `ctx.params`. `ctx->id("id")` accepts canonical positive signed 64-bit integers and returns null on bad input.
* `ctx->authorize(permitted: permitted)` returns a new context with a 403 on denial. Check the returned status before accessing data or performing a write. A failed context suppresses successful response bodies.
* Use `ctx->text` for plain data, `ctx->html` for trusted markup from the [HTML renderer](../kscript-html/README.md), `ctx->json` for already encoded JSON, or `ctx->error`. Use the [HTTP adapter's supported status codes](../kscript-http/src/index.kscript). A 5xx response discards the supplied body before it reaches middleware. The adapter supplies a fixed plain-text message. For a 4xx form response, show public validation messages and escape any displayed values.
* `ctx->validate(rules)` reads GET and HEAD query fields or a form body with media type `application/x-www-form-urlencoded` and optional UTF-8 charset. Each source is separate. The [query decoder](../kscript-query/README.md) caps input at 128 pairs and 8,192 encoded characters. Malformed encoding, NULs and duplicate names fail with 400, excessive input with 413 and unsupported media with 415.
* ⚠️ Deprecated: `web.rule`, `web.check` and `ctx->validate` stay for one prerelease. Prefer [typed input](#typed-input). `web.rule` takes a name, kind, `required`, `minLength` and `maxLength`. Names begin with an ASCII letter and contain up to 64 letters, digits or underscores. Length counts Unicode scalars. Optional blank values are omitted. `web.Kind` supports text, integer, positive, email, slug and boolean. Booleans accept `true`, `false`, `1` and `0`. Email and slug values retain their native types. Unknown fields and invalid values produce 422 with an empty values map and errors by field or `_request`.

See [the sample handler](../../tests/webstack-site.test.kscript) for typed fields, server-rendered [component forms](../kscript-component/README.md) and error responses.

## Typed input

Declare the fields as an interface and bind the decoded values with a typed `let`. A `catch Type` on the binding turns a missing field, wrong type or refinement breach into a 422 through `ctx->unprocessable(err)`. This needs a compiler with the [catchable typed boundary](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#catchable-typed-boundary).

```kscript
import "kscript/http" as http
import "kscript/web" as web

type Title with [string] { min: 1, max: 40 }
interface NewNote { title: Title, tag: slug }

fn create(ctx: web.Context): web.Response {
    let data = ctx->input()
    if not data.ok => return ctx->error(data.status)
    let note: NewNote = data.values catch Type => return ctx->unprocessable(err)
    return ctx->text("{note.title} #{note.tag}", http.created)
}
```

The JSON body is `{"error":"invalid","path":"title","expected":"Title"}`. It names only the declared field and type, never submitted text. A failed dispatch keeps its own status. Form values are text, so an `int` field fails until text parsing for typed parameters lands. Keep `web.Kind.integer` or `positive` for those fields for now. Run `python3 -B tests/typed_input.py /path/to/kscript` for the VM and standalone checks.

## Request and response helpers

Use `ctx->isReady()` before handling a route and `ctx->isMethod(http.Method.POST)` to check the method. Return `ctx->accepted()`, `ctx->noContent()`, `ctx->badRequest()`, `ctx->forbidden()`, `ctx->notFound()`, `ctx->conflict()` or `ctx->serviceUnavailable()` for common empty responses. A rejected context preserves its original status and Allow header. `web.Response` has an optional `location` field. Omit it, except in a redirect, the only status that sends it. `web.invalidInput(err)` is the 422 body that `ctx->unprocessable(err)` sends. See the [account guard example](../../examples/notebook/main.kscript).
