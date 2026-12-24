# Serve text routes

Use a host CLI with scoped blocks and listener delegation. Add `kscript/routes`, `kscript/policy`, `kscript/http`, `kscript/middleware`, `kscript/web`, `kscript/router` and `kscript/query` to the application. Set `"listen": true` on the **routes** dependency so it can call the reviewed [HTTP adapter](../kscript-http/README.md). Keep the application lock under version control.

Save this as `main.kscript`. The [middleware guard](../kscript-middleware/README.md) requires a nonempty body for POST.

```kscript
import "kscript/http" as http
import "kscript/middleware" as gate
import "kscript/routes" as routes

let request = http.receive()
let middleware = gate.guard(request.method != http.Method.POST or request.body != "", http.unprocessableContent)
routes(with: middleware, request: request) {
    get(path: "/status") { return "ready" }
    post(path: "/echo") { return request.body }
}
```

Run `kscript lock main.kscript`, review the lock, then run `kscript serve --locked`. Visit [the status route](http://127.0.0.1:8000/status) for `ready`. Try `curl -d tea http://127.0.0.1:8000/echo` to echo the text. An empty POST returns 422 without entering the handler.

## Guard a group and one route

The [challenge example](../../examples/route-groups/main.kscript) uses `kscript/routes` and `kscript/policy`. Both handlers under `/challenge/:id` require the version header. Only PUT requires a nonempty answer. The public `/ping` route sits outside the group.

```kscript
import "kscript/http" as http
import "kscript/routes" as routes
import "./policies.kscript" as policies

fn input(id: string): string => "Challenge " + id
fn submit(id: string, request: http.Request): string => id + ": " + request.body
fn version(request: http.Request): bool => request->header("X-API-Version") == "1"

routes {
    get("/ping") { return "pong" }
    group("/challenge/:id", use: version, failure: http.badRequest) {
        get("/input", input)
        put("/answer", submit)->require(policies.HasAnswer())
    }
}
```

`use: version` is a lazy guard. The application calls `version(request)` only after a method and path under the group match, so `/ping` never reads the header. `failure:` sets the status for a rejected guard, 403 by default. Chain `->use(check, failure: …)` to guard one route. Guards run outermost first and stop at the first rejection. The routes library receives only the decision, so a guard that calls `kscript/auth` needs no extra grant on `kscript/routes`.

[policies.kscript](../../examples/route-groups/policies.kscript) declares the [policy](../kscript-policy/README.md) in a separate file. The routes library calls its `allowed(request)` method only after previous guards have passed. A denied request keeps the first failure status and skips the handler.

A guard covers the routes written under it in its own file. With an `app { routes("routes/api.kscript", prefix: "/api", use: auth) }` bootstrap ([F17](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f17--app-bootstrap-across-route-files)), `use:` and `prefix:` apply to the routes in that file only, like a Laravel middleware group. Another file can still answer under `/api`, so guard those routes in their own file.

`group(prefix, guard)` with a precomputed `gate.Guard` still works for one prerelease and is deprecated. The eager `->use(gate.Guard)` modifier is removed in 0.3.0.

From the libraries repository root, copy the locked example and its packages into a temporary directory.

```sh
app=$(mktemp -d)
cp -R examples/route-groups/. libraries/kscript-routes libraries/kscript-policy libraries/kscript-http libraries/kscript-json libraries/kscript-middleware libraries/kscript-web libraries/kscript-router libraries/kscript-query "$app/"
(cd "$app" && kscript check --locked && kscript serve --port 8000 --locked)
```

In another terminal, try the two handlers. The first returns `Challenge 7` and the second echoes `7: tea` without saving it. Omit the header on either request for 400. Keep the header and remove `-d tea` for 422 on PUT.

```sh
curl -i -H 'X-API-Version: 1' http://127.0.0.1:8000/challenge/7/input
curl -i -H 'X-API-Version: 1' -X PUT -d tea http://127.0.0.1:8000/challenge/7/answer
```

## Paths, wildcards and methods

| Do | How |
| --- | --- |
| Take the rest of a path | `get("/files/:rest*", show)`: last segment only, zero or more segments, `rest` is `""` when none |
| Answer every method, never 405 | `any("/hook", hook)` |
| Answer listed methods | `match("/hook", [http.Method.GET, http.Method.POST], hook)`: GET serves HEAD, a 405 allows exactly these |

The raw path is split on `/` first, then each segment is percent-decoded once as strict UTF-8. Handlers and literal routes see the decoded text. `request.path` stays raw.

| Request path | Answer |
| --- | --- |
| Bad escape or UTF-8, empty segment, trailing slash, over 32 segments or 2,048 characters | 400 |
| An escaped letter, digit, `-`, `.`, `_` or `~`, such as `/%61dmin` | 400 |
| A decoded `/` (`%2F`), backslash, NUL, DEL or C0 or C1 control | 400 |

Routes are tried in declaration order, not ranked. An early `/:rest*` shadows every route after it, including their guards, so write literal routes first, then captures, then wildcards.

Write route patterns decoded. A pattern with `%`, a trailing slash or `//` throws `RouteContract`. `url()` encodes literal segments and values. It throws for a `.` or `..` value, a `/` in a `:name` value, and an empty, `.` or `..` part of a `:name*` value.

Other characters can still be written two ways, such as `@` and `%40`, or `%c3` and `%C3`. Use `->can` or `->use` for checks rather than comparing `request.path`.

## Typed handler parameters

A handler declares only the parameters it uses, with no context. Each one reads its path segment, then the first query pair with the same name. Needs a compiler with the `param` hook ([F4](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f4--typed-handler-parameters)).

```kscript
fn show(id: int): string => "book " + id->toString()
fn tagged(tag: slug, page: int = 1): string => tag->toString() + " page " + page->toString()

routes {
    get("/books/:id", show)
    get("/tags/:tag", tagged)
}
```

| Request | Response |
| --- | --- |
| `GET /books/7` | 200 `book 7` |
| `GET /books/x` or `/books/99999999999999999999` | 404. The handler does not run |
| `GET /tags/rust?page=3` | 200 `rust page 3` |
| `GET /tags/rust?page=x` | 422, JSON that names `page` |

A handler that declares `ctx: routes.Context` is a `KS_RENAMED` error with a quick fix to `request: http.Request`. The [params fixture](../../tests/fixtures/routes/params.test.kscript) is checked by `tests/plans.py`.

## Check abilities and bind models

`->can(ability)` is a lazy guard that answers 403. An ability is an ordinary function, so a typo is a compile error. Its typed parameters after the context come from **path segments only**. `policy.authorize(allowed)` throws `Forbidden` inside a handler, which answers a bare 403. Needs a compiler with guard parameters ([F16](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f16--guards-and-policies)).

```kscript
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/policy" as policy

// Fixture identity only. Read an authenticated session in a real application.
fn user(request: http.Request): string => request.headers->get("x-user", "")

fn canEdit(request: http.Request, owner: string): bool => owner == user(request)
fn edit(owner: string): string => "edited {owner}"
fn remove(request: http.Request, owner: string): string {
    policy.authorize(user(request) == "admin")
    return "removed {owner}"
}

routes {
    put("/notes/:owner", edit)->can(canEdit)
    delete("/notes/:owner", remove)
}
```

| Request | Response |
| --- | --- |
| `PUT /notes/ann` with `X-User: ann` | 200 `edited ann` |
| `PUT /notes/ann` with `X-User: bob` | 403. The handler does not run |
| `DELETE /notes/ann` with `X-User: ann` | 403. The `authorize` message is never sent |

A parameter typed by a [model](../kscript-orm/README.md#route-model-binding), such as `book: Book`, loads the record from its key in a guard or a handler. A missing record answers 404 before anything runs. Because guards read the path only, `?book=1` cannot satisfy a guard on `/by-id/:id`. The [can fixture](../../tests/fixtures/routes/can.test.kscript) is checked by `tests/plans.py`.

## Resource routes

`resource("/books", books, key: "book")` routes every standard action the module `books` exports. Missing actions are not routed. Modifiers such as `->can(canEdit)` apply to each route. `->name` is refused; name a route separately. Needs a compiler with resource children ([F15](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f15--routes-after-f3f12)).

| Export | Route |
| --- | --- |
| `index` | `GET /books` |
| `create` | `GET /books/create` |
| `store` | `POST /books` |
| `show` | `GET /books/:book` |
| `edit` | `GET /books/:book/edit` |
| `update` | `PUT` and `PATCH /books/:book` |
| `destroy` | `DELETE /books/:book` |

The key is the handlers' parameter: with `show(book: Book)` the routes use `:book`, and the model binds. Pass `key:` only when no keyed handler takes parameters (default `id`). A keyed handler that does not declare the key is a compile error, so a guard and the handler always read the same path segment. Modifiers apply to every route, including `index`, `create` and `store`. A guard that takes the key, such as `->can(owns)` with `owns(book: Book)`, is therefore a compile error on a resource: guard the keyed routes separately. The first matching route wins, so put a hand-written route before a resource it overlaps. The [resource fixture](../../tests/fixtures/routes/resource.test.kscript) is checked by `tests/plans.py`.

## Redirect to a named route

`routes.redirect(bookPage, id: 7)` answers 303 See Other with `Location: /books/7`. Pass `status: http.found`, `http.temporaryRedirect` or `http.permanentRedirect` for 302, 307 or 308. Any other status throws. The target is a route name, never text. Labels fill its `:params` and the rest become the query, as with `routes.url`. Every value is percent-encoded, so request text cannot add a host or a segment. A missing path parameter is a compile error, `KS_ROUTE_PARAM`. A target over 2,048 characters answers 500. A path parameter named `status` cannot be a label; pass `values: {status: …}`. A `/`, `.` or `..` path value has no URL, so `url` throws and the reply is 500. Check request text before you redirect with it.

A handler that returns `routes.Redirect` answers 303 with no body. Invalid input never reaches the handler: a body or parameter that fails its type answers 422 and names each [problem](../kscript-web/README.md#typed-input).

```kscript
import "kscript/routes" as routes

fn show(id: string): string => "book {id}"
fn latest(): routes.Redirect => routes.redirect(bookPage, id: 7, tab: "notes")

routes {
    get("/books/:id", show)->name(bookPage)
    get("/latest", latest)
}
```

| Request | Response |
| --- | --- |
| `GET /latest` | 303, `Location: /books/7?tab=notes`, empty body |
| `GET /books/7` | 200 `book 7` |

## Read a request body

A handler parameter typed by an interface, such as `input: NewBook`, takes a form or a JSON object. Both are checked against the interface before the handler runs, and text converts to the declared type in both.

```text
POST /store  Content-Type: application/json  {"title":"Dune","pages":412}
```

| Body | Reply |
| --- | --- |
| Fits the interface | The handler runs |
| Wrong or missing fields | 422 with [every problem](../kscript-web/README.md#typed-input): path, expected type and a message |
| JSON that does not parse, repeats a key, has a number out of range, or holds over 48 levels, 10,000 items in one list or 100,000 values | 400 with a message |
| A form over 8,192 characters or 128 fields | 413 with a message |
| JSON that is not an object, a malformed form, or another media type or charset | 422 with a message |
| Over 917,504 bytes, or a form with [more than its files may hold](#files-in-a-form) | 413 |

### Lists in a form

A name that a form sends more than once is a list. A field declared as one value refuses it.

```kscript
import "kscript/routes" as routes

struct NewNote { title: string, tags: list<string>, related?: list<int> }
fn store(input: NewNote): NewNote => input

routes {
    post("/notes", store)->form(lists: ["tags", "related"], numbers: ["related"])->bodyLimit(4096)
}
```

| Form | `tags` |
| --- | --- |
| `title=Tea&tags=hot&tags=green` | `["hot", "green"]`, with or without `->form` |
| `title=Tea&tags=hot` | `["hot"]` |
| `title=Tea` | `[]` |

| Modifier | Use |
| --- | --- |
| `->form(lists: ["tags"])` | One value or none is a list too. A form cannot say so itself |
| `->form(numbers: ["related"])` | The values of a list are numbers. A field with one value needs a name here only when it may be left blank, such as `age?: int` |
| `->form(flags: ["gift"])` | An unchecked box is `false` |
| `->bodyLimit(4096)` | 413 for a body over that many bytes, form, JSON or other. It can only lower what the server reads |

A typed handler always answers JSON. To show the form again with its messages, use [`web.form`](../kscript-web/README.md#show-a-form-again).

### Files in a form

A field typed `http.Upload`, or a struct of your own with it, takes a file. The page needs `enctype="multipart/form-data"`.

```kscript
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

struct Photo with [http.Upload] {
    rule size <= 5000000
    rule type in ["image/png", "image/jpeg", "image/webp"]
}
struct NewAlbum { title: string, photo: Photo, more?: list<Photo> }

fn store(album: NewAlbum): web.Response {
    if not album.photo->save(album.photo.name) => return routes.text("That name is taken", http.conflict)
    return routes.text("{album.title}: {album.photo.name}, {album.photo.size} bytes", http.created)
}
fn show(name: string): web.Response => routes.file(http.file(name), show: true)

routes {
    post("/albums", store)->form(lists: ["more"])
    get("/photos/:name", show)
}
```

```sh
kscript serve main.kscript --write photos --read photos --locked
```

| The visitor sends | Answer |
| --- | --- |
| A picture that fits | The handler runs. [`name`, `type`, `size`, `->bytes()` and `->save(name)`](../kscript-http/README.md#take-a-form-with-files) |
| A PDF called `cat.png`, a picture over 5,000,000 bytes, or none | 422 that names `photo` |
| More than all the files of the type may hold, and 64 KiB for the rest | 413, before the files are read |
| Files that the type does not name | They are dropped |

- The largest form follows from the types. A file without a `rule size` line has 1 MiB, and a list has room for 16 files.
- A form over 1 MiB waits below `--write` in a file without a name. Without that flag it answers 413. The guards of the route run first, then the handler's other parameters such as `user: auth.User`, then its own `->can`. So nobody whom one of them refuses sends a file. All of them run a second time when the form is there.
- At most 8 large forms are there at a time, from their first byte until their request ends, and at most 4 of them from one address. That second limit is off on a loopback listener and with `--socket-per-ip`, since a proxy sends all visitors from one address. One more answers 503 with `Retry-After`. A visitor who sends nothing for 5 seconds, or less than 16 KiB a second, is dropped.
- In one-shot mode, without `--serve`, a form has the 5 seconds of its request.
- `->save(name)` copies the file, and a request has 5 seconds. A form near 1 GiB needs a disk that writes that fast.
- `web.form` reads such forms too, and puts a message beside the field of a file. It never sends a file back: the visitor chooses it again.

⚠️ `routes` checks no origin for a form with files either. See the note on `auth.browserPost` below.

### Notes

Only `application/json` with no charset or `charset=utf-8` is read as JSON. A guard runs before the body is read. `routes` checks no origin for either body kind, so a signed-in route still calls `auth.browserPost(request, origin, input.csrf)`. For a list or other JSON root, ask for `request: http.Request` and call `request.body->parseJson()`.

JSON bodies need a compiler with `text->parseJson()`, newer than 0.5.0.

## Serve static files

`get("/static/:rest*", routes.files)` serves the `--public` folder, for example `kscript serve --public public`. The files get the types and cache rules of [`http.serveFile`](../kscript-http/README.md). Guards and prefixes work as on any route.

| Request | Reply |
| --- | --- |
| A file | 200, or 304 when the browser has it |
| No such file, or a type that is not served | 404 |
| Started without `--public` | 500 |

⚠️ Do not call `http.serveFile` inside a handler that also returns a response: the reply is sent twice, and the server logs `KS_STREAM` for every file. A handler can return `routes.Files` with its own `prefix` instead.

## Return a response

### Bytes and files

```kscript
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

fn sums(): web.Response => routes.bytes("date,sum\n2026-12-24,12\n"->toBytes(), "sums.csv")
fn film(): web.Response => routes.file(http.file("film.mp4"), show: true)
fn report(month: slug): web.Response => routes.file(http.file("reports/{month}.pdf"), name: "Report {month}.pdf")

routes {
    get("/sums.csv", sums)
    get("/film", film)
    get("/reports/:month", report)
}
```

| Call | Answer |
| --- | --- |
| `routes.bytes(data, name, show, status)` | Bytes the handler made. The browser saves them as `name` |
| `routes.file(http.file(name), name, show)` | A file of any size below `--read`, or 404 |

`withHeader` and `addCookie` work on both. The [types, names and `show`](../kscript-http/README.md#answer-with-bytes-or-a-file) are those of `kscript/http`.

### Session cookies

`withCookie` and `withSession` send one session cookie in `kscript/auth`'s form. Other cookies and headers use the helpers below, checked by [kscript/http](../kscript-http/README.md#headers-cookies-and-external-redirects).

| Do | How |
|---|---|
| Add a header | `routes.text("ok")->withHeader("Retry-After", "30")` |
| Add a typed cookie | `routes.text("ok")->addCookie({name: "theme", value: "dark", maxAge: 86400})` |
| Do either on a redirect | `routes.redirect(home)->asResponse()->addCookie(cookie)` |
| Redirect to a declared origin | `return routes.external("https://git.example.org/")` |
| Send a 503 or 500 JSON body | `return routes.failure('\{"error":"busy"}', retryAfter: 5)` |

| Do | How |
|---|---|
| Sign in, then redirect | `return routes.redirect(home)->withCookie(cookie)` (use POST) |
| Reply with a cookie | `return routes.text("in")->withSession(cookie)` |

| Rule | Enforced by |
|---|---|
| `__Host-kscript=<64 hex>` or an empty id with `Max-Age=0` (logout), `Path=/`, `Secure`, `HttpOnly`, `SameSite=Lax` or `Strict`, 30 days at most. Any other attribute, CR, LF, NUL or non-ASCII is refused | `kscript/http`, always, even for a hand-built `Response` |
| Same charset, prefix and 180-byte cap, as an earlier check | `withCookie` and `withSession` (a bare 500) |
| A server error (5xx) never carries a cookie | `kscript/http` |

Take the cookie from `kscript/auth`. The form is checked, not the id: a handler that builds the id from request text can fix a session. A cookie that `kscript/http` refuses ends the connection with no reply.

A handler that returns text replies 200 with `text/plain`. A handler that returns a `web.Response` chooses the status and content type. The compiler binds each handler by its static result, so both can sit in one block. Build one with `routes.text(body, status)`, `routes.html(markup)`, `routes.json(encoded)`, `routes.bytes` or `routes.file`. A record or interface result answers JSON 200, and `routes.Redirect` answers 303. A handler must return text or responses on every path, not both. A server error never sends the handler's body, except one built with `routes.failure`. This needs a compiler with `handleText` selection hooks and kscript/routes 0.3.0-rc.1. Use 0.2.0 with older compilers.

## Matching and responses

* A plain `routes { … }` block receives one request and is public. Omit `request:` when you have not called `http.receive()`. To check the current request or use its fields in handlers, receive it once and pass it as shown.
* `with:` takes one `middleware.Guard`. Omission or `null` means public access. Evaluate the decision on the server. For protected routes pass an explicit rejection when credentials are missing or invalid. The guard runs before any matched handler. Malformed requests, unknown paths and method mismatches retain their HTTP errors.
* `get`, `head`, `post`, `put`, `patch`, `delete` and `options` take a path beginning with `/`. Nested groups combine prefixes. A handler declares the segments it reads by name, and `request: http.Request` for the raw request. The query string is separate. Paths are case-sensitive. See [kscript/router](../kscript-router/README.md) for named path parameters and [paths](#paths-wildcards-and-methods) for decoding.
* The first matching method and path wins. GET also handles HEAD, with the same byte length and no response body. Put a dedicated `head` before `get` to override it. A known path with a different method returns 405 and an `Allow` header. Unknown paths return 404.
* Return a string on every handler path. Only the selected, permitted handler runs. Keep route arguments free of side effects, and put application work inside the handler. The block sends one plain-text reply and returns the send result.

For a standalone build, run `kscript build main.kscript --out ./site --locked` and `./site --serve --listen 127.0.0.1:8000`. The application still needs a runtime listener. Run `python3 -B libraries/kscript-routes/tests/plans.py /path/to/kscript` from the repository root to test both backends on private loopback.
