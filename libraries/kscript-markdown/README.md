# kscript/markdown

Render a note as an HTML fragment. Declare `"kscript/markdown": {"path": "kscript-markdown"}`, `"kscript/view": {"path": "kscript-view"}` and `"kscript/html": {"path": "kscript-html"}` under the application's `dependencies` after copying this folder, [kscript/view](../kscript-view/README.md) and [kscript/html](../kscript-html/README.md) into the project.

```kscript
import "kscript/markdown" as md

let note = md.render("# Today\n- Read [the guide](/guide)\n- **Send** notes")
echo note
```

Save as `main.kscript`, run `kscript lock main.kscript`, review the graph and run `kscript run main.kscript --locked`. An imported alias also handles a matching fenced docblock, as shown in the [application checks](../../tests/content.test.kscript). Both paths run without host grants.

## Functions

| Function | Gives |
| --- | --- |
| `md.html(text, headingIds, ownHosts, tableClass)` | `view.Html`, for a slot of a view. No `unsafeRaw` needed |
| `md.sections(text)` | The top-level headings as `{level, id, text}`, with the anchors `headingIds: true` writes. `text` is plain |
| `md.render(text, headingIds)` | The same markup as a `string` |

| Option | Effect |
| --- | --- |
| `headingIds: true` | Each top-level heading gets an `id` |
| `ownHosts: ["example.org"]` | Links to any other host get `rel="noopener"` |
| `tableClass: "wide"` | Each table sits in `<div class="wide">` |

Every tag is written in a typed view, so the compiler escapes each value and `kscript/view` checks each URL again.

## Rendering rules

* Each ordinary nonblank line becomes a paragraph. One to six leading hashes followed by a space start a heading. `- ` lines form a list. A blank line between two items, or between two blocks of one, makes it loose: each item's text becomes a paragraph. Lines indented two spaces belong to the item above them: a nested list or a further paragraph, up to six levels. A `> ` line gives a block quote with one paragraph.
* `render(source, headingIds: true)` gives each top-level heading an `id`: lower case, spaces as hyphens, punctuation removed, letters of every script kept, repeats numbered `-1`, `-2`. `## Title {#id}` sets it: a letter, then up to 63 letters, digits, `-` and `_`. Anything else in the braces stays text. A written anchor is never given to another heading. Ids come from the text, so leave this off for untrusted input on a page where an id could collide with your own.
* A table is a `|` header row, then a `|---|` row with one mark per column, then `|` rows. Up to 16 columns; a wider header stays text. Write `\\|` for a pipe inside a cell. Alignment colons are accepted and ignored, extra cells are dropped and short rows are not padded.
* Use paired asterisks for emphasis, double asterisks for bold and single backticks for inline code. Emphasis may hold links and code, and a link label may hold emphasis. A marker between two spaces is text. A bare mail address becomes a `mailto:` link when it stands alone: between spaces, brackets, quotes, punctuation or Chinese, Japanese and Korean text. Anything else beside it, such as `o'` in `o'brien@…`, could be a part of the address, so it stays text. Destinations accept site paths starting with a single slash, fragments in any script, `mailto:` addresses without a query and simple HTTPS URLs, each up to 1,024 characters. A fragment outside plain ASCII is percent-encoded, which browsers decode. Whitespace, quotes, backslashes, percent escapes and user information are excluded. Unsupported links stay text. Check allowed domains separately when needed.
* Three backticks at the start of a line open a code block. A line of three backticks closes it. Otherwise the block continues to the end. The `kscript` fence highlights selected space-delimited keywords using `span.keyword`, including words in quoted text. Other language labels are ignored.
* The renderer escapes input once, including raw HTML and existing entities. Only insert its output into an HTML body where block elements are allowed. It is unsuitable for attributes, scripts, styles or URL construction.
* This subset omits ordered lists, general delimiter nesting, images and arbitrary HTML. Input over 65,536 Unicode characters, 10,000 lines or 9,999 characters in one line, or containing NUL, fails with `MarkdownError`.

Run `python3 -B tests/portable.py /path/to/kscript` at the repository root for locked VM and standalone checks.
