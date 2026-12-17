# kscript/view

Import this library as `view` to declare typed HTML views. The compiler checks every `{slot}`, so a typo is an error at the markup, never silent text.

````kscript
import "kscript/view" as view

interface Book { id: int, title: string }

view BookPage(book: Book) {
    ```html
    <h1 class="book-{book.id}">{book.title}</h1>
    ```
}

echo view.render(BookPage({id: 7, title: "Tea & Toast"}))
````

| Written | Meaning |
|---|---|
| `view Name(book: Book) { … }` | A function `Name(book: Book): view.View`. A name starts with a capital letter |
| `{book}`, `{book.title}` | A slot: a parameter or a field of it. An unknown name is `KS_NAME`, an unknown field `KS_FIELD`, both at the markup |
| `\{` | A literal `{` |
| `on={…}` in a `view` declaration, a slot in `href`, `src`, `style` or an event attribute | `KS_VIEW`. A view has no handlers or URL sinks |
| `on={method}` in a component's view | The library renders `name="_action" value="method"` for a submit button inside the author's `<form method="post">`. The method must be a plain camelCase name, and `on=` must open it, or `render` throws |
| `view.render(page)` | The markup with each slot escaped for HTML text or a quoted attribute, trimmed |

A value is shown as text. A list or a record in a slot is an error, and `null` is empty. `render` never trusts a value, so escaping is not the caller's job.

`view.View` is `{source, refs, values}`: the markup, the checked references (`name`, `path`, `start`, `end` in characters, `kind`, `attribute`) and the arguments. Another library can render it differently. The compiler only needs `declare(source, refs, values)`.

This needs a compiler with F24 view declarations. Run `python3 -B tests/view_render.py "$(command -v kscript)"` to check the locked VM and standalone.

## Serve a view

A handler returns the `View` itself. When the program holds this library, the compiler renders the result and `kscript/routes` sends it as `text/html` through its `handleHtml` hook (a routes app never imports `kscript/view`). [`tests/fixtures/routes/views.test.kscript`](../../tests/fixtures/routes/views.test.kscript) runs it on the locked VM and standalone from `kscript-routes/tests/plans.py`.

````kscript
fn page(): view.View => BookPage({id: 7, title: "Tea & Toast"})
````

A `handleView` result hook in `kscript/routes` is not shipped: it would make every routes application declare `kscript/view`.

## What the library does not decide

| Concern | Rule |
| --- | --- |
| A hand-built `View` | `View` is a plain record. One built by hand renders as written, script included. Build views only with `declare` or a `view` declaration. |
| Handler names | `on={m}` renders `name="_action" value="m"`. A `name` or `value` slot can also produce that pair, so the server must dispatch only methods the view references, never any posted name. |
| Client template engines | `{` is escaped for this library's own slots only. Do not mount a client-side template engine over a view. |
Only a result typed exactly as a view library's `declare` result takes this path; a `string`, `any` or `map` never does. A `View` handler needs `handleHtml` (otherwise `KS_TYPE`), so a view is never sent as JSON. `web.Response` with `view.render` stays as the explicit form.
