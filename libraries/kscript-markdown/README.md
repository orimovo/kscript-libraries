# kscript/markdown

Render a note as an HTML fragment. Declare `"kscript/markdown": {"path": "kscript-markdown"}`, `"kscript/view": {"path": "kscript-view"}`, `"kscript/html": {"path": "kscript-html"}`, `"kscript/convert": {"path": "kscript-convert"}` and `"kscript/csv": {"path": "kscript-csv"}` under the application's `dependencies` after copying this folder, [kscript/view](../kscript-view/README.md), [kscript/html](../kscript-html/README.md), [kscript/convert](../kscript-convert/README.md) and [kscript/csv](../kscript-csv/README.md) into the project.

```kscript
import "kscript/markdown" as md

let note = md.render("# Today\n\n1. Read [the guide](/guide)\n2. **Send** notes\n   - [x] to Sam")
echo note
```

Save as `main.kscript`, run `kscript lock main.kscript`, review the graph and run `kscript run main.kscript --locked`. An imported alias also handles a matching fenced docblock, as shown in the [application checks](../../tests/content.test.kscript). Both paths run without host grants.

## Functions

| Function | Gives |
| --- | --- |
| `md.html(text, headingIds, ownHosts, tableClass, math, most, anyLinks, extras)` | `view.Html`, for a slot of a view. No `unsafeRaw` needed |
| `md.page(text, values, …)` | A [page with front matter](#pages-with-front-matter): `{meta, title, html}` |
| `md.sections(text, math, most, extras)` | The top-level headings as `{level, id, text}`, with the anchors `headingIds: true` writes. `text` is plain |
| `md.render(text, headingIds, most, anyLinks, keepHtml, extras)` | The same markup as a `string` |
| `md.escape(text)` | Markdown that shows the text as typed, line by line. Use it for what a person typed inside Markdown of your own |
| `md.highlight(code, language)` | Source code as markup with [coloured parts](#source-code) |
| `md.blocks(text, anyAddress, extras, more)` | The text as values, for a program that draws it itself: `list<Block>`. `more` reads the [extras](#extras) |

| Option | Effect |
| --- | --- |
| `headingIds: true` | Each top-level heading gets an `id` |
| `ownHosts: ["example.org"]` | Links to any other host get `rel="noopener"` |
| `tableClass: "wide"` | Each table sits in `<div class="wide">` |
| `math: true` | Formulas are [marked up for a maths script](#maths) |
| `most: 200000` | Takes a longer text of your own, up to 262,144 characters |
| `anyLinks: true` | Also links `http://`, `tel:` and [files beside the page](#addresses) |
| `keepHtml: true` | `render` only: the [HTML in your own text](#html-in-your-own-text) stays HTML |
| `extras: true` | Reads the [extras](#extras) below |

A `Block` has a `kind` (`heading`, `text`, `bullets`, `numbers`, `item`, `quote`, `code`, `rule` or `table`) and a `depth`: what a list, item or quote holds comes right after it, one deeper. Its words are `spans`, each with a `text`, a `style` (`b`, `i`, `s`, `c`, or `p` for a picture) and a `url`. A table has `rows` of `cells`, and the side of each column in `label`. [kscript/document](../kscript-document/README.md) is made with it. `anyAddress: true` keeps every address, so check each `url` yourself then. `extras: true` reads formulas and footnotes too: `$x$` is a span with the style `$`, `$$x$$` one with `$$` or, on its own lines, a `code` block with that label, and `^[a note]` a span whose words are in `note`.

Every tag is written in a typed view, so the compiler escapes each value and `kscript/view` checks each URL again.

## Source code

```kscript
import "kscript/markdown" as md

echo md.highlight("let n = 2 // twice", "kscript")->toString()
echo md.render("Note: " + md.escape("*not* bold"))   // <p>Note: *not* bold</p>
```

`highlight` puts each keyword, string, number and comment in a `span` of that class name; your style sheet gives the colours. It knows `kscript`, `js` (`ts`), `json`, `sql`, `sh` (`bash`), `python`, `html` (`htm`) and `css`. In HTML it marks comments, tag names and quoted values; in CSS comments, strings, numbers, colours, at-rules and property names. Another language is shown with no spans. It marks by the look of the words and does not parse the code. At most 19,999 characters and 4,999 marks, else `MarkdownError`.

## Pages with front matter

A Markdown file can start with YAML between two lines of `---`. `md.page` reads it.

```kscript
import "kscript/markdown" as md

let file = ````text
---
title: Opening times
layout: docs
---
Open since {{year}}.
````
let page = md.page(file, values: {year: 2019})
echo page.title
echo page.meta.layout
echo page.html
```

| Part | Holds |
| --- | --- |
| `meta` | The front matter as a map, empty without it. [kscript/convert](../kscript-convert/README.md) reads it |
| `title` | `title` of the front matter, else the first top-level heading, else `""` |
| `html` | The rest, as `md.html` draws it, with the same options |

* `values` fills `{{name}}` in the text and in code. A name without a value stays as typed.
* A value is shown as text. It is no Markdown and never part of an address, so a link with `{{name}}` in it is shown as typed.
* Values count at each use: at most 9,999 uses and 300,000 bytes, and the limits of lines hold for the text with its values. Past that, `MarkdownError`.
* A layout is your own view: pick it with `match page.meta.layout`.

## Extras

```kscript
import "kscript/markdown" as md

echo md.render("Water is H~2~O -- ==mostly==[^1].\n\n[^1]: Also salt.", extras: true)
```

It gives `<p>Water is H<sub>2</sub>O – <mark>mostly</mark><sup>1</sup>.</p><section class="footnotes">…`.

| Write | Get |
| --- | --- |
| `a -- b`, `1--2`, `x---y` | En and em dashes. `--help` stays |
| `&copy;`, `&#8364;` | The character: the common names and any numbered one |
| `==a==` | `<mark>` |
| `H~2~O`, `x^2^` | `<sub>` and `<sup>`, without a space inside. `~~a~~` still strikes out |
| `Term`, then lines `: Meaning` | A definition list |
| `a[^1]`, with `[^1]: words` on a line of its own | A footnote, numbered as first used. With `headingIds: true` the number links to it |
| `*[HTML]: words` | Each `HTML` in text gets `<abbr title="words">` |
| `> [!NOTE]`, also `TIP`, `IMPORTANT`, `WARNING`, `CAUTION` | `<blockquote class="md-note">` that says Note |
| `::: aside` … `:::` | `<div class="md-aside">`, nested too |
| `## Title {.wide}`, or `{.lead}` ending a paragraph | `class="md-wide"`. Class names only: no other attribute |
| `a.` or `A)` lists | `<ol type="a">`. A list starts at `a`, and `A.` needs two spaces |
| `![An owl](/o.png)` as a paragraph | `<figure>` with the description as its caption |

Without `extras` all of this is text, and `~a~` strikes out. Not read: grid tables (use pipe tables), and video players (a view takes no address for `<video>`).

Every class from the text starts with `md-`, so a text from a stranger cannot take a class that your site styles. Style `.md-note`, `.md-aside` and so on.

## Maths

```kscript
import "kscript/markdown" as md

echo md.html('The area is $\pi r^2$, and a bill of $5 stays.', math: true)
```

It gives `<span class="math inline">\(\pi r^2\)</span>`, and `<div class="math display">\[…\]</div>` for `$$` on lines of its own. [KaTeX](https://katex.org/docs/autorender) and [MathJax](https://docs.mathjax.org) draw those: add their script to the page. Nothing in a formula is read as Markdown.

⚠️ A formula can hold commands such as `\href`. For text from strangers, keep KaTeX's `trust` off, which is its default, or load MathJax's `ui/safe` component.

For formulas without a script, `document.new()->markdown(text)->toHtml(fragment: true)` of [kscript/document](../kscript-document/README.md) writes MathML.

## What it reads

[CommonMark](https://spec.commonmark.org/0.31.2/), with the tables, task lists and strikethrough of GitHub.

| Write | Get |
| --- | --- |
| `# Title` to `###### Title`, or a line of `=` or `-` under the text | A heading |
| Lines without a blank line between them | One paragraph. The line ends stay in it, where a browser shows a space |
| Two spaces or `\` at the end of a line | A line break |
| `- a`, `* a` or `+ a` | A list |
| `1. a` or `1) a` | A numbered list. It starts at the first number |
| `- [ ] a`, `- [x] a` | A task with a tick box that cannot be changed |
| `> a` | A quote |
| Three or more backticks or `~`, or four spaces | Code. A label such as `js` becomes `class="language-js"` |
| A header row, then a row such as `--- \| ---` | A table |
| `---` on its own | A line across the page |
| `*a*` or `_a_`, `**a**` or `__a__`, `~~a~~` | Emphasis, bold, struck out |
| `[a](/b "Title")`, `![a](/b.png "Title")` | A link, a picture |
| `[a][b]`, `[a][]` or `[a]`, with `[b]: /c "Title"` on a line of its own | The same, with the address written once |
| `https://example.org/a`, `me@example.org`, `<https://example.org/a>` | A link |
| `\*` | The mark itself |

Items, quotes and lists hold blocks of any kind, each indented as far as the text of its item. A blank line between two items, or between two blocks of one, puts the text of each item of that list in a paragraph.

## Differences from CommonMark

| Text | Result |
| --- | --- |
| HTML and entities such as `&copy;` | Shown as typed. Everything is escaped once. `keepHtml` keeps HTML, `extras` reads entities |
| Footnotes | Shown as typed, read with [`extras`](#extras) |
| Link with an address outside the rules below | Shown as typed |
| Emphasis beside Chinese, Japanese or Korean text | Needs no space around it, also where the marked words start or end with `。`, `、`, `「」` or another such mark |
| `kscript` code | Selected words sit in `span.keyword`, also in quoted text |
| Lists and quotes inside each other | Up to seven lists or 13 quotes deep. What is deeper is text |
| Marks and links inside each other | Up to twelve deep. Deeper ones show their text only |
| A paragraph of more than 9,999 characters | Read in parts of whole lines. A mark that closes in a later part is text |
| Tables | Up to 16 columns; a wider header stays text. Both first rows need a `\|`. Write `\\|` for one inside a cell. A `:` in the second row puts its column on the left, in the middle or on the right, as `align="right"`. Extra cells are dropped and short rows stay short |

## Addresses

| Address | Link | Picture |
| --- | --- | --- |
| Site path such as `/guide` | Yes | Yes |
| `https://` with a plain host | Yes | Yes |
| `#name`, in any script | Yes | No |
| `mailto:` with one plain address | Yes | No |
| `http://` with a plain host | With `anyLinks` | With `anyLinks` |
| A file beside the page, such as `page.html`, `../a.png` or `?page=2` | With `anyLinks` | With `anyLinks` |
| `tel:` with a number | With `anyLinks` | No |
| `//host`, `javascript:`, `data:`, `file:` and every other scheme | Never | Never |

* An address has up to 1,024 characters. Brackets in pairs and `%` codes are part of it. White space, control characters, quotes, backslashes and user names are refused, also written with `%`, as are codes of codes more than three deep. A `:` in the first part of a path would name a scheme, so write `./a:b.html`. A fragment outside plain ASCII is percent-encoded, which browsers decode.
* A bare address is linked in full or not at all, so it stays text beside anything that could be a part of it: `o'brien@example.org`, `https://example.org/a_(b)`, `https://example.org/1,234`.
* A picture loads as soon as the page opens, so its host sees each reader. For text from strangers, limit hosts with the `img-src` rule of the page's content security policy. Check allowed domains separately when needed.

## HTML in your own text

```kscript
import "kscript/markdown" as md
import "kscript/view" as view

let about = md.render("<div class='note'>\nOpen **every** day.\n</div>\n\nWe are <em>here</em>.", keepHtml: true)
let block: view.Html = view.unsafeRaw(about)
```

`keepHtml` leaves tags and comments as typed, scripts and `javascript:` addresses too. Use it for text you wrote, never for text from someone else. `view.unsafeRaw` puts the result on a page; a mail or a file takes the string as it is, with nothing between. A block of HTML goes on to the next blank line, as in CommonMark, and code stays text. A text takes at most 4,000 `<`.

## Anchors

`headingIds: true` makes an id from the text of a heading: lower case, spaces as hyphens, punctuation removed, letters of every script kept, repeats numbered `-1`, `-2`. `## Title {#id}` sets it: a letter, then up to 63 letters, digits, `-` and `_`. Anything else in the braces stays text. A written anchor is never given to another heading. Leave this off for untrusted text on a page where an id could collide with your own.

## Limits

`MarkdownError` is thrown for NUL, and beyond any of these:

| Part | Limit |
| --- | --- |
| Whole text | 65,536 characters and 10,000 lines. `most` raises the characters to at most 262,144 |
| A text over 65,536 characters | Also 20,000 marks of links, code, cells, formulas and backslashes together, 20,000 `(` and `%` together, and about 800,000 bytes of page. Ordinary guides are far below both |
| Link definitions | 1,000, with 200,000 characters of addresses and titles. Their uses add at most 300,000 characters to a page |
| One line | 9,999 characters |
| Blocks | 10,000. Each list, item, quote and paragraph is one, so the longest list has 4,999 items |
| The values of `blocks` | 1,040,000 bytes. A block takes about 90 on top of its words, and a change of the look or address about 30 |
| Marks of emphasis | 10,000 outside code blocks. `*`, `**`, `_`, `__`, `~` and `~~` are one each, and with `extras` `==` and `^`, also in footnotes |
| Footnotes and abbreviations | 1,000 and 100. The names of the abbreviations make one pattern: about 800 characters together always fit |
| What `extras` add | 300,000 bytes: footnotes and abbreviations written again, link definitions used in footnotes, picture captions and heading anchors. Any page with `extras` over 1,000,000 bytes is refused too, also when they add nothing, as a reply holds 1 MiB |

A text without `extras` has no limit from them. A long article with all of them is drawn: 251 kB of headings, a list of contents, footnotes, abbreviations and pictures gave a 296 kB page. Give `most: 262144` for an article over 65,536 characters.

Marks take time. The hardest text of full size takes about 35 million of the 50 million steps that one run has, which took 0.7 seconds in a request on a Mac. One of 8,000 characters takes at most 7 million steps. Set such a limit for text from strangers, above all where a page shows several.

Insert the output only where an HTML body takes block elements, never into an attribute, script, style or URL.

Run `python3 -B tests/portable.py /path/to/kscript` at the repository root for locked VM and standalone checks.
