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

echo BookPage({id: 7, title: "Tea & Toast"})
````

A `view` declaration returns `view.Html`, markup that is safe to nest. It needs a compiler with sealed types. The syntax (slots, `{if}`, `{for}`, `{match}`, `{let}`, `{layout}`) is in the language reference.

⚠️ Changed: `view` declarations no longer return `view.View`. Replace `view.render(Page())` with `Page()`.

| Function | Result |
|---|---|
| `view.inline(text)` | `Html`. Only `<b>`, `<i>`, `<em>`, `<strong>`, `<code>` and `<br>` without attributes stay markup |
| `view.format(template, values)` | `inline(template)` with `{name}` filled by escaped values |
| `view.unsafeRaw(text)` | `Html`, unescaped. Application code only (`KS_GRANT` in a library) |
| `view.control(name)` | What the compiler calls for `on={close}` on a component's button. It returns the `name` and `value` attributes |
| `view.escapeValue`, `escapeUrl`, `escapePath`, `escapeCss`, `escapeAsset` | What the compiler calls for slots. They return `string` |

| Escaper | Accepts, and throws for anything else |
|---|---|
| `escapeCss` | One colour, word or number, or CSS gradients of those with `rgb`, `rgba`, `hsl` and `hsla` colours, up to 1,024 characters |
| `escapeAsset` | One file name of letters, digits, `-`, `_` and `.`, for `/assets/{name}.js`. No folder, `..` or `%` |

A [component](../kscript-component/README.md)'s view is `Html` too, with a compiler newer than 0.10.0. `view.View` (`{source, refs, values}`), `declare` and `render` remain for older ones.

This needs a compiler with F24 view declarations. Run `python3 -B tests/view_render.py "$(command -v kscript)"` to check the locked VM and standalone.

## Serve a view

A handler returns the `Html` (or a `View`). When the program holds this library, the compiler renders a `View` and `kscript/routes` sends it as `text/html` through its `handleHtml` hook (a routes app never imports `kscript/view`). [`tests/fixtures/routes/views.test.kscript`](../../tests/fixtures/routes/views.test.kscript) runs it on the locked VM and standalone from `kscript-routes/tests/plans.py`.

````kscript
fn page(): view.Html => BookPage({id: 7, title: "Tea & Toast"})
````

## What the library does not decide

| Concern | Rule |
| --- | --- |
| A hand-built `View` | `View` is a plain record. One built by hand renders as written, script included. Build views only with `declare` or a `view` declaration. |
| Handler names | `on={m}` renders `name="_action" value="m"`. A `name` or `value` slot can also produce that pair, so bind the posted name to the component's `Action` enum, which holds only declared actions, and never dispatch any other posted name. |
| Client template engines | `{` is escaped for this library's own slots only. Do not mount a client-side template engine over a view. |
Only a result typed exactly as a view library's `declare` result takes this path; a `string`, `any` or `map` never does. A `View` handler needs `handleHtml` (otherwise `KS_TYPE`), so a view is never sent as JSON. `web.Response` with `view.render` stays as the explicit form.
