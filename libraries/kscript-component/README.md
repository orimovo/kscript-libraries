# kscript/component

A piece of a page with typed state, and the actions a page may call on it. Import it as `component`, next to `kscript/view`.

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

## What the application still does

Sign-in, the CSRF and origin check, loading the state from its own store, permission, the revision check and the write. Never build the state from the request.

A field cannot be `view.Html` yet. Pass such content to the page's view instead.

Form values are text. An action parameter can be `string`, a refinement of it or a native text type. Convert the input first for an `int`.

The [issue tracker](../../examples/issues-web/README.md) runs one set of HTTP tests against a hand-written form and a component.
