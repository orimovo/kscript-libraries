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

## Authorize in a handler

`policy.authorize(allowed)` throws `Forbidden` when `allowed` is false. A routes or live block answers a bare 403 through its `fail` hook, and the message is never sent. Pass an ability's decision, such as `policy.authorize(canEdit(ctx, book))`. For a route-level check, use `->can(canEdit)` from [kscript/routes](../kscript-routes/README.md#bind-models-and-check-abilities).
