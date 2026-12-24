# kscript/word

Turns a [document](../kscript-document/README.md) into a Word file (`.docx`) that a person can go on with: every heading, list, caption, footnote and formula is a real one of Word. All of it is KScript: no Word, no other program, no network. It needs KScript 0.17.0.

```kscript
import "kscript/document" as document
import "kscript/io" as io
import "kscript/word" as word

var doc = document.new(title: "Birds of May", author: "Ann", footer: 'Page {page} of {pages}')
doc->heading("What we saw")
doc->text(["Few of ", document.bold("Owl"), document.note("Only at night."), ", see table ", document.ref("all"), "."])
doc->table(["Bird", "Seen"], [["Owl", 3], ["Rook", 41]], caption: "All birds", id: "all")
doc->formula('\bar{x} = \frac{3 + 41}{2}')

io.replaceBytes("birds.docx", word.bytes(doc))
```

```sh
kscript birds.kscript --edit .
```

The same `doc` makes the PDF with [kscript/pdf](../kscript-pdf/README.md), and the web page with `doc->toHtml()`.

## Send it

```kscript
import "kscript/document" as document
import "kscript/routes" as routes
import "kscript/web" as web
import "kscript/word" as word

fn letter(name: string): web.Response => routes.bytes(word.bytes(document.new()->text("Dear {name},")), "letter.docx")

routes {
    get("/letters/:name", letter)
}
```

## What a person can change in Word

| Part | In Word |
| --- | --- |
| Headings, quotes, code, captions, notes | Each has a style, such as Heading 1. Change the style, and all of them change |
| Numbers of headings, lists, tables, figures and formulas | Word counts them. A new one moves the others on |
| A reference such as `document.ref("all")` | A field. Select all and press F9 after a change |
| Contents | A field too. Word can ask to update it when it opens the file, and then adds the page numbers |
| Formulas | Word's own, to edit in place |
| Tables | The head repeats on each page. Without `widths` the columns follow the words |
| Header and footer | Real ones, with the page and the number of pages as fields |
| Pictures | Kept as they are, PNG and JPEG of every kind, with their `alt` text |
| Columns side by side | A table without lines |

Fonts are not in the file. `font: serif`, `sans` and `mono` are Times New Roman, Arial and Courier New, which hold most of the world's letters. `word.bytes(doc, font: "Georgia")` names another one, and the reader's computer needs it.

## Rules

| Rule | Detail |
| --- | --- |
| Text is data | A text never becomes XML, a field, a macro or a file to fetch. Links are `https`, `http`, `mailto` or a part of the document |
| Same document, same bytes | There is no clock and no random number. A `date` such as `2026-05-03` is the date of the file. Without one it has none |
| Size | 750,000 bytes before they are packed, where a byte of a picture counts as one and a half. More is `word.TooLarge` with `limit`, `found` and `unit` |

| Document | Most | Pages in a PDF | Steps |
| --- | --- | --- | --- |
| Text, in paragraphs of 133 words | 1,068 paragraphs | 169 | 33 million |
| A table of 5 columns | 1,479 rows | 43 | 35 million |
| A list | 5,040 entries | 120 | 34 million |
| Code | 9,000 lines | 153 | 19 million |
| Footnotes, one in each paragraph | 1,841 | 88 | 36 million |
| Formulas on their own line | 487 | 25 | 40 million |
| A picture | 490 KB | 1 | 32 million |

A program has 50 million steps. The file is not compressed, so a mail with ten pages of text is about 70 KB.

Tests: [word.test.kscript](../../tests/word.test.kscript) and [office.py](../../tests/office.py), which reads each part with its own strict reader. The files were also checked against the schemas of the format, and opened with python-docx, textutil and Quick Look. They were not opened in Word itself. Word's own stylesheet for formulas read all of them.
