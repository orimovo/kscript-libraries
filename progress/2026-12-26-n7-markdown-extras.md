# N7: Markdown extras (A25)

| Rows | Change | Test |
| --- | --- | --- |
| 12-030, 12-076 | `markdown.html` and `render` with `extras: true`; `document` `->markdown(extras: true)` | `tests/markdown-extras.test.kscript`, `tests/documents-extras.test.kscript` |

- Read: dashes, entities, `==mark==`, `H~2~O`, `x^2^`, definition lists, `[^1]`, abbreviations, `> [!NOTE]`, `::: box`, `{.class}` (class names only), lettered lists, figures.
- Not read: grid tables (pipe tables), video players. A view takes no address for `<video src>`, so that needs the compiler.
- Without `extras` the output is as before.
- Parser change: a security read comes. Entities never give control, surrogate or private use characters.
- `markdown` 0.1.0-rc.12, `document` 0.4.2.

Checked on macOS with a KScript of main f6f2017e: `tests/portable.py`, the new test files and the two README examples.
