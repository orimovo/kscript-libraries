# kscript/test-app

Ask your app for a page in a test. No server is started and no port is opened.

```sh
kscript lib add kscript/test
kscript lib add kscript/test-app
```

With this `main.kscript`, whose `kscript/routes` has `"listen": true` in `kscript.json`:

```kscript
import "kscript/routes" as routes
import "kscript/web" as web

struct Person { name: string }

fn people(): web.Response => routes.json('[{"name":"Ann"}]')
fn add(person: Person): web.Response => routes.json(person->toJson())

routes {
    get("/people", people)->name(people)
    post("/people", add)->name(add)
}
```

Save this as `tests/people.test.kscript`:

```kscript
import "kscript/test" as test
import "kscript/test-app" as app

struct Person { name: string }

fn testList() {
    let reply = app.get("/people")
    test.equal(reply.status, 200)
    let people: list<Person> = reply->json()
    test.equal(people[0].name, "Ann")
}

fn testAdd() {
    let reply = app.post("/people", json: {name: "Bob"})
    test.equal(reply.status, 200)
    test.contains(reply.body, "Bob")
}

fn testMissing() {
    test.equal(app.get("/nothing").status, 404)
}
```

Lock the app and the tests, again after each change of a library or a permission. Then run them:

```sh
kscript lock --env dev
kscript lock --tests
kscript test
```

| Call | |
| --- | --- |
| `app.get(path)`, `app.delete(path)` | Ask, or remove |
| `app.post(path, body)`, `app.put`, `app.patch` | Send text. `json: {name: "Bob"}` sends data instead, without its `hidden` fields |
| `headers: {"Accept": "text/html"}` | On every call |
| `app.request("OPTIONS", path)` | Any other method |

| Reply | |
| --- | --- |
| `reply.status`, `reply.body` | The number and the text. `reply.bytes` has the bytes, for a picture |
| `reply->header("content-type")` | The first header with that name, or null |
| `reply->json()` | The body as data |

The app is the `main` program of the project. A request passes the same guards, limits and checks as one from a visitor. When the app fails, the answer is a 500, and the report of a failed test shows what the app printed.

| The app may use | When you run |
| --- | --- |
| Nothing outside itself | `kscript test` |
| An empty database for each test file. No mail, no other address | `kscript test --service FILE --temp-data` |
| ⚠️ The database, mail and addresses in the configuration beside `FILE`, also real ones | `kscript test --service FILE` |

Each request starts afresh, and no cookie is kept. Pass one yourself with `headers`. The tests of one file share what they store.
