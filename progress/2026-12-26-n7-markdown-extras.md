# N7: Markdown extras (A25)

| Rows | Change | Test |
| --- | --- | --- |
| 12-030, 12-076 | `markdown.html` and `render` with `extras: true`; `document` `->markdown(extras: true)` | `tests/markdown-extras.test.kscript`, `tests/documents-extras.test.kscript` |

- Read: dashes, entities, `==mark==`, `H~2~O`, `x^2^`, definition lists, `[^1]`, abbreviations, `> [!NOTE]`, `::: box`, `{.class}` (class names only, each written as `md-class`), lettered lists, figures.
- Not read: grid tables (pipe tables), video players. A view takes no address for `<video src>`, so that needs the compiler.
- Without `extras` the output is as before.
- Parser change: a security read comes. Entities never give control, surrogate or private use characters.
- `markdown` 0.1.0-rc.12, `document` 0.4.2.

## Review repairs

| Finding | Repair | Test in `tests/markdown-extras-limits.test.kscript` |
| --- | --- | --- |
| Words of footnotes escaped the limits for abbreviations, links and emphasis | Counted at each use before anything is drawn; `blocks` reads each footnote once | `testAbbreviations…`, `testLinkDefinitions…`, `testEmphasis…`, `testFootnoteWords…` |
| An entity could make an abbreviation that was not counted | Abbreviations are found before entities are read | `testEntities…` |
| 100 abbreviations used up the steps of a run | One pattern finds them all | `testManyAbbreviations…` |
| A text could take any class of the site | `md-` before every class from the text | `testClasses…` |
| A `\|` in a table cell was counted as written and drawn as `|` | The counts read a table as it is drawn | `testAn…BehindAnEscapedBar…`, `testAFootnoteBehind…` |
| Long abbreviation names gave the engine's own error | `MarkdownError` | `testAbbreviationsTooMany…` |
| Figures and heading anchors were not counted | One limit on what `extras` add. A text without `extras` has the limits it had | `testFigureDescriptions…`, `testHeadingAnchors…`, `testAnchors…`, `testALongTable…`, `testATextWithoutExtras…` |
| An estimate of the page was beaten: rows without a pipe, `%` codes after a space, tags | No estimate. Every `extras` page is measured: one over 1,000,000 bytes is refused also when nothing was added (`extras` can turn code into links) | `testRowsWithoutAPipe…`, `testAddresses…`, `testABox…`, `testTags…`, `testAPageThatExtrasChange…` |

The footnote line of `tests/documents-limits.test.kscript` went past the step limit on this branch (`tests/documents.py` failed, as did `documents-extras`, which ran no test). The marks of `more` are now looked up once, and both pass.

A 251 kB article with every extra is drawn (296 kB page), within the steps of a request. The limit tests need KScript 0.18.0.

Checked on macOS with KScript of main 16fc5a46: `tests/portable.py`, `tests/documents.py`, the new test files.
