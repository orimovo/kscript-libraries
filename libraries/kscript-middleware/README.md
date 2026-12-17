# Route middleware and guards

`kscript/middleware` applies an ordered list of access decisions before a controller runs. Route dispatch returns a typed `web.Context`. A failed guard clears the route name and parameters. Always return on failure **before** fetching private data or changing state. The middleware package cannot open a session, database or socket.

Declare `kscript/middleware`, `kscript/http`, `kscript/router`, `kscript/query` and `kscript/web` in the application. The example also uses [kscript/auth](../kscript-auth/README.md) and `kscript/service`. Set `"service": true` on the auth dependency. The application checks the identity before calling `account`.

```kscript
import "kscript/auth" as auth
import "kscript/http" as http
import "kscript/middleware" as gate
import "kscript/router" as router
import "kscript/web" as web

fn account(request: http.Request, identity: auth.Identity): web.Response {
    let access = gate.signedIn(identity->isSignedIn())
    let protected = gate.group([router.get("/account", "account")], [access])
    let routes: gate.Pipeline = gate.pipeline([protected])
    let ctx = routes->dispatch(request)
    if not ctx->isReady() { return ctx->error(ctx.status) }
    return ctx->text("Signed in")
}

fn main() {
    let request: http.Request = {
        status: http.ok, method: http.Method.GET, path: "/account",
        query: "", headers: {}, body: ""
    }
    let guest = auth.authenticate(request->header("Authorization"))
    echo account(request, guest).status
}
```

Save this as `main.kscript`, run `kscript lock main.kscript` and then `kscript run main.kscript --locked`. The example prints 403. The request has no credentials, so the guest check runs without a provider. The [notebook](../../examples/notebook/main.kscript) verifies bearer tokens with an identity store and uses separate guards for guests and signed-in users.

Use `gate.FailureStatus` for a guard failure. Its `oneOf` refinement allows 400, 403, 404, 409, 415, 422, 429 and 503. An invalid status is rejected even when constructing a `Guard` directly.

## Route blocks

Prefer lazy guards in a [routes block](../kscript-routes/README.md#guard-a-group-and-one-route). Write the guard as a function of the route context, such as `fn signedIn(ctx: routes.Context): bool`. Pass it as `group("/notes", use: signedIn)` or chain `->use(owner, failure: http.notFound)` to one route. The application calls the guard only after a method and path match, so a public route never opens the identity store. A guard returns a `bool`. Its failure status is a `gate.FailureStatus`, 403 by default. The routes library receives the decision and never the function, so it needs no grant that the guard uses.

Group guards run from outermost to innermost, then route guards and [named policies](../kscript-policy/README.md) in declaration order. The first rejection wins and later guards and the handler never run. The version check in the challenge example validates the request format and provides no authentication.

`routes(with: policy)` and `group(prefix, guard)` still accept an eager `gate.Guard` for one prerelease. They are deprecated because the decision is computed before routing.

## Dispatch with a pipeline

`gate.pipeline` and `gate.group` are deprecated for the same reason. Move their routes to a routes block with lazy guards.

A group without guards inherits only the global guards. Keep routes sharing a handler in the same group. A request must pass global guards and then its matched group. A missing group policy fails closed. HEAD inherits the matched GET policy. Dispatch preserves routing errors such as a disallowed method. The library accepts up to 128 groups, 256 total routes and 64 decisions at each stage.

For a resource check, apply `ctx->through([gate.owner(identity->owns(note.owner))])` after loading the record. This hides a foreign record behind a 404. Check the owner in the database write as well. Use `gate.guest(identity->isGuest())` for anonymous access. An invalid credential is ineligible for both policies. Keep boolean decisions server-side and separate from request data. Use `gate.guard(permitted)` for a custom policy or the typed result from `kscript make middleware Access`.

The guards receive results. KScript evaluates arguments before entering the pipeline, so keep writes and expensive operations out of guard lists. The first rejection wins. `gate.throttle(admitted)` turns a rejected quota decision into HTTP 429. It does not store counters. The [identity provider](../../services/README.md#limit-password-attempts) maintains authentication attempt limits. For state-changing browser requests verify the session, origin and CSRF token before constructing an authenticated decision. After a controller, `ctx->finish(reply)` suppresses the payload of a rejected context or a server error.

[Executable cases](../../tests/middleware.test.kscript) cover shared routes, custom guards, resource ownership and invalid policy tables. Run `python3 -B tests/middleware.py /path/to/kscript` to check the VM and standalone executable.
