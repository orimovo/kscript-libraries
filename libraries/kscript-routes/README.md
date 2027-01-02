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

A guard covers the routes written under it in its own file. With an `app { routes("routes/api.kscript", prefix: "/api", use: auth) }` bootstrap ([F17](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f17--app-bootstrap-across-route-files)), `use:` and `prefix:` apply to the routes in that file only, like a Laravel middleware group. Another file can still answer under `/api`, so guard those routes in their own file. `bootstrap(use: auth) { … }` guards all listed files.

A page of another site cannot change anything: a POST, PUT, PATCH or DELETE that a browser sends from there answers 403 before the guards. The sites of [`corsOrigins`](../kscript-http/README.md#for-every-answer) may. For an address that other sites must post to, write `group("/hook", anySite: true) { … }` and check the message yourself.

Inside a group, `post("")` serves the group's own path, as `post("/")` does.

A route table is run for each request and stops at the route that answers. A path that no request could match, such as `"users"` or `"/a//b"`, is refused by a request that no earlier route answers, and `check` does not find it. Of two routes with one method and path, the first declared answers. Give every table this one test, which asks for a page that no route serves and so reaches every route:

```kscript fragment
fn testRouteTable() {
    assert(app.get("/no-such-page").status == 404)
}
```

Here `app` is [`kscript/test-app`](../kscript-test-app/README.md).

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

Routes are tried in declaration order, not ranked. An early `/:rest*` shadows every route after it, including their guards, so write literal routes first, then captures, then wildcards. A typed literal is the exception: `get(/shop/:code<int>, byCode)` leaves `/shop/tea` to a later `get("/shop/:name", byName)`. This needs the next compiler.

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

`->can(ability)` is a lazy guard that answers 403. An ability is an ordinary function, so a typo is a compile error. Its typed parameters after the context come from **path segments only**. `policy.authorize(allowed)` throws `Forbidden` inside a handler, which answers a bare 403. An ability can throw as well, and is [answered the same way](#errors). Needs a compiler with guard parameters ([F16](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f16--guards-and-policies)).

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

`resource("/books", books, key: "book")` routes every standard action the module `books` exports. Missing actions are not routed. Modifiers such as `->can(canEdit)` apply to each route.

| Write | Routes and names |
| --- | --- |
| `resource("/books", books, only: [index, show])` | Those two |
| `resource("/books", books, except: [destroy])` | All but that one |
| `resource("/books", books)->name(books)` | All, named `booksIndex`, `booksShow` and so on, for `routes.url(booksShow, id: 7)` |

`only:`, `except:` and `->name` need the next compiler. Needs a compiler with resource children ([F15](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f15--routes-after-f3f12)).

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

`routes.redirect(bookPage, id: 7)` answers 303 See Other with `Location: /books/7`. Pass `status: http.movedPermanently`, `http.found`, `http.temporaryRedirect` or `http.permanentRedirect` for 301, 302, 307 or 308. Any other status throws. The target is a route name, never text. Labels fill its `:params` and the rest become the query, as with `routes.url`. Every value is percent-encoded, so request text cannot add a host or a segment. A missing path parameter is a compile error, `KS_ROUTE_PARAM`. A target over 2,048 characters answers 500. A path parameter named `status` cannot be a label; pass `values: {status: …}`. A `/`, `.` or `..` path value has no URL, so `url` throws and the reply is 500. Check request text before you redirect with it.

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

A handler parameter typed by an interface, such as `input: NewBook`, takes a form or a JSON object. Both are checked against the interface before the handler runs. A form sends only text, so each field is [read as its declared type](#forms). JSON has its own types: `{"pages":"412"}` is refused for an `int`.

```text
POST /store  Content-Type: application/json  {"title":"Dune","pages":412}
```

| Body | Reply |
| --- | --- |
| Fits the interface | The handler runs |
| Wrong or missing fields | 422 with [every problem](../kscript-web/README.md#typed-input): path, expected type and a message |
| Another shape, read with `post("/repos", save)->reads(RepoApi)` | The [JSON mapping](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#json-mappings) reads it. A problem has the path that the client sent, such as `owner.login` |
| A JSON list, read with `post("/repos", saveAll)->reads([RepoApi])` | The handler takes `repos: list<Repo>`. A problem names the item too, such as `[1].owner.login`. Anything else than a list is 422 with a message |
| JSON that does not parse, repeats a key, has a number out of range, or holds over 48 levels, 10,000 items in one list or 100,000 values | 400 with a message |
| A form over 8,192 characters or 128 fields | 413 with a message |
| JSON that is not an object, a malformed form, or another media type or charset | 422 with a message |
| Over 917,504 bytes, or a form with [more than its files may hold](#files-in-a-form) | 413 |

### Forms

The declared type says how each field is read. Nothing is named twice.

```kscript
import "kscript/routes" as routes

struct NewNote { title: string, tags: list<string>, related: list<int>, pinned: bool, remind?: int }
fn store(input: NewNote): NewNote => input

routes {
    post("/notes", store)->bodyLimit(4096)
}
```

| Declared | Sent | Read as |
| --- | --- | --- |
| `tags: list<string>` | `tags=hot&tags=green`, `tags=hot`, nothing | `["hot", "green"]`, `["hot"]`, `[]` |
| `related: list<int>` | `related=7` | `[7]` |
| `remind?: int` | `remind=5`, `remind=`, nothing | `5`, not sent, not sent |
| `pinned: bool` | `pinned=on`, nothing | `true`, `false` |
| Any field that is not a list | The name twice | Refused |

The [full rules](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#read-a-form) are in the language reference. `->bodyLimit(4096)` answers 413 for a body over that many bytes, form, JSON or other. It can only lower what the server reads. For the whole site write `bodyLimit` and `uploadLimit` in [kscript.json](../kscript-http/README.md#for-every-answer).

`->timeout(30s)` gives one route longer than five seconds, up to 15 minutes. Such a program serves with two workers or more, and the [rules](https://github.com/orimovo/kscript-lang/blob/main/docs/http.md#a-route-that-takes-longer) say how. It needs the next compiler.

### Show a refused form again

`->refused(page)` calls a page of your application when the form is refused. A browser gets the page with what was typed and a message at each field. Any other caller gets the JSON above.

````kscript
import "kscript/routes" as routes
import "kscript/view" as view
import "kscript/web" as web

type Title with [string] { min: 1, max: 40 }
struct NewBook { title: Title, pages: int, tags: list<string>, lent: bool, code: hidden string }

view BookPage(form: web.Form) {
    ```html
    <form method="post" action="/books">
      <p>{form->message()}</p>
      <label>Title <input name="title" value="{form->old("title")}"></label> <p>{form->message("title")}</p>
      <label>Pages <input name="pages" value="{form->old("pages")}"></label> <p>{form->message("pages")}</p>
      <label><input type="checkbox" name="tags" value="old" checked={form->chosen("tags", "old")}> Old</label>
      <label><input type="checkbox" name="lent" checked={form->chosen("lent", "true")}> Lent out</label>
      <label>Code <input type="password" name="code"></label> <p>{form->message("code")}</p>
      <button>Save</button>
    </form>
    ```
}

fn create(): view.Html => BookPage(web.fill({pages: 100}))

fn store(input: NewBook): string {
    if input.title == "Dune" => web.refuse("title", "That title is taken")
    return "Saved {input.title}"
}

routes {
    get("/books/new", create)
    post("/books", store)->refused(BookPage)
}
````

| Case | Answer |
| --- | --- |
| A field is missing or wrong | The page, 422. Without a browser JSON, 422 |
| The handler calls `web.refuse("title", "…")`, or `Book->create(…)` of [kscript/orm](../kscript-orm/README.md#save) is refused | The same |
| The form could not be read | The page with the message for the whole form, and the status 400, 413 or 415 |
| A guard or `->bodyLimit` refuses | Its own answer, without the page |
| Any other failure, `throw Validation "…"` included | [Its status](#errors), as without a page |

| Rule | Detail |
| --- | --- |
| The page | Takes one `web.Form`, and may take path segments, `request: http.Request` and values of a provider. It cannot take the body |
| It returns | Markup of a view, or a `web.Response` for headers of its own. Its status 200 becomes that of the form. Any other status stays |
| Shown again | Every declared field except `hidden` and `private` ones, uploads and names that read like a secret, [listed here](../kscript-web/README.md#show-a-form-again) |
| ⚠️ A signed-in form | Call `auth.browserPost` first in the handler, as on any route. Refused input never gets that far, and another site can post it, so the page knows nothing of who asks. Before it shows an account or its next proof, let it take `request: http.Request` and call `auth.browserPost` too, with the proof in `web.body(request).values`. It also sends the [Referrer-Policy](../kscript-auth/README.md#referrer-policy): return `routes.html(…)->withHeader("Referrer-Policy", auth.referrerPolicy)` |

Needs a compiler with `->refused` (after 0.16.0). To read the form yourself, use [`web.form`](../kscript-web/README.md#show-a-form-again).

### Ask the database

An `ask` line of the declared type says what the database must confirm: that a value is free, or that a record exists. The answer is in the same reply as every other problem.

```kscript
import "kscript/http" as http
import "kscript/orm" as orm
import "kscript/routes" as routes
import "kscript/shared" as shared

orm Team(table: "teams") { id: orm.Id, name: string }
orm User(table: "users") { id: orm.Id, email: email(unique), team: Team.Id }

struct Signup {
    email: email
    team: Team.Id
    ask email free in User.email
    ask team exists in Team
}

// Who may ask, and how often.
fn budget(request: http.Request): bool {
    // One visitor first, then everyone together.
    return shared.take("asks:{request.visitor}", limit: 20, per: 1m).allowed and shared.take("asks", limit: 600, per: 1m).allowed
}

fn signup(input: Signup): string {
    User->create(input)
    return "Saved {input.email}"
}

routes {
    post("/users", signup)->asks(budget)
}
```

| Case | Answer |
| --- | --- |
| The email is taken and team 99 is missing | 422 with both problems, or the page of `->refused(page)` |
| The email is not an email | 422. Only the team is asked about |
| `budget` answers `false` | 429 with one problem for the whole form, and no question. With another problem in the form, 422 with that one |
| The database does not answer | 503 without a body |
| Someone takes the email in between | The index refuses the write, and `create` answers 422 at `email` |

| Rule | Detail |
| --- | --- |
| `->asks(budget)` | ⚠️ Required, because guests reach these questions before any sign-in. `group("/admin", asks: budget)` covers a group, and the nearest one counts. It takes a declared function that returns `bool`, with the parameters of a guard |
| When it is called | Once for a request, just before the first question. A form in which no field passed spends no try |
| Who else may ask | Nobody. Guards and the policy of the handler come first |
| Editing | With `fn update(user: User, input: Profile)` on `/users/:user`, `free` leaves out that user. Put a guard on the route: a caller could otherwise learn whether a value belongs to the record in the path |
| Give each budget its own key | Two routes that share `"asks:{request.visitor}"` share the tries |
| ⚠️ Count everyone too | A guest can have many addresses. The second `take` stops them together. Set it well above a busy minute: while it is spent, nobody can send the form. Count the address first, so that one without tries takes none from the others |
| ⚠️ Count what the client cannot choose | `request.visitor` is the address of the visitor, or its /64 for IPv6. Behind a proxy start the site with `--trust-proxy`, otherwise all guests have the address of the proxy and share 20 tries |

The lines are in the [language reference](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#ask-a-model-about-a-field). `routes` gets no access to the database: the application asks. Needs a compiler with `ask` lines (after 0.16.0). Check: `python3 -B tests/form_asks.py KSCRIPT SERVICES`.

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
    post("/albums", store)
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
- One file for `more` is a list of one, and none leaves it out.
- `web.form` reads such forms too, and puts a message beside the field of a file. It never sends a file back: the visitor chooses it again.

⚠️ `routes` checks no origin for a form with files either. See the note on `auth.browserPost` below.

### Notes

Only `application/json` with no charset or `charset=utf-8` is read as JSON. A guard runs before the body is read. `routes` checks no origin for either body kind, so a signed-in route asks for [`user: auth.User`](../kscript-auth/README.md#the-signed-in-user), which checks them, or calls `auth.browserPost(request, input.csrf)`. For a list or other JSON root, ask for `request: http.Request` and call `request.body->parseJson()`.

JSON bodies need a compiler with `text->parseJson()`, newer than 0.5.0.

## Errors

A handler or a guard that throws ends the request. The type of the error decides what the visitor gets.

```kscript
import "kscript/http" as http
import "kscript/routes" as routes

error SeatTaken(status: http.conflict, exposed) { seat: int }

fn book(seat: int): string {
    if seat == 7 => throw SeatTaken "That seat is taken" { seat: seat }
    if seat > 40 => throw NotFound "No seat {seat}"
    return "Booked"
}

routes { post("/seats/:seat", book) }
```

| Thrown | A browser gets | Any other client gets |
| --- | --- | --- |
| `SeatTaken` | 409, `That seat is taken` | 409, `{"error":"SeatTaken","message":"That seat is taken","data":{"seat":7}}` |
| The same without `exposed` | 409, `409 Conflict` | The same |
| `NotFound` | 404, `404 Not Found` | The same |
| Any error without a status, and a bug of your own | 500, `500 Internal Server Error` | The same |

| Name | Status |
| --- | --- |
| `BadRequest` | 400 |
| `Unauthorized` | 401 |
| `Forbidden` | 403 |
| `NotFound` | 404 |
| `Conflict` | 409 |
| `Validation` | 422 |
| `TooManyRequests` | 429 |
| `Unavailable` | 503 |

* `exposed` is a promise to visitors. Without it the message and the fields never leave the server. A `hidden` field and the `cause` never do.
* A browser is a client that accepts `text/html`. It gets the message as plain text.
* `retryAfter: 30s` on any error above with a status sends `Retry-After: 30`. It is a duration, rounded up to seconds, or whole seconds. One below zero is left out.
* The status belongs to the thrown value. A copy with a changed field, or JSON that says it is a `SeatTaken`, has none.
* A guard that throws is answered the same way, and the handler does not run.
* The [error chapter](https://github.com/orimovo/kscript-lang/blob/main/docs/errors.md) has the rules of the declaration.

## Serve static files

`kscript serve --public public` is enough: `public/css/site.css` answers `/css/site.css` and `/static/css/site.css`. A route with the same path wins.

Write a route to put the files behind a guard or below another path. `get("/static/:rest*", routes.files)` serves the `--public` folder.

⚠️ A program with a files route of its own sends no file without a route: `/plan.png` and `/static/plan.png` are 404 unless a route answers them. A guarded file has one address only. It counts when any file of the program, a package you use included:

| Names | Such as |
| --- | --- |
| `routes.files`, used or not | `get("/private/:rest*", routes.files)`, or in a listed `routes` file |
| The type `routes.Files` | `fn shelf(): routes.Files => {prefix: "/private/"}` |
| `http.serveFile` | A check of your own around it |

A file below the `--read` folder has no address of its own either, because only your handler knows who may have it. `kscript serve --read . --public public` therefore serves nothing without a route: give `--read` a folder of its own. A handler never writes the field `asset` of a `web.Response`: return `routes.files`.

For public files beside private ones, add a second route such as `get("/static/:rest*", routes.files)`. Both serve the whole `--public` folder, so keep private files out of it: put them below `--read` and answer with [`routes.file`](#return-a-response) behind the guard. The files get the types and cache rules of [`http.serveFile`](../kscript-http/README.md). Guards and prefixes work as on any route.

| Request | Reply |
| --- | --- |
| A file | 200, or 304 when the browser has it |
| No such file, or a type that is not served | 404 |
| Started without `--public` | 500 |

⚠️ Do not call `http.serveFile` inside a handler that also returns a response: the reply is sent twice, and the server logs `KS_STREAM` for every file. A handler can return `routes.Files` with its own `prefix` instead.

## Send people to the sign-in page

`to:` names the page for a browser that a guard refuses. `after:` changes every answer.

```kscript
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

// Fixture identity only. Use auth.member and auth.guest in a real application.
fn member(request: http.Request): bool => request->header("X-User") != null
fn guest(request: http.Request): bool => not member(request)
fn stamped(request: http.Request, answer: web.Response): web.Response => answer->withHeader("X-Served-By", "books")

fn home(): string => "Home"
fn signIn(): string => "Sign in"
fn enter(request: http.Request): routes.Redirect => routes.next(request, start)
fn orders(): string => "Orders"

routes(after: stamped) {
    get("/", home)->name(start)
    get("/sign-in", signIn)->use(guest, to: home)
    post("/sign-in", enter)
    group("/orders", use: member, to: signIn) {
        get("/", orders)
    }
}
```

| Request | Answer |
| --- | --- |
| A browser opens `/orders?page=2` | 303 to `/sign-in?next=%2Forders%3Fpage%3D2` |
| Anything else asks for it: a program, a form, a script of a page | 401, or `failure:` |
| `POST /sign-in?next=%2Forders` | 303 to `/orders`. `routes.next` takes only a path of this site, otherwise the named route |
| A signed-in browser opens `/sign-in` | 303 to `next`, or to the page of `to:` |
| A browser follows a link from another site to `/orders` | A small page opens the same address again, because cookies do not count on the first visit |

`to:` takes the function of a `get` route without values in its path. When two pages send to each other, such as an account and a sign-in page, the one with a `post` route at the same path is the sign-in page. Otherwise write `back: true` beside `to:` on the page to come back to.

| `after:` on | Sees |
| --- | --- |
| `->after(f)`, `group(.., after: f)`, `routes("file", after: f)` in `bootstrap` | Its own routes, also when a guard refused |
| `routes(after: f) { }`, `bootstrap(after: f) { }` | Everything, also 404 and 405 |

`after: [first, second]` takes several, and inner ones run first. The function gets the request and the answer, and returns an answer. When it throws, the visitor gets a bare 500. It cannot swap the contents of a file. Check: `python3 -B tests/http_answers.py /path/to/kscript`.

## Go back, and know the route

| Write | Is |
| --- | --- |
| `routes.back(request, home)` | A redirect to the page that the person came from. From another site, or without `Referer`, to the route `home` |
| `routes.current(request)` | The name of the route that answers, or null |

A `Referrer-Policy` of `no-referrer` sends no `Referer`, so `back` then goes to the named route. Check: `python3 -B tests/http_requests.py /path/to/kscript`.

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
| Add a header | `routes.text("ok")->withHeader("X-Trace", "a1")` |
| Add several | `routes.text("ok")->withHeaders(limit->headers())`, such as the [headers of a limit](../kscript-shared/README.md#limit-visitors) |
| Send another type | `routes.text(rows, type: "text/csv; charset=utf-8")` |
| Send JSON | `routes.json(value)`, or text that is JSON already |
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

A handler that returns text replies 200 with `text/plain`. A handler that returns a `web.Response` chooses the status and content type. The compiler binds each handler by its static result, so both can sit in one block. Build one with `routes.text(body, status)`, `routes.html(markup)`, `routes.json(value)`, `routes.bytes` or `routes.file`. A record or interface result answers JSON 200, and `routes.Redirect` answers 303. A handler must return text or responses on every path, not both. A server error never sends the handler's body, except one built with `routes.failure` or an [exposed error](#errors). This needs a compiler with `handleText` selection hooks and kscript/routes 0.3.0-rc.1. Use 0.2.0 with older compilers.

## Live components

A page may hold [live components](../kscript-component/README.md). Nothing is written here: `routes` takes each press, asks the guards and the handler of that page again, and draws the answer.

| Path | What `routes` does |
|---|---|
| `POST` to a page with `?_live=ID` | One press on that page. Any other `POST` needs a `post(…)` as before |
| `GET /_live/component.HASH.js` | Sends the script of the component package |

An application that uses `kscript/routes` also lists `kscript/component`, `kscript/view` and `kscript/html` in its `kscript.json`.

## Matching and responses

* A plain `routes { … }` block receives one request and is public. Omit `request:` when you have not called `http.receive()`. To check the current request or use its fields in handlers, receive it once and pass it as shown.
* `with:` takes one `middleware.Guard`. Omission or `null` means public access. Evaluate the decision on the server. For protected routes pass an explicit rejection when credentials are missing or invalid. The guard runs before any matched handler. Malformed requests, unknown paths and method mismatches retain their HTTP errors.
* `get`, `head`, `post`, `put`, `patch`, `delete` and `options` take a path beginning with `/`. Nested groups combine prefixes. A handler declares the segments it reads by name, and `request: http.Request` for the raw request. The query string is separate. Paths are case-sensitive. See [kscript/router](../kscript-router/README.md) for named path parameters and [paths](#paths-wildcards-and-methods) for decoding.
* The first matching method and path wins. GET also handles HEAD, with the same byte length and no response body. Put a dedicated `head` before `get` to override it. A known path with a different method returns 405 and an `Allow` header. Unknown paths return 404.
* Return a string on every handler path. Only the selected, permitted handler runs. Keep route arguments free of side effects, and put application work inside the handler. The block sends one plain-text reply and returns the send result.

For a standalone build, run `kscript build main.kscript --out ./site --locked` and `./site --serve --listen 127.0.0.1:8000`. The application still needs a runtime listener. Run `python3 -B libraries/kscript-routes/tests/plans.py /path/to/kscript` from the repository root to test both backends on private loopback.

## The route table

`routes.table()` gives every route with its method, path, name, handler, guards, `meta` and types, for a menu, a sitemap or [an API document](../kscript-openapi/README.md). `->meta({label: "Books"})` adds data: write it as a literal. `kscript routes` lists the same in the terminal.

A handler of a GET route that takes a record, as in `fn search(input: Search)`, reads its fields from the query.
