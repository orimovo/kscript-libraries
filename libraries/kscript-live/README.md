# Server-rendered components and forms

Add `kscript/live` and `kscript/html` alongside [the web dependencies](../kscript-web/README.md). Each interaction submits an ordinary HTML form. You can update one component or render the whole page. Both work with JavaScript disabled.

The application authenticates the session, checks access to the resource and supplies a separate CSRF token from trusted session state. Generate it with `crypto.randomToken()` from `kscript/crypto` or another source of 32 random bytes encoded as 64 lowercase hexadecimal characters. Keep the expected token on the server. Never put login credentials in the form or trust a token supplied by the request as the expected value.

## Handle a request

The [full-page example](../../tests/webstack-site.test.kscript) checks the session with [route middleware](../kscript-middleware/README.md) before calling this handler. The [counter model](../../examples/counter-model/src/index.kscript) loads only that owner's counters and declares the actions the owner can use.

```kscript
import "example/counters" as model
import "kscript/live" as live
import "kscript/web" as web

fn counters(ctx: web.Context, session: model.Session): web.Response {
    if not ctx->isReady() { return ctx->error(ctx.status) }
    var page: live.Page = live.open(ctx.request, session->load())
    if page.change != null { page = page->saved(session->save(page.change)) }
    if page.reload { page = page->refresh(session->load()) }
    return page->reply(ctx.request)
}
```

The model's `load` method returns a `live.Snapshot`. Use `live.snapshot(components, token)` for a page or `live.scoped(instance, token, revision)` for a single component. Return `live.unavailable()` on a storage error or `live.unavailable(http.forbidden)` if access has been revoked.

- `live.open` leaves `page.change` empty on GET, HEAD and rejected requests. Only a valid POST produces a `live.Change`. It contains the server's ID, state, action, CSRF token and optional revision alongside validated field values.
- Save atomically with the session, resource, permissions and any revision checked in the write. Return a `live.Write` with `ok` and `affected`. A failed write returns 503. Zero matching rows produce a conflict. A single changed row requires a reload.
- `refresh` accepts fresh state without dispatching the POST again. A scoped success needs the same instance and a higher revision. A scoped write conflict also requests a reload so the app can show the latest state with status 409.
- `reply` renders the current controls on success and a generic error otherwise. A pending write or reload cannot render a stale success. The [component example](examples/counters.kscript) wraps the controls in a document and shows field errors and conflict messages.

The example applications delegate the service to `example/counters` and `kscript/sql` in their manifests. The model's single-cookie lookup serves disposable test sessions. Use your application's authenticated session in production. The [lifecycle tests](../../tests/live-lifecycle.test.kscript) exercise `kscript/live` without any host grants.

## Update one component

The [counter example](examples/counters.kscript) embeds two independently editable counters on the same page. Typing a draft name on the right and clicking the left counter preserves the draft and the parent page. Each counter is a sandboxed same-origin HTML document. The browser replaces just that document after a click. Each frame adds a GET on initial load. Changes from other tabs appear on the next request.

Use `kscript/http` 0.2.1-rc.6 or later. Give each instance a unique [field name](../kscript-web/README.md) and an accessible title. Compose the rendered frames into a trusted HTML template.

~~~~kscript
import "kscript/html" as html
import "kscript/live" as live

export fn dashboard(): string {
    let page = ```html
<main>
  <h1>Counters</h1>
  {{>left}}
  {{>right}}
</main>
```
    let left = live.frame("left", "Tea counter")
    let right = live.frame("right", "Coffee counter")
    return html.compose(page, {}, {left: left, right: right})
}
~~~~

Send both the parent and component documents with `http.respond(request, http.ok, body, "text/html", components: true)`. This allows same-origin frames and form submissions while blocking scripts. Use the actual status for error pages. A link beside each frame opens the same endpoint as a regular page for browsers that block embedded documents.

Map GET and POST to `/live/:id`. To use a different local prefix, pass `base: "/some/path"` to `live.frame` and change the routes to match. Load the instance by authenticated session and route ID. Never choose it from submitted form data.

For direct control over dispatch and rendering, use the lower-level functions.

1. On GET, render `live.fragment(instance, token, revision)` in the component document. Use a server-side CSRF token specific to this session and instance. Keep a nonnegative integer `live.Revision` for this instance.
2. On POST, reload authorized state and call `live.update(ctx.request, instance, token, revision)`. It accepts only the declared actions and bindings for this instance. The hidden action key includes its revision, for example `left.increment.0`. Check `event.input.ok` before writing. A mismatched revision returns 409 with `_request` set to `stale`. Render the latest state with a message so the user can review and retry.
3. Check the session, ID and revision again in the write and increment the revision atomically. If another request won the race, return 409. Reload the instance and render its new controls. Only the application owns persistence and authorization.

Run `python3 -B tests/reactive.py /path/to/kscript /path/to/kscript-services` from the repository root. The test creates disposable SQLite sessions and checks both the locked VM and standalone build.

For real clicks, append `--browser` with Node, Playwright and Chromium installed. The optional driver loads `playwright` from Node's module path. Set `CHROMIUM_EXECUTABLE_PATH` to select a local browser. The test disables JavaScript in the page and checks independent frame navigation, preservation of unsaved inputs, stale forms and the direct link.

## Render a full page with two instances

