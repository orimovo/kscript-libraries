# kscript/markdown

Render a note as an HTML fragment. Declare both `"kscript/markdown": {"path": "kscript-markdown"}` and `"kscript/html": {"path": "kscript-html"}` under the application's `dependencies` after copying this folder and [kscript/html](../kscript-html/README.md) into the project.

```kscript
import "kscript/markdown" as md

let note = md.render("# Today\n- Read [the guide](/guide)\n- **Send** notes")
echo note
```

Save as `main.kscript`, run `kscript lock main.kscript`, review the graph and run `kscript run main.kscript --locked`. An imported alias also handles a matching fenced docblock, as shown in the [application checks](../../tests/content.test.kscript). Both paths run without host grants.

## Rendering rules

* Each ordinary nonblank line becomes a paragraph. One to six leading hashes followed by a space start a heading. Consecutive `- ` lines form a list. Lines indented two spaces belong to the item above them: a nested list or a further paragraph, up to six levels. A `> ` line gives a single block quote.
* `render(source, headingIds: true)` gives each top-level heading an `id`: lower case, spaces as hyphens, punctuation removed, letters of every script kept, repeats numbered `-1`, `-2`. Ids come from the text, so leave this off for untrusted input on a page where an id could collide with your own.
* A table is a `|` header row, then a `|---|` row with one mark per column, then `|` rows. Up to 16 columns; a wider header stays text. Write `\\|` for a pipe inside a cell. Alignment colons are accepted and ignored, extra cells are dropped and short rows are not padded.
* Use paired asterisks for emphasis, double asterisks for bold and single backticks for inline code. Links have plain labels. Destinations accept site paths starting with a single slash, fragments in any script, `mailto:` addresses without a query and simple HTTPS URLs, each up to 1,024 characters. Whitespace, quotes, backslashes, percent escapes and user information are excluded. Unsupported links stay text. Check allowed domains separately when needed.
* Three backticks at the start of a line open a code block. A line of three backticks closes it. Otherwise the block continues to the end. The `kscript` fence highlights selected space-delimited keywords using `span.keyword`, including words in quoted text. Other language labels are ignored.
* The renderer escapes input once, including raw HTML and existing entities. Only insert its output into an HTML body where block elements are allowed. It is unsuitable for attributes, scripts, styles or URL construction.
* This subset omits ordered lists, general delimiter nesting, images and arbitrary HTML. Input over 65,536 Unicode characters, 10,000 lines or 9,999 characters in one line, or containing NUL, fails with `MarkdownError`.

Run `python3 -B tests/portable.py /path/to/kscript` at the repository root for locked VM and standalone checks.
