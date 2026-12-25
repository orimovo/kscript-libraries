# kscript/component

Server-rendered forms and typed pieces of a page. Each interaction submits an ordinary HTML form and works with JavaScript disabled. Import it as `component`, next to `kscript/view`.

Add the shared packages alongside it: `kscript/html`, `kscript/view` and [the web dependencies](../kscript-web/README.md).

| You have | Use |
| --- | --- |
| Actions known when you write the code | [`action` methods](#declared-actions), checked by the compiler |
| The same, with revisions, conflicts and field errors handled | [A declared component in the page lifecycle](#a-declared-component-in-the-page-lifecycle) |
| One component replaced without a page load, when scripts are on | [The optional client](#update-in-place-with-the-optional-client) |
| Actions the application picks for each user and row | [An action list built at run time](#instances-built-at-run-time) |

## Declared actions

A piece of a page with typed state, and the actions a page may call on it.

⚠️ Preview. It needs a compiler with `action` in components, newer than 0.10.0.

````kscript
import "kscript/component" as component
import "kscript/view" as view

struct Issue { id: int, title: string, closed: bool }

component IssueCard {
    issue: Issue

    action close() => {issue: Issue(id: issue.id, title: issue.title, closed: true)}

    ```html
    <article><h1>{issue.title}</h1><button on={close}>Close issue</button></article>
    ```
}

let card: IssueCard = {issue: Issue(id: 7, title: "Tea", closed: false)}
echo component.form("/issues/7/close", {csrf: "token", revision: 12}, IssueCard.view(card))

// In the handler, after the session, CSRF token and permission checks.
let sent = component.submission({_action: "close", csrf: "token", revision: "12"}, ["csrf", "revision"])
let action: IssueCard.Action = sent.action
let next = IssueCard.apply(card, action, sent.input)
echo next.issue.closed
````

| Piece | Behaviour |
| --- | --- |
| `action name(..)` | The only member a page can call. A plain `fn` is a helper: naming it in `on={…}` is `KS_VIEW` |
| `Name.view(state)` | `view.Html`, escaped like any typed view |
| `Name.apply(state, action, input)` | The next state. It stores nothing. An undeclared, missing or mistyped input throws `Validation` |
| `Name.Action` | Only the declared actions. Binding any other posted text to it fails |
| `component.form(path, controls, content)` | A POST form to a path on this site, with one hidden field per control. Content holding another form is refused |
| `component.submission(values, controls)` | Splits a form body into action, controls and input. `ok` is false when a control or the action is missing |

### What the application still does

Sign-in, the CSRF and origin check, loading the state from its own store, permission, the revision check and the write. Never build the state from the request.

A field cannot be `view.Html` yet. Pass such content to the page's view instead.

Form values are text. An action parameter can be `string`, a refinement of it, a native text type or an [`int`](#a-declared-component-in-the-page-lifecycle).

The [issue tracker](../../examples/issues-web/README.md) runs one set of HTTP tests against a hand-written form and a component.

## A declared component in the page lifecycle

`component.declared` puts a `component Name { … }` through the same `open`, `saved`, `refresh` and `reply` as an instance built at run time. The library then checks the origin, form token, instance, revision and allowed action.

⚠️ `on:submit`, `bind`, `computed`, `int` inputs and `inputErrors` need a compiler newer than 0.13.0.

````kscript
import "kscript/component" as component
import "kscript/http" as http
import "kscript/view" as view
import "kscript/web" as web

type Label with [string] { trim, min: 1, max: 64 }
interface Row { id: string, label: string, count: int, editor: bool, revision: component.Revision, csrf: string }

component CounterCard {
    label: string
    count: int
    editor: bool

    action add(by: int) => {count: count + by}
    action rename(label: Label) => {label: label->toString()}

    ```html
    <form on:submit={add}><input bind={by} value="1"><button>Count is {count}</button></form>
    <k:if editor>
      <form on:submit={rename}><input bind={label} value="{label}"><button>Rename</button></form>
    </k:if>
    ```
}

fn cardOf(row: Row): CounterCard => {label: row.label, count: row.count, editor: row.editor}

fn present(row: Row): component.Snapshot {
    let key = component.key(row.id, row.csrf, row.revision)
    let allowed: list<string> = row.editor ? ["add", "rename"] : ["add"]
    return component.declared(key, row, allowed, CounterCard.view(cardOf(row), key))
}

fn act(page: component.Page, row: Row, action: CounterCard.Action, input: map, save: fn(Row, CounterCard): component.Write): component.Page {
    let next: CounterCard = CounterCard.apply(cardOf(row), action, input) catch Validation => return page->refused(component.inputErrors(err))
    return page->saved(save(row, next))
}

// `load` and `save` are your own store, scoped to the signed-in user. `save`
// must check the permission and `row.revision` again in the write itself.
fn counter(request: http.Request, load: fn(): Row, save: fn(Row, CounterCard): component.Write): web.Response {
    let row = load()
    var page = component.open(request, present(row))
    let change = page.change
    if change != null {
        let action: CounterCard.Action = change.action
        page = act(page, row, action, change.values, save)
    }
    if page.reload { page = page->refresh(present(load())) }
    return page->reply(request)
}
````

| Piece | Behaviour |
| --- | --- |
| `component.key(id, token, revision)` | What each form carries. Use a CSRF token for this session and component |
| `<form on:submit={name}>` | A real POST form for one action, with its hidden fields. Then `Name.view(state, key)` takes the key. `on:submit` comes first in the tag |
| `bind={label}` | Names an input of that form's action, checked by the compiler. It does not write the value |
| `component.fields(key)` | The same hidden fields for a `<form method="post">` you write yourself. Both are checked the same way |
| `component.declared(key, state, allowed, content)` | A `Snapshot`. `allowed` lists the actions this user may call, from your permission check |
| `component.inputErrors(err)` | Which inputs failed, such as `{label: "KS_REFINEMENT"}`, from the caught `Validation` |
| `page->refused(errors)` | 422 for input that `Name.apply` refused. Nothing was written |
| `component.content(snapshot)` | The markup as `view.Html`, to place in your own page |

| Request | Answer |
| --- | --- |
| Wrong token, origin, instance, or an action outside `allowed` | 403, before the component runs |
| An older revision | 409, even when the action is no longer allowed |
| Input the action does not accept | 422 once you call `refused` |

An action reads its inputs like [any form](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#read-a-form), by the declared type.

| Input | Read as |
| --- | --- |
| `by: int` | Whole decimals such as `12` or `-3`, never `012`, `+3`, `3.0` or a space |
| `price: float` | `12` or `12.5` |
| `live: bool` | `on`, `true` or `1`, and `off`, `false` or `0`. Not sent is `false` |
| `tags: list<string>` | One value or none is a list too. A refused item is named, as in `tags[1]` |
| `by?: int` left blank | ⚠️ Refused, unlike in a form of a route. Use a second action, or a text input |

`float`, `bool` and list inputs need a compiler after 0.16.0. `bind` does not know a checkbox yet, and it names all inputs of a form or none, so write `name` on each input of such a form.

- A component without a `<form>` gets one around all of it. Pressing a button then sends every input, and `Name.apply` refuses inputs its action does not declare. Give each action its own form when they take different inputs.
- ⚠️ The revision check here only refuses a page that is already old. Two requests can pass it together, so `save` must update only where the stored revision still matches, and return `affected: 0` otherwise.
- A form without `component.fields`, one that posts to another site, or a view that offers an action outside `allowed` throws `Component` instead of rendering.
- A component cannot hold `formaction`, `formmethod` or `<base>`, which is a `KS_VIEW` build error. ⚠️ Markup from `view.unsafeRaw` or another `view` is yours to check.
- One snapshot holds one declared component. For several on a page, give each its own route, as the [declared counter example](examples/declared-counters.kscript) does with frames.

`python3 -B tests/reactive.py` runs one set of HTTP tests against that example and the one built at run time.

## Update in place with the optional client

`client/component.js` sends the same forms and replaces one component instead of the page. Nothing depends on it: with scripts off, or if it fails to load, every form still posts.

⚠️ Preview. The [example](examples/enhanced-counters.kscript) uses `bind` and `on:submit`, so it needs a compiler newer than 0.13.0.

| Step | Do this |
| --- | --- |
| 1 | Copy `client/component.js` into a folder that you serve with `http.serveFile` and `--public` |
| 2 | Put `<script type="module" src="/static/component.js"></script>` in the page's `<head>` |
| 3 | List the text of `component.policy` under `http.contentSecurityPolicy` in the application's `kscript.json`, and send it as the `Content-Security-Policy` of that page only |
| 4 | Render each component with `component.enhanced(snapshot, url)`. A GET of `url` must answer with that same component |
| 5 | Give each form its own `action="/path"` after `on:submit` when a page holds several components |
| 6 | Answer the client with `component.partial(content, status)` when `component.asked(request, id)` is true, else as before |

```text
// After the same checks, write and fresh read for both.
if component.asked(request, id) => return component.partial(component.enhanced(shown, url), status)
```

| Piece | Behaviour |
| --- | --- |
| `component.enhanced(snapshot, url, messages?)` | `component.content`, marked for the client |
| `component.region(id, revision, url, content, messages?)` | The same marks around markup that is not a snapshot, as in the [issue tracker](../../examples/issues-web/README.md) |
| `component.asked(request, id)` | True when the client asks for this one component. It picks the form of the answer. ⚠️ It proves nothing about the sender |
| `component.partial(content, status)` | 200, 409 or 422 with the one component |
| `component.Messages` | The texts for each outcome. Pass your own to translate them |

### What the user sees

| Case | With the client | Without it |
| --- | --- | --- |
| Loading | The component is marked busy and announced. A second press is ignored until the answer arrives | The browser's own loading |
| Saved | The new state, in place. Focus, selection and unsaved text elsewhere stay | A redirect to the page |
| 409 | The latest state, with the user's text kept. Pressing again tries once more | The page with a message and the latest state |
| 422 | The first field with `aria-invalid="true"` gets the focus. The text stays | The page with the error |
| Other 4xx | A message. Nothing else changes | The error page |
| No answer, 5xx, or an answer the client cannot trust | It reads the current state from `url` once. It never sends the POST again | The browser's error page |

- One change at a time for each component. Others on the page are not held up.
- It drops an answer with an older revision, another or a repeated ID, a script, a frame or an `on…` attribute.
- After an answer that confirms a change, the component dispatches `component:saved` with `{id, action, revision}`.
- An element keeps its identity through `data-key`, `id`, a form's action or a control's name. Give repeated rows a `data-key`. Rows that cannot be told apart are replaced, and their unsaved text is lost.
- The browser handles these forms itself: a `target`, a file input, another encoding, or a component that holds a frame, a script, a style or another component.
- ⚠️ When the write is done but the fresh read fails, answer 503, never a 4xx. `page->refresh` does this for you. The client then reads again instead of reporting a refusal.
- ⚠️ Answer the client directly. It treats a redirect as no answer and reads the component again.
- ⚠️ `script-src 'self'` allows every script on your origin. Never serve users' uploads from it.
- ⚠️ With `kscript/auth`, a page that holds a form must send `auth.referrerPolicy` (`same-origin`) as `Referrer-Policy`, declared under `http.referrerPolicy`. Otherwise the browser posts `Origin: null` and the application answers 403, with or without the client.

Not built: changes shown before the server confirms them, and checking input while the user types.

Check: `python3 -B tests/component_client.py CLI SERVICES`, with `--browser` for Chromium.

## Instances built at run time

`component.instance` takes an ID, server-side state and a list of actions. The library checks the request against that list. It needs no `component Name { … }` block.

### Handle a request

The [full-page example](../../tests/webstack-site.test.kscript) checks the session with [route middleware](../kscript-middleware/README.md) before calling this handler. The [counter model](../../examples/counter-model/src/index.kscript) loads only that owner's counters and declares the actions the owner can use.

```kscript
import "example/counters" as model
import "kscript/component" as component
import "kscript/web" as web

fn counters(ctx: web.Context, session: model.Session): web.Response {
    if not ctx->isReady() { return ctx->error(ctx.status) }
    var page: component.Page = component.open(ctx.request, session->load())
    if page.change != null { page = page->saved(session->save(page.change)) }
    if page.reload { page = page->refresh(session->load()) }
    return page->reply(ctx.request)
}
```

The model's `load` method returns a `component.Snapshot`. Use `component.snapshot(components, token)` for a page or `component.scoped(instance, token, revision)` for a single component. Return `component.unavailable()` on a storage error or `component.unavailable(http.forbidden)` if access has been revoked.

- `component.open` leaves `page.change` empty on GET, HEAD and rejected requests. Only a valid POST produces a `component.Change`. It contains the server's ID, state, action, CSRF token and optional revision alongside validated field values.
- Save atomically with the session, resource, permissions and any revision checked in the write. Return a `component.Write` with `ok` and `affected`. A failed write returns 503. Zero matching rows produce a conflict. A single changed row requires a reload.
- `refresh` accepts fresh state without dispatching the POST again. A scoped success needs the same instance and a higher revision. A scoped write conflict also requests a reload so the app can show the latest state with status 409. After a successful save, a failed or invalid read answers 503 whatever its own status: the change is stored, only the page is missing. After a conflict it keeps its status.
- `reply` renders the current controls on success and a generic error otherwise. A pending write or reload cannot render a stale success. The [component example](examples/counters.kscript) wraps the controls in a document and shows field errors and conflict messages.

The example applications delegate the service to `example/counters` and `kscript/sql` in their manifests. The model's single-cookie lookup serves disposable test sessions. Use your application's authenticated session in production. The [lifecycle tests](../../tests/component-lifecycle.test.kscript) exercise `kscript/component` without any host grants.

### Update one component

The [counter example](examples/counters.kscript) embeds two independently editable counters on the same page. Typing a draft name on the right and clicking the left counter preserves the draft and the parent page. Each counter is a sandboxed same-origin HTML document. The browser replaces just that document after a click. Each frame adds a GET on initial load. Changes from other tabs appear on the next request.

Use `kscript/http` 0.2.1-rc.6 or later. Give each instance a unique [field name](../kscript-web/README.md) and an accessible title. Compose the rendered frames into a trusted HTML template.

~~~~kscript
import "kscript/html" as html
import "kscript/component" as component

export fn dashboard(): string {
    let page = ```html
<main>
  <h1>Counters</h1>
  {{>left}}
  {{>right}}
</main>
```
    let left = component.frame("left", "Tea counter")
    let right = component.frame("right", "Coffee counter")
    return html.compose(page, {}, {left: left, right: right})
}
~~~~

Send both the parent and component documents with `http.respond(request, http.ok, body, "text/html", components: true)`. This allows same-origin frames and form submissions while blocking scripts. Use the actual status for error pages. A link beside each frame opens the same endpoint as a regular page for browsers that block embedded documents.

Map GET and POST to `/live/:id`. To use a different local prefix, pass `base: "/some/path"` to `component.frame` and change the routes to match. Load the instance by authenticated session and route ID. Never choose it from submitted form data.

For direct control over dispatch and rendering, use the lower-level functions.

1. On GET, render `component.fragment(instance, token, revision)` in the component document. Use a server-side CSRF token specific to this session and instance. Keep a nonnegative integer `component.Revision` for this instance.
2. On POST, reload authorized state and call `component.update(ctx.request, instance, token, revision)`. It accepts only the declared actions and bindings for this instance. The hidden action key includes its revision, for example `left.increment.0`. Check `event.input.ok` before writing. A mismatched revision returns 409 with `_request` set to `stale`. Render the latest state with a message so the user can review and retry.
3. Check the session, ID and revision again in the write and increment the revision atomically. If another request won the race, return 409. Reload the instance and render its new controls. Only the application owns persistence and authorization.

Run `python3 -B tests/reactive.py /path/to/kscript /path/to/kscript-services` from the repository root. The test creates disposable SQLite sessions and checks both the locked VM and standalone build.

For real clicks, append `--browser` with Node, Playwright and Chromium installed. The optional driver loads `playwright` from Node's module path. Set `CHROMIUM_EXECUTABLE_PATH` to select a local browser. The test disables JavaScript in the page and checks independent frame navigation, preservation of unsaved inputs, stale forms and the direct link.

### Render a full page with two instances

This independent example separates rendering from event handling. Give each instance a stable ID and the current state for this user. Declare only the actions the user can perform now.

```kscript
import "kscript/component" as component
import "kscript/web" as web

interface ClickCounter { id: string, count: int }
enum CounterAction { increment }

fn counter(state: ClickCounter): component.Instance {
    let button = component.action(CounterAction.increment, "Count is {state.count}")
    return component.instance(state.id, state, [button])
}

fn counters(left: int, right: int): list {
    return [counter({id: "left", count: left}), counter({id: "right", count: right})]
}

export fn page(left: int, right: int, token: string): string {
    return component.render(counters(left, right), token)
}

export fn click(ctx: web.Context, left: int, right: int, token: string): component.Event {
    return component.dispatch(ctx.request, counters(left, right), token)
}
```

On GET, `page(0, 5, token)` renders two buttons. A click on the first posts `_action=left.increment` and `_token`. On POST, reload the user's current counts and call `click`. Check `event.input.ok` before writing. On success, `event.id` is `"left"` and `let state: ClickCounter = event.state` recovers the server record. Increment that user's left counter in storage, reload both values and call `page` again. The buttons now show 1 and 5. A failed event carries the status and errors in `event.input` and leaves the ID, action, state and input values empty.

For an editable label, pass `[component.bind(web.rule("label", maxLength: 64), "Name", label)]` as the third argument to `component.action`. Each binding supplies the visible text input and the rule for that action. Read the validated value from `event.input.values.label`. An action without bindings rejects every extra field.

- Pass the same set of authorized instances to render and dispatch. Each ID must be unique on the page and each action name unique within its instance. Use [web field names](../kscript-web/README.md) for both. The library checks declarations and rejects ambiguous names. Each instance needs at least one action. A page can have up to 128 actions.
- State remains in the application. Only the labels, field values, errors and button text you choose to display reach the page alongside the action key and CSRF token. The library escapes these display strings and never evaluates action names as code.
- Dispatch accepts POST only and applies the same route, origin, CSRF and input checks as `component.submit`. A token can be replayed while valid. Enforce authorization again when writing and use atomic updates for concurrent clicks.
- This is a full-page interaction. The library has no automatic state store or component discovery. The [optional client](#update-in-place-with-the-optional-client) only works with declared components.

### Standalone forms

Put these two helpers in their own module. On GET, call `render` with the current title and session token. On POST, pass the request context and the expected token to `save`. The caller owns the database write.

```kscript
import "kscript/component" as component
import "kscript/web" as web

export fn render(title: string, token: string, error: string = ""): string {
    let field = component.input("title", "Title", title, error)
    return component.inputForm("save", token, [field], "Save")
}

export fn save(ctx: web.Context, token: string): web.Validation {
    return component.submit(ctx.request, "save", token, [web.rule("title", maxLength: 80)])
}
```

`component.inputForm` posts to the current page. The action name is a fixed identifier, never a URL or executable expression. Labels, values, field errors and submit text are HTML-escaped. Use up to 126 unique text fields and 65,536 characters of display data. The [web input limits](../kscript-web/README.md) apply to the encoded submission including both hidden fields.

`component.submit` checks the route, method, browser fetch context when present, action name and CSRF token, then validates the remaining fields. Perform a write only when `result.ok` is true. Render the updated state or use `result.errors` to show errors beside each input. Requests can be replayed while a token is valid. For one-time actions, consume a token or enforce an idempotency key in the same transaction as the write.

### Run the example

The [integration example](../../tests/webstack-site.test.kscript) serves two counters per session at `/counters` and a separate title form at `/notes/7`. The [test harness](../../tests/webstack.py) creates two disposable sessions, gives each a separate cookie and CSRF token, and uses [SQL](../kscript-sql/README.md) for the counters.

Run `python3 -B tests/webstack.py /path/to/kscript /path/to/kscript-services` to exercise the locked VM and standalone build.

## Moving from kscript/live

`kscript/live` is now part of this package.

| Was | Now |
| --- | --- |
| `import "kscript/live" as live` | `import "kscript/component" as component` |
| `live.field`, `live.form` | `component.input`, `component.inputForm` |
| `live.component`, `live.Component` | `component.instance`, `component.Instance` |
| `live(…) { on(…) }`, `live.Input`, `live.Live` | Removed. Use `open`, `saved`, `refresh` and `reply`, and branch on `page.change.action` |
| Other names | Unchanged |

⚠️ The removed block also turned a handler's error into a status. Now:

- Outside a `routes` block, catch `Forbidden`, `NotFound`, `Validation` and `Conflict` yourself and answer with `ctx->error(status)`. An uncaught error sends no response.
- Call `saved` only for an action you handled. Leave any other change pending, so `reply` answers 500.

Rendered markup is unchanged, including the `live-` prefix on section and frame names and the default `/live` frame path.
