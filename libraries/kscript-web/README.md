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

See [the sample handler](../../tests/webstack-site.test.kscript) for typed fields, a hand-written form and error responses. A [component](../kscript-component/README.md) needs none of that.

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

The reply lists every problem, up to 64, and opens with the first one. It names declared fields and types, never submitted text.

```json
{
  "error": "invalid", "path": "tag", "expected": "slug", "message": "Use small letters, digits and single hyphens.",
  "problems": [
    {"path": "tag", "expected": "slug", "message": "Use small letters, digits and single hyphens."},
    {"path": "title", "expected": "Title", "message": "This value is too short, too long, out of range or not in the right form."}
  ]
}
```

| Part | Meaning |
| --- | --- |
| `path` | The field, such as `lines[2].sku`. Empty for the data as a whole |
| `expected` | The declared type. Empty for an unknown key, which a private field is answered as, and for a query value |
| `message` | For a person. The words may change between versions, so test `path` and `expected` |
| `fields` | Only for a rule that compares fields, such as `["from", "to"]` |

The [questions of a form](../kscript-routes/README.md#ask-the-database) are problems too: the code is `free`, `exists` or `limit`. Only a typed handler asks them. `Signup.fromForm(form.values)` checks the rules of the type alone.

`web.problems(err)` gives the same list to your code. A private field reads as an unknown key there too: only the caught error, `err.errors`, keeps the true code. A failed dispatch keeps its own status. Run `python3 -B tests/typed_input.py /path/to/kscript` for the VM and standalone checks.

## Show a form again

A route that takes the type as a parameter needs only [`->refused(page)`](../kscript-routes/README.md#show-a-refused-form-again). `web.form` is for a handler that reads the form itself, and `again` answers one that was refused. A browser that posted the form gets the page, with what was typed and a message beside each field. A form sent by anything else gets the JSON above. JSON is refused with 415, because it has its own types: read it with a typed parameter or `web.body`.

````kscript
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/view" as view
import "kscript/web" as web

type Title with [string] { min: 1, max: 40 }
struct NewBook { title: Title, pages: int, tags: list<string>, lent: bool }

view BookPage(form: web.Form) {
    ```html
    <form method="post" action="/books">
      <p>{form->message()}</p>
      <label>Title <input name="title" value="{form->old("title")}"></label> <p>{form->message("title")}</p>
      <label>Pages <input name="pages" value="{form->old("pages")}"></label> <p>{form->message("pages")}</p>
      <label><input type="checkbox" name="tags" value="old" checked={form->chosen("tags", "old")}> Old</label>
      <label><input type="checkbox" name="tags" value="rare" checked={form->chosen("tags", "rare")}> Rare</label>
      <label><input type="checkbox" name="lent" checked={form->chosen("lent", "true")}> Lent out</label>
      <button>Save</button>
    </form>
    ```
}

fn create(): view.Html => BookPage(web.fill({pages: 100}))
fn page(form: web.Form): web.Response => form->again(BookPage(form))

fn store(request: http.Request): web.Response {
    let form = web.form(request, keep: ["title", "pages", "tags", "lent"])
    let book: NewBook = NewBook.fromForm(form.values) catch Type => return page(form->refused(err))
    if book.title == "Dune" => return page(form->problem("title", "That title is taken", book))
    return routes.text("Saved {book.title} with {book.tags.length} tags", http.created)
}

routes {
    get("/books/new", create)
    post("/books", store)
}
````

A form sends only text. `NewBook.fromForm(form.values)` reads each field as its declared type, by [these rules](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#read-a-form): one value or none is a list where a list is declared, `pages` is a number, `lent` a tick box. `web.body(request)` decodes a form or JSON and reads neither.

| Call | Gives |
| --- | --- |
| `web.form(request, keep: ["title"])` | The form. `keep` names the fields the page may show again |
| `form->refused(err)` | The form with every problem of a caught `fromForm` |
| `form->problem("title", "That title is taken", book)` | The form with a problem your code found. `book` is the checked value. Without it nothing that was typed is shown |
| `web.refuse("title", "That title is taken")` | The same from inside a [typed handler](../kscript-routes/README.md#show-a-refused-form-again) |
| `form->old("title")` | The text to put back in the field, as it was typed |
| `form->chosen("tags", "old")` | Whether a box or option was chosen. A box without a value is `"true"` |
| `form->message("title", "Give it a title")` | The message beside a field, in your own words if you pass them. Without a name, the message for the whole form |

| Never shown again | Why |
| --- | --- |
| A field declared `hidden` or `private`, or a list of a hidden type, also when `keep` lists it | The failure and the checked value say which these are |
| A field that `keep` does not list | It may be one the page does not hold |
| A name that starts with `_`, is `pass`, `pin` or `otp`, or contains `password`, `passwd`, `pwd`, `passphrase`, `passcode`, `secret`, `token`, `csrf`, `apikey`, `cvv`, `cvc` or `onetimecode` | It may hold a secret that nobody declared as one |

⚠️ `form.values` is what was sent, passwords as plain text too. Give it to `fromForm` and nothing else. It is null once the form is refused.

A form with files has `enctype="multipart/form-data"`, and its struct names [`http.Upload`](../kscript-routes/README.md#files-in-a-form). `form->message("photo")` works for it. `form->old("photo")` is empty, because a browser never takes a file back.

With the sign-in of [kscript/auth](../kscript-auth/README.md#browser-sessions), check `auth.browserPost` before you show the page again, and pass the proof it accepted to the page as its own parameter. Send the page with its [Referrer-Policy](../kscript-auth/README.md#referrer-policy), as in `form->again(…)->withHeader("Referrer-Policy", auth.referrerPolicy)`, or the next post is refused.

| Cannot be read | Status |
| --- | --- |
| Broken JSON or form text, or a control field such as `_token` sent twice | 400 |
| A form over 8,192 characters or 128 fields, not counting files | 413 |
| Another media type or charset | 415 |
| JSON that is not an object, with `web.body` | 422 |

These answer `{"error":"unreadable","message":"…"}`, or the page with the message for the whole form.

The texts of one form hold 8,192 characters. `"http": {"formLimit": "64KB"}` in `kscript.json` raises that for the whole site, up to 896 KB. A form has at most 128 fields.

## Request and response helpers

Use `ctx->isReady()` before handling a route and `ctx->isMethod(http.Method.POST)` to check the method. Return `ctx->accepted()`, `ctx->noContent()`, `ctx->badRequest()`, `ctx->forbidden()`, `ctx->notFound()`, `ctx->conflict()` or `ctx->serviceUnavailable()` for common empty responses. A rejected context preserves its original status and Allow header. `dispatch` answers 403 to a change that a page of another site sent. `web.sameSite(request)` asks the same yourself. `web.Response` has an optional `location` field. Omit it, except in a redirect, the only status that sends it. `web.invalidInput(err)` is the 422 body that `ctx->unprocessable(err)` sends, and `web.unreadable(message)` the one for a body that could not be read. See the [account guard example](../../examples/notebook/main.kscript).
