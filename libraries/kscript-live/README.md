# Server-rendered components and forms

Add `kscript/live` and `kscript/html` alongside [the web dependencies](../kscript-web/README.md). Map GET and POST for the same path. Each interaction submits an ordinary HTML form and renders a complete response without JavaScript.

The application authenticates the session, checks access to the resource and supplies a separate CSRF token from trusted session state. Generate it with `crypto.randomToken()` from `kscript/crypto` or another source of 32 random bytes encoded as 64 lowercase hexadecimal characters. Keep the expected token on the server. Never put login credentials in the form or trust a token supplied by the request as the expected value.

## Two instances of a typed component

Use a typed function for each component. Give each instance a stable ID and the current state for this user. Declare only the actions the user can perform now.

```kscript
import "kscript/live" as live
import "kscript/web" as web

interface ClickCounter { id: string, count: int }
enum CounterAction { increment }

fn counter(state: ClickCounter): live.Component {
    let button = live.action(CounterAction.increment, "Count is {state.count}")
    return live.component(state.id, state, [button])
}

fn counters(left: int, right: int): list {
    return [counter({id: "left", count: left}), counter({id: "right", count: right})]
}

export fn page(left: int, right: int, token: string): string {
    return live.render(counters(left, right), token)
}

export fn click(ctx: web.Context, left: int, right: int, token: string): live.Event {
    return live.dispatch(ctx, counters(left, right), token)
}
```

On GET, `page(0, 5, token)` renders two buttons. A click on the first posts `_action=left.increment` and `_token`. On POST, reload the user's current counts and call `click`. Check `event.input.ok` before writing. On success, `event.id` is `"left"` and `let state: ClickCounter = event.state` recovers the server record. Increment that user's left counter in storage, reload both values and call `page` again. The buttons now show 1 and 5. A failed event carries the status and errors in `event.input` and leaves the ID, action, state and input values empty.

For an editable label, pass `[live.bind(web.rule("label", maxLength: 64), "Name", label)]` as the third argument to `live.action`. Each binding supplies the visible text input and the rule for that action. Read the validated value from `event.input.values.label`. An action without bindings rejects every extra field.

- Pass the same set of authorized instances to render and dispatch. Each ID must be unique on the page and each action name unique within its instance. Use [web field names](../kscript-web/README.md) for both. The library checks declarations and rejects ambiguous names. Each instance needs at least one action. A page can have up to 128 actions.
- State remains in the application. Only the labels, field values, errors and button text you choose to display reach the page alongside the action key and CSRF token. The library escapes these display strings and never evaluates action names as code.
- Dispatch accepts POST only and applies the same route, origin, CSRF and input checks as `live.submit`. A token can be replayed while valid. Enforce authorization again when writing and use atomic updates for concurrent clicks.
- This is a full-page interaction. The library has no client runtime, automatic state store or automatic component discovery.

## Standalone forms

```kscript
import "kscript/live" as live
import "kscript/web" as web

export fn render(title: string, token: string, error: string = ""): string {
    let field = live.field("title", "Title", title, error)
    return live.form("save", token, [field], "Save")
}

export fn save(ctx: web.Context, token: string): web.Validation {
    return live.submit(ctx, "save", token, [web.rule("title", maxLength: 80)])
}
```

`live.form` posts to the current page. The action name is a fixed identifier, never a URL or executable expression. Labels, values, field errors and submit text are HTML-escaped. Use up to 126 unique text fields and 65,536 characters of display data. The [web input limits](../kscript-web/README.md) apply to the encoded submission including both hidden fields.

`live.submit` checks the route, method, browser fetch context when present, action name and CSRF token, then validates the remaining fields. Perform a write only when `result.ok` is true. Render the updated state or use `result.errors` to show errors beside each input. Requests can be replayed while a token is valid. For one-time actions, consume a token or enforce an idempotency key in the same transaction as the write.

## Run the example

The [integration example](../../tests/webstack-site.kscript) serves two counters per session at `/counters` and a separate title form at `/notes/7`. The [test harness](../../tests/webstack.py) creates two disposable sessions, gives each a separate cookie and CSRF token, and uses [SQL](../kscript-sql/README.md) for the counters. The simple cookie lookup is a test fixture. Use your application's session handling in production. Only the example needs the database and service grant.

Run `python3 -B tests/webstack.py /path/to/kscript /path/to/kscript-services` to exercise the locked VM and standalone build.
