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
| `view.control(name)` | The `name` and `value` attributes that `view.declare` writes for `on={close}` |
| `view.attributes(map)` | The attributes of a map, escaped, for the [component library](../kscript-component/README.md). `true` writes the name alone, and `false` or `null` nothing |
| `view.escapeValue`, `escapeUrl`, `escapePath`, `escapeCss`, `escapeAsset` | What the compiler calls for slots. They return `string` |
| `view.openUrl`, `tryCss` | The same for a slot, but null for a refused value. The page is drawn without that attribute or declaration, and a warning is logged |

| Escaper | Accepts, and throws for anything else |
|---|---|
| `escapeCss` | One colour, word or number, or CSS gradients of those with `rgb`, `rgba`, `hsl` and `hsla` colours, up to 1,024 characters |
| `escapeAsset` | One file name of letters, digits, `-`, `_` and `.`, for `/assets/{name}.js`. No folder, `..` or `%` |

A [component](../kscript-component/README.md)'s view is `Html` too, with a compiler newer than 0.10.0. `view.View` (`{source, refs, values}`), `declare` and `render` remain for older ones.

This needs a compiler with F24 view declarations. Run `python3 -B tests/view_render.py "$(command -v kscript)"` to check the locked VM and standalone.

## The document of a page

`<k:page value>` writes the doctype, `<html>`, the head and `<body>` from one `view.Page`. It needs a compiler newer than 0.14.0. The rules of the tag are in the [language reference](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#the-document-of-a-page).

````text
view Site(title: string, theme: string?, content: view.Html) {
    let full = "{title} · Books"
    ```html
    <k:page view.Page(title: full, lang: "en", url: "https://e.org/", styles: ["/assets/app.css"])>
      <head><link rel="stylesheet" href="https://e.org/badge.css"></head>
      <body class={theme}><main>{content}</main></body>
    </k:page>
    ```
}
````

| Field of `view.Page` | Writes |
|---|---|
| always | Doctype, charset, viewport, `og:type` from `type`, `twitter:card` from `card` |
| `title`, `lang` (required) | `<title>` and `og:title`, `<html lang>` |
| `description` | The description and `og:description` |
| `url`, `image` | The canonical link and `og:url`, `og:image` |
| `alternates: [view.Alternate(lang: "fr", url: "…", og: "fr_FR")]` | `hreflang` links. The one whose `url` is the page's gives `og:locale`, the others `og:locale:alternate` |
| `xDefault` | The `x-default` link |
| `light`, `dark` | A `theme-color` for each and `color-scheme` |
| `icon`, `touchIcon`, `manifest` | Icons and the web app manifest |
| `styles`, `scripts` | Stylesheets, then module scripts after the author's own head tags |
| `viewportCover` | `viewport-fit=cover` |

An empty field writes nothing. The page's own `<head>` takes tags only, no text and no `{html}` slot. Values are checked as slots are: text with `escapeValue`, addresses with `escapeUrl` (`http`, `https` or relative) and each part of `styles`, `scripts` and `manifest` with `escapeAsset`. Those three start with `/` and take no `?`. An unsafe value throws `ViewError`.

`view.page(page, head, body)` is what the compiler calls. [`tests/view_page.py`](../../tests/view_page.py) covers hostile values on the VM and standalone.

## Serve a view

A handler returns the `Html` (or a `View`). When the program holds this library, the compiler renders a `View` and `kscript/routes` sends it as `text/html` through its `handleHtml` hook (a routes app never imports `kscript/view`). [`tests/fixtures/routes/views.test.kscript`](../../tests/fixtures/routes/views.test.kscript) runs it on the locked VM and standalone from `kscript-routes/tests/plans.py`.

````kscript
fn page(): view.Html => BookPage({id: 7, title: "Tea & Toast"})
````

## What the library does not decide

| Concern | Rule |
| --- | --- |
| A hand-built `View` | `View` is a plain record. One built by hand renders as written, script included. Build views only with `declare` or a `view` declaration. |
| Client template engines | `{` is escaped for this library's own slots only. Do not mount a client-side template engine over a view. |
Only a result typed exactly as a view library's `declare` result takes this path; a `string`, `any` or `map` never does. A `View` handler needs `handleHtml` (otherwise `KS_TYPE`), so a view is never sent as JSON. `web.Response` with `view.render` stays as the explicit form.