This independent example separates rendering from event handling. Give each instance a stable ID and the current state for this user. Declare only the actions the user can perform now.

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
    return live.dispatch(ctx.request, counters(left, right), token)
}
```

On GET, `page(0, 5, token)` renders two buttons. A click on the first posts `_action=left.increment` and `_token`. On POST, reload the user's current counts and call `click`. Check `event.input.ok` before writing. On success, `event.id` is `"left"` and `let state: ClickCounter = event.state` recovers the server record. Increment that user's left counter in storage, reload both values and call `page` again. The buttons now show 1 and 5. A failed event carries the status and errors in `event.input` and leaves the ID, action, state and input values empty.

For an editable label, pass `[live.bind(web.rule("label", maxLength: 64), "Name", label)]` as the third argument to `live.action`. Each binding supplies the visible text input and the rule for that action. Read the validated value from `event.input.values.label`. An action without bindings rejects every extra field.

- Pass the same set of authorized instances to render and dispatch. Each ID must be unique on the page and each action name unique within its instance. Use [web field names](../kscript-web/README.md) for both. The library checks declarations and rejects ambiguous names. Each instance needs at least one action. A page can have up to 128 actions.
- State remains in the application. Only the labels, field values, errors and button text you choose to display reach the page alongside the action key and CSRF token. The library escapes these display strings and never evaluates action names as code.
- Dispatch accepts POST only and applies the same route, origin, CSRF and input checks as `live.submit`. A token can be replayed while valid. Enforce authorization again when writing and use atomic updates for concurrent clicks.
- This is a full-page interaction. The library has no client runtime, automatic state store or automatic component discovery.

## Component block

**Experiment ([F14](https://github.com/orimovo/kscript-lang/blob/main/docs/elegant-blocks.md#f14--live-components)).** `live(...) { on(...) }` runs the whole request lifecycle. Load the authorized instance, then give one handler per declared action. Each handler writes and returns the fresh instance.

```kscript
import "kscript/http" as http
import "kscript/live" as live
import "kscript/web" as web

type Label with [string] { min: 1, max: 64 }
interface Counter { id: string, label: string, count: int }

fn ui(row: Counter): live.Component {
    let name = live.bind(web.rule("label", maxLength: 64), "Name", row.label)
    return live.component(row.id, row, [
        live.action("increment", "Count is {row.count}"),
        live.action("rename", "Rename", [name])
    ])
}

// Write the change atomically in your store, then return the fresh instance.
fn rename(input: live.Input, label: Label): live.Component {
    let row: Counter = input.state
    return ui({id: row.id, label: label->toString(), count: row.count})
}

export fn counter(request: http.Request, row: Counter, token: string, revision: live.Revision): web.Response {
    return live(request, component: ui(row), token: token, revision: revision) {
        on("increment") { return ui({id: row.id, label: row.label, count: row.count + 1}) }
        on("rename", rename)
    }
}
```

| Case | Reply |
| --- | --- |
| GET or HEAD | The controls at the current revision |
| Valid action | The handler's fresh instance at `revision + 1` |
| Stale revision, bad token, cross-site POST, unknown action | 409 or 403 before any handler runs |
| Invalid or undeclared field | 422 |
| Handler throws `NotFound`, `Validation`, `Forbidden`, `Conflict` | 404, 422, 403, 409. Anything else 500. No message text |
| Declared action without an `on` handler | 500 |

A named handler's parameters after `live.Input` read that action's validated fields and convert to their types. Check authorization again in the write, for example with `policy.authorize(...)` from [kscript/policy](../kscript-policy/README.md). Every reply renders `revision + 1`, so a handler that does not write leaves the next submit stale until reload. The [block test](../../tests/live-block.test.kscript) runs in `tests/webstack.py`.

## Standalone forms

Put these two helpers in their own module. On GET, call `render` with the current title and session token. On POST, pass the request context and the expected token to `save`. The caller owns the database write.

```kscript
import "kscript/live" as live
import "kscript/web" as web

export fn render(title: string, token: string, error: string = ""): string {
    let field = live.field("title", "Title", title, error)
    return live.form("save", token, [field], "Save")
}

export fn save(ctx: web.Context, token: string): web.Validation {
    return live.submit(ctx.request, "save", token, [web.rule("title", maxLength: 80)])
}
```

`live.form` posts to the current page. The action name is a fixed identifier, never a URL or executable expression. Labels, values, field errors and submit text are HTML-escaped. Use up to 126 unique text fields and 65,536 characters of display data. The [web input limits](../kscript-web/README.md) apply to the encoded submission including both hidden fields.

`live.submit` checks the route, method, browser fetch context when present, action name and CSRF token, then validates the remaining fields. Perform a write only when `result.ok` is true. Render the updated state or use `result.errors` to show errors beside each input. Requests can be replayed while a token is valid. For one-time actions, consume a token or enforce an idempotency key in the same transaction as the write.

## Run the example

The [integration example](../../tests/webstack-site.test.kscript) serves two counters per session at `/counters` and a separate title form at `/notes/7`. The [test harness](../../tests/webstack.py) creates two disposable sessions, gives each a separate cookie and CSRF token, and uses [SQL](../kscript-sql/README.md) for the counters.

Run `python3 -B tests/webstack.py /path/to/kscript /path/to/kscript-services` to exercise the locked VM and standalone build.
