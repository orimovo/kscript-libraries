# kscript/test-app

Ask your app for a page in a test, and click through it. No server is started and no port is opened.

```sh
kscript lib add kscript/test-app
```

With this `main.kscript`, whose `kscript/routes` has `"listen": true` in `kscript.json`:

```kscript
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/web" as web

struct Person { name: string }

fn home(): web.Response => routes.html("<h1>Books</h1><a href='/books'>All books</a>")
fn books(): web.Response => routes.html("<ul><li>Dune</li></ul>")
fn people(): web.Response => routes.json([{name: "Ann"}]->toJson())
fn add(person: Person): web.Response => routes.json(person->toJson(), http.created)
fn hello(request: http.Request): web.Response => routes.text("Hello {http.cookie(request, "name") ?? "stranger"}")
fn name(): routes.Redirect {
    http.addCookie({name: "name", value: "Ann", maxAge: 3600})
    return routes.redirect(greeting)
}

routes {
    get("/", home)
    get("/books", books)
    get("/people", people)
    post("/people", add)
    get("/hello", hello)->name(greeting)
    post("/name", name)
}
```

Save this as `tests/people.test.kscript`:

```kscript
import "kscript/test-app" as app

struct Person { name: string }

fn testLink() {
    let home = app.get("/")
    assert(home.status == 200)
    let list = home->follow("All books")
    assert(list.path == "/books")
    assert(list->text()->contains("Dune"))
}

fn testVisitor() {
    let named = app.post("/name")
    assert(named.location == "/hello")
    assert(named->follow()->text() == "Hello Ann")
    assert(named->visit("/hello")->text() == "Hello Ann")
    assert(app.get("/hello")->text() == "Hello stranger")
}

fn testData() {
    let people: list<Person> = app.get("/people")->json()
    assert(people[0].name == "Ann")
    assert(app.post("/people", json: {name: "Bob"}).status == 201)
}

fn testMissing() {
    assert(app.get("/nothing").status == 404)
}
```

Lock the app and the tests, again after each change of a library or a permission. Then run them:

```sh
kscript lock --env dev
kscript lock --tests
kscript test
```

| Ask | |
| --- | --- |
| `app.get(path)`, `app.delete(path)` | As a visitor who was never here |
| `app.post(path, body)`, `app.put`, `app.patch` | Send text. `json: {name: "Bob"}` or `form: {name: "Bob"}` sends data instead. JSON leaves out `hidden` fields |
| `accept: "text/html"`, `headers: {"X-Note": "7"}` | On every call |
| `app.request("OPTIONS", path)` | Any other method |

| Go on from an answer | |
| --- | --- |
| `reply->follow()` | Go where a redirect leads |
| `reply->follow("All books")` | Click the link with this text |
| `reply->visit(path)` | Ask for a page as the same visitor, with the cookies until here |
| `reply->post(path)`, `put`, `patch`, `delete` | Send something as the same visitor |

| Reply | |
| --- | --- |
| `reply.status`, `reply.path` | The number, and the address that was asked |
| `reply.location` | Where a redirect leads, or null |
| `reply->text()` | What a person reads: no tags and no scripts |
| `reply.body`, `reply.bytes` | All of it as text, or as bytes for a picture |
| `reply->header("content-type")` | The first header with that name, or null |
| `reply->json()` | The body as data |

A test fails with a `TestFailure` that says what is there instead. Its `reason` is for a `catch`:

| `reason` | Because |
| --- | --- |
| `noLink` | No link has this text. The report lists the links |
| `links` | Two links have this text and lead to different places |
| `outside` | It leads to another site |
| `noAnswer` | The app ended before it answered |
| `noRedirect` | The answer names no other address |
| `redirects` | More than 10 redirects in a row |
| `again` | A 307 or 308 asks for a `POST` once more |

A request says that it comes from a page of your own app (`Sec-Fetch-Site: same-origin`). Give that header yourself to ask as another site. `Secure` cookies are sent too, because the host is this computer.

The app is the `main` program of the project. A request passes the same guards, limits and checks as one from a visitor. When the app fails, the answer is a 500, and the report of a failed test shows what the app printed.

| The app may use | When you run |
| --- | --- |
| Nothing outside itself | `kscript test` |
| An empty database for each test file. No mail, no other address | `kscript test --service FILE --temp-data` |
| ⚠️ The database, mail and addresses in the configuration beside `FILE`, also real ones | `kscript test --service FILE` |

`app.get` and the other calls start afresh each time, without a cookie. The tests of one file share what they store.
