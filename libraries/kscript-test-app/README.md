# kscript/test-app

Ask your app for a page in a test, click through it and fill in its forms. No server is started and no port is opened.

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
| `reply->press("Save", {title: "Dune"})` | Fill in the form of this button, press it and go where it leads |

| Reply | |
| --- | --- |
| `reply.status`, `reply.path` | The number, and the address that was asked |
| `reply.location` | Where a redirect leads, or null |
| `reply->text()` | What a person reads: no tags and no scripts |
| `reply->element("#total")` | The first element that the selector names |
| `reply->elements("li.done")` | Every such element, in the order of the page |
| `reply.body`, `reply.bytes` | All of it as text, or as bytes for a picture |
| `reply->header("content-type")` | The first header with that name, or null |
| `reply->json()` | The body as data |

## Fill in and press

```kscript fragment
fn testRename() {
    let page = app.get("/books/7/edit")
    let saved = page->press("Save", {Title: "Dune Messiah", read: true, shelf: "Back"})
    assert(saved.path == "/books/7")
    assert(saved->element("h1").text == "Dune Messiah")
    assert(saved->element("p.flash")->hasClass("good"))
}
```

`press` sends what a browser would send: hidden inputs such as a form proof, what the page had filled in, then your values. It works on a [live component](../kscript-component/README.md) too: `page->press("Remove Tea")`.

| | |
| --- | --- |
| Button | By its text, or its `aria-label` |
| Input | By its `name`, or the text of its label |
| Tick box | `true` or `false`. Several of one name take a list |
| Radio button, `select` | By the value or the words beside it. Only what the page offers |
| Two buttons with one text | `page->press("Remove", inside: "li[data-key=7]")` |
| An `element` | `.text`, `.classes`, `->hasClass("done")`, `->attribute("href")` |
| A selector | A tag, `#id`, `.class`, `[name=value]`, joined, and a space for "somewhere inside" |

⚠️ No script runs. A button that only a script acts on, a file input and `required` or `pattern` in the browser are not tried: the server's own checks are.

## Sign in as somebody

Press the buttons of your own sign-in page. The cookie stays with the visitor.

```kscript fragment
fn ann(): app.Reply {
    let page = app.get("/sign-in", headers: {Host: "shop.example"})
    return page->press("Sign in", {Email: "ann@example.com", Password: "a fixture passphrase"})
}

fn testOrders() {
    assert(ann()->visit("/account/orders")->elements("li").length == 2)
    assert(app.get("/account/orders").status == 401)
}
```

Name the host of `http.origin` as `Host`, or the sign-in is refused as coming from another site. A policy or a guard is a function: call it with any user.

## What fails a test

A test fails with a `TestFailure` that says what is there instead. Its `reason` is for a `catch`:

| `reason` | Because |
| --- | --- |
| `noLink` | No link has this text. The report lists the links |
| `links` | Two links have this text and lead to different places |
| `outside` | It leads to another site |
| `noAnswer` | The app ended before it answered |
| `noRedirect` | The answer names no other address |
| `noButton`, `buttons` | No button has this text, or several do. The report lists them |
| `noField`, `fields` | The form has no such input, or two have this label |
| `choice`, `hidden`, `file` | A person could not fill this in |
| `disabled`, `noForm` | The button is off, or only a script acts on it |
| `noElement` | The selector names nothing |
| `redirects` | More than 10 redirects in a row |
| `again` | A 307 or 308 asks for a `POST` once more |

A request says that it comes from a page of your own app (`Sec-Fetch-Site: same-origin`). Give that header yourself to ask as another site. `Secure` cookies are sent too, because the host is this computer.

The app is the `main` program of the project. A request passes the same guards, limits and checks as one from a visitor. When the app fails, the answer is a 500, and the report of a failed test shows what the app printed.

| The app may use | When you run |
| --- | --- |
| Nothing outside itself | `kscript test` |
| An empty database for each test file. No mail, no other address | `kscript test --service FILE --temp-data` |
| ⚠️ The database, mail and addresses in the configuration beside `FILE`, also real ones | `kscript test --service FILE` |

`app.get` and the other calls start afresh each time, without a cookie. The tests of one file share what they store. A case without these calls can undo what it saves with [`->undone()`](../kscript-sql/README.md#a-test-that-saves-nothing).
