# kscript/style

Compile a small, author-controlled stylesheet with named values. Copy this directory into a project and add `"kscript/style": {"path": "kscript-style"}` under `dependencies` in `kscript.json`.

```kscript
import "kscript/style" as style

let theme = {ink: "#164054", gap: style.rem(24)}
let sheet = style.compile('.card { color: $ink; padding: $gap 8px; }', theme)
assert(sheet.error == null)
assert(sheet.css == '.card { color: #164054; padding: 1.5rem 8px; }')
echo sheet.css
```

Save as `main.kscript`, run `kscript lock main.kscript`, then `kscript run main.kscript --locked`. The compiler operates on data without file or network access. Supply the stylesheet yourself. Use value slots for external data, with application-specific choices for acceptable colours and sizes. A valid stylesheet can still hide controls or change layout.

* `compile(source, variables)` returns `Sheet` with either CSS and a null error or an empty string and an error of `limit`, `rule`, `selector`, `property`, `variable` or `value`. It checks every supplied variable, including unused ones. A missing slot produces a value error. Compilation never returns partial CSS.
* Use element, class or ID selectors with optional `:hover`, `:focus`, `:active` or `:disabled`. Separate descendants with spaces and groups with commas. Identifiers start with an ASCII letter and accept letters, digits, dashes and underscores up to 64 characters.
* Each declaration accepts one to four tokens separated by whitespace. A token may be a keyword, a hex colour of 3, 4, 6 or 8 digits, a number or a dimension in `px`, `rem`, `em`, `%`, `vh`, `vw`, `fr`, `ms` or `s`. A `$name` slot replaces one token with a string. `rem(pixels)` converts 0–65,535 whole pixels using a 16px base.
* Allow up to 8,192 source characters, 64 variables, 64 rules, 8 selectors per group, 8 descendants per selector and 32 declarations per rule. The compiler validates syntax within its subset. It does not check browser support or property-specific semantics. Functions, URLs, comments, at-rules, Sass and script evaluation are excluded.

Run `python3 -B tests/portable.py /path/to/kscript` from the repository root to check both runtimes, including injection attempts.
