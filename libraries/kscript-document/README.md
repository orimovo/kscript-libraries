# kscript/document

A document made of parts: headings, text, tables, pictures. Build it once, with loops and values, and write it as HTML, Markdown, LaTeX, plain text, [PDF](../kscript-pdf/README.md) or [Word](../kscript-word/README.md). It needs no program, no network and no permission. It needs KScript 0.17.0.

```kscript
import "kscript/document" as document

let birds = [{name: "Owl", seen: 3}, {name: "Rook", seen: 41}]

var doc = document.new(title: "Birds of May", author: "Ann")
doc->heading("What we saw")
for bird in birds {
    if bird.seen < 10 { doc->text(["Few of ", document.bold(bird.name), ": only {bird.seen}."]) }
}
doc->table(["Bird", "Seen"], birds->map(fn(bird) => [bird.name, bird.seen]), caption: "All birds")

echo doc->toMarkdown()
echo doc->toHtml(fragment: true)
```

One call on a `var` changes it, as above. Write several calls as one value: `doc = doc->heading("Owls")->text("Three.")`.

## Papers, reports and letters

```kscript
import "kscript/document" as document

var report = document.report(title: "Birds of the lake", subtitle: "2026", author: "Ann", date: "May 2026", abstract: "Fewer owls, more rooks.")
report->heading("Owls")
report->text("Three pairs.")

let letter = document.letter(
    from: "Ann Miller\n1 Hill Street\nYork", to: "Joe Brown\n2 Mill Lane\nLeeds", date: "3 May 2026", subject: "Your order",
    greeting: "Dear Joe,", body: "The books are here.\n\nThank you.", closing: "Kind regards,"
)
echo letter->toText()
```

To date a letter today, pass `date: clock.today()` with `import "kscript/clock" as clock`. It is written as `3 May 2026`, or `2026-05-03` when `language` is not English. A date of [kscript/calendar](../kscript-calendar/README.md) works the same way.

| Look | What it gives |
| --- | --- |
| `document.new(…)` | A title over plain text |
| `document.article(title:, …)` | A paper: numbered headings, lines of one width, the page number below |
| `document.report(title:, …)` | A title page, the contents, coloured headings with numbers, and a page for each chapter. `contents: "Inhalt"` names the contents, and `""` leaves them out |
| `document.letter(from:, to:, body:, …)` | Addresses, date, subject, greeting, text and name. `signature:` takes a picture of the written name. A list in `body` holds parts too, such as a table |
| `invoice.new(…)` | An invoice, from [kscript/invoice](../kscript-invoice/README.md) |

Each gives a document, so every call below works on it, and every format takes it. `document.new` has the settings of the looks one by one: `subtitle`, `abstract`, `titlePage`, `chapters`, `numbered`. For several authors write `authors: [document.Author(name: "Ann", affiliation: "Lake Society", email: "ann@lake.test")]`.

## Parts

