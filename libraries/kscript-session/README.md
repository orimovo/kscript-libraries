# KScript session

Remembers a visitor between requests, before any sign-in: a basket, a language, a step of a form.

```kscript
import "kscript/http" as http
import "kscript/routes" as routes
import "kscript/session" as session

struct Cart { books: list<int> }

fn cart(request: http.Request): Cart => session.get(request, "cart") ?? {books: []}

fn show(request: http.Request): string => "{cart(request).books.length} books"

fn add(request: http.Request, id: int): routes.Redirect {
    session.put(request, "cart", {books: cart(request).books->push(id)})
    return routes.redirect(cartPage)
}

routes {
    get("/cart", show)->name(cartPage)
    post("/cart/:id", add)
}
```

It needs [`kscript-services`](../../services/README.md) 0.1.0-rc.24 or later, which needs no setting for this. Give the package both rights, then start the site with the provider:

```json
{ "kscript/session": { "path": "kscript-session", "listen": true, "service": true } }
```

```sh
kscript serve --service /opt/site/kscript-services
```

| Call | What it does |
| --- | --- |
| `get(request, "cart")` | The value as the type you ask for. `null` when there is none, when it ended, or when it no longer fits that type |
| `put(request, "cart", value)` | Keeps it. The first one makes the visit and its cookie |
| `put(request, "cart", value, keep: 30d)` | With an end of its own, at most 30 days from now |
| `forget(request, "cart")` | Removes one value |
| `clear(request)` | Removes the visit and its cookie. Do this at sign-out |

| Rule | |
| --- | --- |
| How long | Two weeks after the last request that read or kept something |
| How much | 32 values, 4,096 bytes each as JSON, 16 KiB for one visitor. More throws `SessionLimit` and keeps nothing |
| Where | One file of the provider for all workers of one computer. Several computers do not share it |
| When full | At 256 MiB or a million visitors, those that would end first make room |
| The cookie | `__Host-visit`: a random ID and nothing else, `HttpOnly`, `Secure`, `SameSite=Lax`. The file has only its digest. While you develop it is `visit` without `Secure`, because Safari keeps no other |
| In a test | `kscript test --service FILE --temp-data` gives [kscript/test-app](../kscript-test-app/README.md) a store of its own, which ends with the test |
| Pages that keep nothing | Set no cookie, so a cache may keep them |
| After sign-in | The values stay. Take over what the account should have, then `forget` it |
| Not for | Passwords and other `hidden` values (`KS_HIDDEN`), who is signed in ([`kscript/auth`](../kscript-auth/README.md)), or the only copy of an order |

Two requests of one visitor at the same moment: the last `put` of a name wins.
