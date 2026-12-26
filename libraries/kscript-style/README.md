# kscript/style

Compile a small, author-controlled stylesheet with named values. Copy this directory into a project and add `"kscript/style": {"path": "kscript-style"}` under `dependencies` in `kscript.json`.

```kscript
import "kscript/style" as style

let theme = {ink: "#164054", gap: style.rem(24)}
let sheet = style.compile('.card { color: $ink; padding: $gap 8px; }', theme)
if sheet.error != null => throw Style "Could not compile the card styles"
echo sheet.css
```

Save as `main.kscript`, run `kscript lock main.kscript`, then `kscript run main.kscript --locked`. The compiler operates on data without file or network access. Supply the stylesheet yourself. Use value slots for external data, with application-specific choices for acceptable colours and sizes. A valid stylesheet can still hide controls or change layout.

* `compile(source, variables)` returns `Sheet` with either CSS and a null error or an empty string and an error of `limit`, `rule`, `selector`, `property`, `variable` or `value`. It checks every supplied variable, including unused ones. A missing slot produces a value error. Compilation never returns partial CSS.
* Use element, class or ID selectors with optional `:hover`, `:focus`, `:active` or `:disabled`. Separate descendants with spaces and groups with commas. Identifiers start with an ASCII letter and accept letters, digits, dashes and underscores up to 64 characters.
* Each declaration accepts one to four tokens separated by whitespace. A token may be a keyword, a hex colour of 3, 4, 6 or 8 digits, a number or a dimension in `px`, `rem`, `em`, `%`, `vh`, `vw`, `fr`, `ms` or `s`. A `$name` slot replaces one token with a string. `rem(pixels)` converts 0–65,535 whole pixels using a 16px base.
* Allow up to 8,192 source characters, 64 variables, 64 rules, 8 selectors per group, 8 descendants per selector and 32 declarations per rule. The compiler validates syntax within its subset. It does not check browser support or property-specific semantics. Functions, URLs, comments, at-rules, Sass and script evaluation are excluded.

## A stylesheet with loops, choices and theme data

`kscript css` files have no loops or conditions. Write such a sheet as a script: `rule` writes one checked CSS rule, and `properties` turns theme data into custom properties. Save the data as `data/theme.json`:

```json
{"color": {"primary": "#3355ff", "ink": "#222"}}
```

```kscript
import "kscript/style" as style
import "kscript/io" as io
import "kscript/routes" as routes
import "kscript/web" as web

fn sheet(): web.Response {
    let theme = io.readText("theme.json")->parseJson()
    var css = style.rule(":root", style.properties(theme))
    for step in [1, 2, 3] {
        css += style.rule(".gap-{step}", {gap: style.rem(step * 8)})
    }
    let wide = true
    css += style.rule("main", {"max-width": wide ? "70rem" : "40rem"}, minWidth: 800)
    return routes.text(css, type: "text/css")
}

routes {
    get("/theme.css", sheet)
}
```

With `"listen": true` for `kscript/routes` in `kscript.json`, run `kscript lock main.kscript`, then `kscript serve main.kscript --read data --locked`. `/theme.css` holds the sheet.

| You want | Write |
| --- | --- |
| A rule inside `@media (min-width: …)` | `minWidth: 800` |
| `--color-primary` from `{color: {primary: …}}` | `style.rule(":root", style.properties(theme))` |
| Answer the text of `kscript make css` | `routes.text(site.stylesheet(), type: "text/css")` |
| A file instead of a route | `io.writeText("theme.css", css)` with `--write` |

`rule` checks its selector, names and values as `compile` does, and throws `StyleError` with a `reason`. It also takes `:root` and names such as `--gap`. A value is text or a number, so `var()`, `calc()` and lists of fonts stay in a stylesheet file. Declarations are written in the order of their names, which puts a shorthand before its longhand: set a later override in a second rule.

Run `python3 -B tests/portable.py /path/to/kscript` from the repository root to check both runtimes, including injection attempts.