| Call | Adds |
| --- | --- |
| `document.new(title:, author:, …)` | A document. Its title, author and date stand at the top. `titleBlock: false` leaves them out |
| `->heading("Owls", level: 2, id: "owls")` | A heading. Levels start at 1 and none is skipped |
| `->text("…", align: center)` | A paragraph. A list mixes text with the words below |
| `->markdown('**{name}** saw it', {name: "Ann"})` | [Markdown](#markdown) with values |
| `->list(["a", "b"], style: numbers, start: 3)` | A list with `bullets`, `numbers`, `letters` or `roman`. An entry can be a part with its own lists |
| `->table(head, rows, align:, widths:, caption:, id:)` | A table. Numbers stand on the right without asking. `foot: 1` puts the last row below a line, for a total. `document.wideCell("Total", across: 2)` takes two columns (Markdown has no such cell and leaves the second empty). `lines: grid` or `none`, and `size: 9` for the text of this table |
| `->formula('\frac{a}{b}', id: "half")` | A formula on its own line. With an `id` it has a number |
| `->picture(data, alt: "An owl", caption:, width: 0.5, id:)` | A PNG or JPEG file from its bytes. `width` is a share of the text width |
| `->quote("Hoo", by: "An owl")` | A quote |
| `->code("let a = 1", language: "kscript")` | Code, line by line |
| `->contents(depth: 2)` | The headings as links. A PDF adds the pages |
| `->columns([left, right], widths: [2, 1])` | Text or parts side by side |
| `->add(part, down: 1)` | Everything of another document or part. `down` lowers its headings |
| `->lines(["a", "b"])`, `->pageBreak()`, `->rule()`, `->space(document.mm(10))` | Lines, a new page, a line across, some room |
| `->latex(text, pictures:, down:)` | [LaTeX](#latex) as parts |
| `->words()` | How many words the parts have, without formulas and code |

| Words inside a text, heading, cell or entry | |
| --- | --- |
| `document.bold(…)`, `italic`, `struck`, `mono`, `raised`, `lowered` | How they look. They go in each other |
| `document.link("the site", "https://example.org")` | A link: `https`, `http`, `mailto`, or `#id` in the document. Another scheme is an error |
| `document.note("Not yet")` | A footnote. It counts itself |
| `document.ref("seen")` | The number of the table, picture, formula or heading with that id, as a link |
| `document.math('x^2 + 1')` | A formula in the line |

## Parts of a page, and components

A function that gives a part, and a `look` of a [component](../kscript-component/README.md), both fit in any document.

````kscript
import "kscript/component" as component
import "kscript/document" as document
import "kscript/view" as view

component Finding {
    title: string
    count: int
    ```html
    <h2>{title}</h2><p>Seen {count} times.</p>
    ```
    look document => document.part()->heading(title)->text("Seen {count} times.")
}

fn signature(name: string): document.Document => document.part()->space(document.mm(15))->rule()->text(name)

let owls: Finding = {title: "Owls", count: 3}
let doc = document.new(title: "Birds")->heading("Findings")->add(Finding.document(owls), down: 1)->add(signature("Ann"))
echo doc->toText()
echo Finding.view(owls)
````

## Formulas

A formula is written as in LaTeX, and comes out as one in every format: MathML for a browser, Word's own formulas, letters and lines in a PDF.

```kscript
import "kscript/document" as document

var doc = document.new()->text(["The area is ", document.math('A = \pi r^2'), "."])
doc->formula('x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}', id: "roots")
doc->markdown('Formula [#roots] has two roots when $b^2 > 4ac$.')
echo doc->toText()
```

Use single quotes, so that `\frac` and `{a}` stay as they are. In Markdown `$…$` is a formula in the line, and `$$…$$` one on its own, with `\label{roots}` at its end for a number. [The commands](../kscript-latex/README.md#formulas) are the common ones: fractions, roots, sums, matrices, cases, Greek letters. One that is not known is a `DocumentError` that names it.

## Markdown

Longer text is easier to write as [Markdown](../kscript-markdown/README.md). `{name}` takes a value: text, a number, a list such as `["a ", document.bold("b")]`, or the bytes of a picture for `![An owl]({owl})`. Nothing in a value is read as Markdown, and braces in `code` stay as they are.

````kscript
import "kscript/document" as document

let letter = document.new(size: 12)->markdown(```text
Dear {name},

your order **{number}** is on its way:

- two cups
- one *very* large teapot

| Item | Price |
|---|--:|
| All of it | {price} |
```, {name: "Ann *Rook*", number: 1042, price: "£ 31.50"})
echo letter->toText()
````

One call takes 65,536 characters. `down: 1` lowers its headings. `^[A note]` is a footnote, `$x^2$` a formula, and `[#all]` the number of the part with that id. Contents and page breaks are calls, not Markdown.

`extras: true` also reads the [Markdown extras](../kscript-markdown/README.md#extras): `--` and `---` become dashes, `&copy;` its sign, `H~2~O` and `x^2^` lowered and raised letters, `[^1]` a footnote, `> [!NOTE]` a quote that says Note, and `a.` a lettered list. A `::: box` becomes a quote. Highlighting, classes and abbreviations keep their words only.

```kscript
import "kscript/document" as document

echo document.new()->markdown("Pages 4--6 --- water is H~2~O[^1].\n\n[^1]: Mostly.", extras: true)->toText()
```

## Citations

```kscript
import "kscript/document" as document

let works = document.bibtex('@book{miller, author = {Miller, Ann}, title = {Owls}, publisher = {Lake Press}, year = 2020}')
let paper = document.new()->markdown("Owls hunt at night [@miller].", sources: works)->references(style: document.ReferenceStyle.authorYear)
echo paper->toText()
```

`[@key]` or `[@a; @b]` cites, in Markdown with `sources:` and as `document.cite("key")` elsewhere. `->references()` writes the list of what is cited, numbered in the order of the text. `style: authorYear` writes `(Miller 2020)` and sorts the list by author, with `2020a` and `2020b` for one author and year. `title:` names its heading, and `""` leaves it out.

A source is a `document.Source`, so it can be written by hand too. `bibtex` reads authors, title, year, journal or book, volume, number, pages, publisher, `url` and `doi`, with the TeX quotes ``like this'' as curly quotes; the list writes them as `Birds, 223(4):120–123`. It throws `DocumentError` with the line. A key has up to 64 letters, digits, `- _ . : / +`. One text takes 200,000 characters, one document 1,000 sources, one citation 20 keys and one entry 8,000 characters of authors. Page numbers in a citation are not read: `[@a, p. 3]` stays as typed. Only `http` and `https` addresses become links.

## LaTeX

`->latex(text)` reads LaTeX into parts, so a paper becomes HTML, Markdown, PDF or Word without a LaTeX engine.

```kscript
import "kscript/document" as document
import "kscript/pdf" as pdf

let paper = document.article(title: "Bees")->latex(```text
\section{Results}\label{sec:results}
Bees visited \textbf{40} flowers, or $n = 40$.
\begin{itemize}
  \item Clover
  \item Thyme
\end{itemize}
```)
echo paper->toMarkdown()
echo paper->words()
echo pdf.pages(paper)
```

For a `.tex` file write `->latex(io.readText("paper.tex"))`, with `import "kscript/io" as io` and `--read`. To save, give the bytes of `pdf.bytes` or `word.bytes` to `io.writeBytes`.

| Read | Commands |
| --- | --- |
| Sections | `\section`, `\subsection`, `\subsubsection`, with `*` for no number |
| Text | `\textbf \textit \emph \texttt \underline \textrm \textsf \mbox`, `\href`, `\url`, `\footnote`, `\\`, `~`, `--`, ` ``…'' `, `% comments` |
| Signs | `\% \& \# \_ \$ \{ \}`, `\LaTeX \TeX \ldots \dots \textbackslash \quad \qquad` |
| Formulas | `$…$`, `\(…\)`, `\[…\]`, `$$…$$`, `equation`, `align`, `displaymath`, with [these commands](../kscript-latex/README.md#formulas) |
| Environments | `itemize`, `enumerate`, `quote`, `quotation`, `center`, `verbatim`, `figure`, `document` |
| References | `\label`, `\ref`, `\eqref`, `\autoref`. A label such as `eq:area` becomes the id `eq-area` |
| Layout | `\tableofcontents`, `\newpage`, `\clearpage`, `\hrule`, `\smallskip \medskip \bigskip`, `\par` |

| Rule | Detail |
| --- | --- |
| Anything else | A `DocumentError` with its line, such as for `\input`, `\def`, `\maketitle`, a table or `\cite`. Nothing is dropped without a word |
| Title | `\documentclass` and `\usepackage` are passed over. Set the title and author on the document |
| Figures | A text cannot read files. Pass `pictures: {"owl.png": bytes}` for `\includegraphics{owl.png}`. A figure holds one image, its caption and its label |
| Line breaks | `\\[2pt]` is passed over. With a space before it, `[` is text |
| Numbers | Sections count with `numbered: true`, which `article` and `report` set. `equation` and `align` always count |
| Headings | `down: 1` lowers them |
| Size | 65,536 characters, 9,000 commands, braces and lines, and 12 groups or environments inside each other. 40,000 letters in formulas, and 200,000 bytes of link addresses, where each piece of a link holds its own |

A ` ```latex ` block of [kscript/latex](../kscript-latex/README.md) holds up to 8,192 characters. Use ` ```text ` for a longer paper.

## Formats

| Call | Gives |
| --- | --- |
| `pdf.bytes(doc)` from [kscript/pdf](../kscript-pdf/README.md) | A PDF file |
| `word.bytes(doc)` from [kscript/word](../kscript-word/README.md) | A Word file to go on with |
| `->toHtml()` | One page with its styles and pictures inside. `fragment: true` gives only what goes into a page of yours |
| `->toMarkdown()` | GitHub Markdown with tables, footnotes and formulas. Columns follow one another |
| `->toText(width: 78)` | Plain text, such as the text part of a mail |
| `->toLatex()` | A LaTeX file for the usual packages |

Markdown and LaTeX point at a picture by its `path: "owl.png"`. Without one they write its `alt`.

| Setting of `document.new` | |
| --- | --- |
| `paper: letter`, `landscape: true`, `paperSize: {width: 300, height: 400}` | `a3`, `a4`, `a5`, `b5`, `letter`, `legal`, or your own in points. `document.mm`, `cm` and `inch` give points |
| `margin: document.mm(20)`, `margins: {top:, right:, bottom:, left:}` | The room on each side |
| `font: sans`, `size: 10`, `lineHeight: 1.4`, `align: justify`, `accent: "#1a5fb4"` | How it looks. Fonts are `serif`, `sans` and `mono` |
| `numbered: true` | Headings count 1, 1.1, 1.1.1 |
| `header: "Birds"`, `footer: 'Page {page} of {pages}'` | On every page of a PDF, a Word file and LaTeX. A list has the left, the middle and the right side. `{title}`, `{author}` and `{date}` work too, and other braces are an error. Put a text from a person in `title` and write `{title}` here |
| `labels: {table: "Tabulka", figure: "Obrázek"}` | The words before a number. `abstract` and `keywords` name those |
| `language: "cs"`, `date: "2026-05-03"`, `subject:`, `keywords:` | Properties of the file |

## Rules

| Rule | Detail |
| --- | --- |
| Text is data | `<b>`, `\section`, `*` and `%` in a text, a cell or a Markdown value print as they are. An address with another scheme, such as `javascript:`, is an error, and in Markdown only its words stay |
| Same input, same file | There is no clock. Pass `date:` when you want one |
| Mistakes | A skipped heading level, an unknown id, an id that is there twice and a table row of another length are a `DocumentError`. `part` has the number of the part, and the message says what to do |
| Size | 1,000,000 bytes with its pictures, 10,000 parts, 10,000 cells in a table with at most 50 columns, and about 40,000 letters of formulas. More is `TooLarge` with `limit`, `found` and `unit`: write a second document |
| Pictures | At most 30,000 pixels wide or high, and 200 million together. A photo from a phone has about 12 million |
| Accents | A letter with an accent of its own, as in the names of files on a Mac, becomes one letter |

```kscript
import "kscript/document" as document

try {
    echo document.new()->text(["See ", document.ref("tabel")])->toText()
} catch document.DocumentError as err {
    echo "Part {err.part}: {err.message}"
}
```

LaTeX output was read and checked, but not compiled in our tests. It is made for Western letters: Arabic, Chinese or an emoji needs another engine and font. Tests: [documents.test.kscript](../../tests/documents.test.kscript), [documents-latex.test.kscript](../../tests/documents-latex.test.kscript) and [documents.py](../../tests/documents.py).
