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

Use `html.compose(template, values, components)` for an author-controlled document with literal links, images, and nested components. A text slot `{{key}}` escapes one value. A double-quoted attribute such as `href="{{@link}}"` accepts a complete value. For form fields, `minlength="{{@min}}"` and `maxlength="{{@max}}"` accept decimal strings from 0 through 2147483647. Apply the same rules on the server. URLs can be relative or use HTTPS. The renderer rejects protocol-relative URLs, event attributes, and missing keys. A child slot `{{>body}}` inserts previously rendered HTML without escaping it again.

~~~~kscript
import "kscript/html" as html

let body = html.render('<p>{name}</p>', {name: "A & B"})
let page = '<main><a href="{{@url}}">{{title}}</a>{{>body}}</main>'
echo html.compose(page, {url: "/docs/", title: "Read more"}, {body: body})
~~~~

Only use audited templates and trusted rendered fragments. Never pass raw user data as a template or child component. Keep slots out of scripts, styles, comments and embedded languages. This function does not sanitise arbitrary HTML. Prefer `render` for ordinary text-only components.
