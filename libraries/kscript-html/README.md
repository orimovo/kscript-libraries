# Render a typed component

Keep a component in a normal KScript source file under `_components/`. Import it by its relative path and pass the public function a typed value. The [hello card](../_components/hello-card.kscript) uses this pattern.

~~~~kscript
import "kscript/html" as html

export fn render(name: string): string {
    let card = ```html
<article class="hello-card">
  <h1>Hello, {name}!</h1>
</article>
```
    return html.render(card, {name: name})
}
~~~~

The fenced block is a literal string. Write it in the component source and keep untrusted data in the values map. `html.render(template, values)` looks up each slot by its exact key, escapes its text and inserts it once. A name of `<Sam> & {name}` produces `&lt;Sam&gt; &amp; {name}`. Braces in a supplied value stay literal. `html.escape(text)` performs the same escaping for a single text value.

Slots belong in text between tags. The [renderer](src/index.kscript) supports a small set of ordinary lowercase HTML elements. Static attributes can use `class`, `id`, `lang`, `charset` and `role`, each preceded by a space with a double-quoted value. It rejects missing slots, unmatched braces, placeholders in markup, script and style elements, and unsupported tags. It does not evaluate expressions or validate arbitrary user-provided templates.

The [home page](../_components/home.kscript) combines the card's rendered result with a static document. When composing components this way, keep all file and request values inside escaped text slots.

## Compose a document

Use `html.compose(template, values, components)` for an author-controlled document with links, images and nested components. A text slot `{{key}}` escapes one value. A double-quoted attribute such as `href="{{@url}}"` accepts a complete value. A child slot `{{>body}}` inserts previously rendered HTML without escaping it again.

~~~~kscript
import "kscript/html" as html

interface Guide { title: string, url: string, summary: string }

fn preview(guide: Guide): string {
    let body = html.render('<p>{summary}</p>', guide)
    let page = '<main><a href="{{@url}}">{{title}}</a>{{>body}}</main>'
    return html.compose(page, guide, {body: body})
}

let page = preview({url: "/docs/", title: "Read more", summary: "A & B"})
assert(page->contains("<p>A &amp; B</p>"))
echo page
~~~~

Save this second example as `main.kscript` in a project with `kscript/html`. Run `kscript lock main.kscript` and `kscript run main.kscript --locked`. The paragraph contains one escaped ampersand.

Only use audited templates and trusted rendered fragments. Never pass raw user data as a template or child component. Prefer `render` for ordinary text-only components.

* Write attribute assignments as `name="value"` with double quotes. The parser rejects ambiguous markup such as a literal `>` inside a quoted value. Write `&gt;` instead.
* Use relative or HTTPS URLs in `a` and `area` links or `img` sources. Protocol-relative URLs, credentials in HTTPS URLs and URLs longer than 8,192 characters are rejected. Use root-relative paths for `link` assets. A canonical URL can use HTTPS in `<link rel="canonical" href="{{@url}}">`.
* For `input` and `textarea`, `minlength="{{@min}}"` and `maxlength="{{@max}}"` accept decimal strings from 0 through 2147483647. Apply the same rules on the server. Dynamic `value` attributes are available on `input`, `button` and `option`.
* Keep scripts, styles, comments, frames, SVG and MathML literal. Slots in those contexts, including script sources, event handlers and style attributes, fail an assertion. Only escaped text slots are allowed inside titles and textareas.

Both renderers accept up to 65,536 template characters, 1,024 tags and 256 slots. Each tag can contain up to 1,024 characters in `render` or 8,192 characters and 64 double-quoted values in `compose`. Limits apply before substitution. The VM also bounds the final string size.
