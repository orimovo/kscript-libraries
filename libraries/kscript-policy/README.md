# Named request policies

A policy defines a request check once. The library decides when to call it. Declare `kscript/policy`, `kscript/http`, `kscript/middleware`, `kscript/router`, `kscript/web` and `kscript/query` in the application. The policy package has no host permissions.

Save this as [policies.kscript](../../examples/route-groups/policies.kscript).

```kscript
import "kscript/http" as http
import "kscript/policy" as policy

export policy HasAnswer(failure: http.unprocessableContent) {
    fn allowed(request: http.Request): bool => request.body != ""
}
```

Import the file as `policies`. Calling `policies.HasAnswer()` creates the policy without evaluating its method. The [routes example](../kscript-routes/README.md#guard-a-group-and-one-route) uses `put("/answer", submit)->require(policies.HasAnswer())`. The library checks the selected request after earlier guards pass. A rejection skips the handler. The default failure is 403. The middleware library validates any replacement status.

Outside a route, import `kscript/policy` and call `rule->allowed(request)` for a boolean or `rule->check(request)` for a [middleware guard](../kscript-middleware/README.md). Check again for each new request. The policy name is required. Use `policy SignedIn { … }` for a local binding and `export policy SignedIn { … }` for a reusable factory. Authenticate with a trusted identity provider before granting access. A request header or body by itself cannot establish identity.

Run `python3 -B libraries/kscript-routes/tests/plans.py /path/to/kscript` from the repository root to exercise the locked VM and standalone server.

## Decide before every ability

A method named `before` in a policy block returns `bool?`. `true` allows every ability, `false` refuses, and `null` lets the ability decide. Its parameters are the first ones of every ability, with the same names and types, and a block with `before` has no `allowed`. It needs a compiler newer than 0.18.0. ⚠️ An older one takes `before` for one more ability and never asks it.

## Name the abilities of a model

`policy Book { fn update(book: Book): bool … }` declares the abilities of one model ([F16 B](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f16-b--policy-blocks)). The block binds no name. Each `fn` becomes `Book.update`, and the library sees only the member names.

```kscript fragment
import "kscript/policy" as policy

policy Book(strict: true) {
    fn update(request: http.Request, book: Book): bool => book.owner == user(request)
    fn remove(request: http.Request, book: Book): bool => user(request) == "admin"
}

routes { put("/books/:book", save)->can(update) }
```

* `->can(update)` finds the ability in the policy of a model the handler binds. Use `->can(Book.update)` when two bound models both define it, and `->can(policies.Book.update)` for a policy in an import. A listed `policies(...)` file in an [app block](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f17--app-bootstrap-across-route-files) is found without an import.
* `strict: true` makes the compiler refuse a route that binds `Book` without one of its abilities. It is off by default.
* A method named `allowed` is the classic request check above, not an ability, and its block keeps its name. Use separate blocks for the two styles. An omitted `allowed` denies.
* Needs a host compiler with policy blocks. The [policy fixture](../../tests/fixtures/routes/policy.test.kscript) is checked by `libraries/kscript-routes/tests/plans.py`.

## Authorize in a handler

`policy.authorize(allowed)` throws `Forbidden` when `allowed` is false. A routes block answers a bare 403 through its `fail` hook, and the message is never sent. Pass an ability's decision, such as `policy.authorize(canEdit(request, book))`. For a route-level check, use `->can(canEdit)` from [kscript/routes](../kscript-routes/README.md#bind-models-and-check-abilities).
