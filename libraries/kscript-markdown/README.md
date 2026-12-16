# kscript/markdown

Render a note as an HTML fragment. Declare both `"kscript/markdown": {"path": "kscript-markdown"}` and `"kscript/html": {"path": "kscript-html"}` under the application's `dependencies` after copying this folder and [kscript/html](../kscript-html/README.md) into the project.

```kscript
import "kscript/markdown" as md

let note = md.render("# Today\n- Read [the guide](/guide)\n- **Send** notes")
assert(note == '<h1>Today</h1><ul><li>Read <a href="/guide">the guide</a></li><li><strong>Send</strong> notes</li></ul>')
echo note
```

Save as `main.kscript`, run `kscript lock main.kscript`, review the graph and run `kscript run main.kscript --locked`. An imported alias also handles a matching fenced docblock, as shown in the [application checks](../../tests/content.kscript). Both paths run without host grants.

## Rendering rules

* Each ordinary nonblank line becomes a paragraph. One to six leading hashes followed by a space start a heading. Consecutive `- ` lines form a list. A `> ` line gives a single block quote.
* Use paired asterisks for emphasis, double asterisks for bold and single backticks for inline code. Links have plain labels. Destinations accept site paths starting with a single slash, fragments and simple HTTPS URLs up to 1,024 characters. Whitespace, quotes, backslashes, percent escapes and user information are excluded. Unsupported links stay text. Check allowed domains separately when needed.
* Three backticks at the start of a line open a code block. A line of three backticks closes it. Otherwise the block continues to the end. The `kscript` fence highlights selected space-delimited keywords using `span.keyword`, including words in quoted text. Other language labels are ignored.
* The renderer escapes input once, including raw HTML and existing entities. Only insert its output into an HTML body where block elements are allowed. It is unsuitable for attributes, scripts, styles or URL construction.
* This subset omits nested block structures, general delimiter nesting, images, tables and arbitrary HTML. Input over 8,192 Unicode characters or containing NUL fails with `KS_ASSERT`.

Run `python3 -B tests/portable.py /path/to/kscript` at the repository root for locked VM and standalone checks.
