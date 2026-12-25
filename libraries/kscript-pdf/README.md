# kscript/pdf

Turns a [document](../kscript-document/README.md) into a PDF file. All of it is KScript: no program to install, no font to download, no network. The PDF is a `bytes` value, so you can write it to a file, answer a request with it, or attach it to a mail. It needs KScript 0.17.0.

```kscript
import "kscript/document" as document
import "kscript/io" as io
import "kscript/pdf" as pdf

let birds = [{name: "Owl", seen: 3}, {name: "Rook", seen: 41}]

var doc = document.new(title: "Birds of May", author: "Ann", footer: 'Page {page} of {pages}')
doc->heading("What we saw")
for bird in birds {
    if bird.seen < 10 { doc->text(["Few of ", document.bold(bird.name), ": only {bird.seen}."]) }
}
doc->table(["Bird", "Seen"], birds->map(fn(bird) => [bird.name, bird.seen]), caption: "All birds")

io.replaceBytes("birds.pdf", pdf.bytes(doc))
```

```sh
kscript birds.kscript --edit .
```

| Save | Call | Permission |
| --- | --- | --- |
| Over the old file, in one step | `io.replaceBytes(name, pdf.bytes(doc))` | `--edit DIR` |
| Only a new file. One that is there is an error | `io.writeBytes(name, pdf.bytes(doc))` | `--write DIR` |
| Nothing on disk | The two below | None |

## Answer a request

```kscript
import "kscript/document" as document
import "kscript/pdf" as pdf
import "kscript/routes" as routes
import "kscript/web" as web

routes {
    get("/invoices/:id", invoice)->name(invoice)
}

fn invoice(id: int): web.Response {
    let doc = document.new(title: "Invoice {id}")->table(["Item", "Price"], [["Tea", "£ 4.50"]])
    return routes.bytes(pdf.bytes(doc), "invoice-{id}.pdf")
}
```

The browser saves it as `invoice-7.pdf`. `show: true` opens it in the browser instead.

## Attach it to a mail

```kscript
import "kscript/document" as document
import "kscript/mail" as mail
import "kscript/pdf" as pdf

let invoice = document.new(title: "Invoice 7")->text("Thank you.")
let note = mail.compose("shop@books.test", "ann@books.test", "Your invoice", "Hi Ann")
    ->attach("Invoice 7.pdf", pdf.bytes(invoice))
echo note.attachments?.length
```

A mail takes [716,800 bytes of files](../kscript-mail/README.md#attach-files).

## Letters and fonts

Without a font file, `font: serif`, `sans` and `mono` are Times, Helvetica and Courier, which every PDF reader has. They hold the letters of Western Europe, and Greek and signs such as `≤` come from Symbol.

| Text such as `Žluťoučký` or `Привет` | |
| --- | --- |
| Nothing special | `pdf.MissingGlyph` with `characters`, so no letter goes missing unseen |
| `pdf.bytes(doc, missing: "?")` | A `?` for each |
| `pdf.bytes(doc, font: …)` | A font file of yours, below |

```kscript
import "kscript/document" as document
import "kscript/io" as io
import "kscript/pdf" as pdf

let font = pdf.font(regular: io.readBytes("fonts/Regular.ttf"), bold: io.readBytes("fonts/Bold.ttf"))
let doc = document.new(title: "Žluťoučký kůň", language: "cs")->text("Příliš žluťoučký kůň.")
io.replaceBytes("horse.pdf", pdf.bytes(doc, font: font))
```

| Font files | |
| --- | --- |
| Kind | TrueType, `.ttf`. For `.otf` with PostScript outlines and `.ttc` collections use the `.ttf` file. `pdf.FontError` says what is wrong |
| Size | 900,000 bytes for all of them together. Each goes into the PDF whole |
| Looks | `regular`, `bold`, `italic`, `boldItalic`. Without `bold`, bold text gets a thicker edge. Without `italic` it stays upright |
| Licence | Yours to check. A file whose maker marked it as not to be embedded is refused |
| Scripts | Letters stand one after another from left to right. Arabic, Hebrew and the scripts of India need more than that, and come out wrong |

## Pages

| What | How it comes out |
| --- | --- |
| Contents | Each heading with its page, and a click goes there. The headings are bookmarks too |
| Links and footnotes | Links open. Footnotes stand at the foot of their page, and a long one goes on at the next |
| Formulas | Set in the fonts of the text and in Symbol. One that is too wide gets smaller, down to a third, and then it is a `pdf.TooLarge` |
| Tables | A table over many pages repeats its head. A row stays whole unless it is taller than a page |
| Breaks | A heading stays with the text below it. A paragraph leaves no single line behind |
| Pictures | JPEG in grey or colour, and PNG without transparency. `pdf.PictureError` for transparent and interlaced PNG, and CMYK JPEG: save the picture as an ordinary PNG or JPEG |
| Properties | Title, author, subject, keywords, language. A `date` such as `2026-05-03` is the date of the file. Without one it has none, so the same input gives the same bytes |
| Text | A text can never become a PDF command, a script or a program to start |

Not here: right-to-left text, hyphenation, newspaper columns, forms, signatures, and tags for screen readers.

## What fits

A PDF has at most 1,040,000 bytes, because a KScript value has 1 MiB. Text is not compressed. More throws `pdf.TooLarge` with `limit`, `found` and `unit`, so a program can write a second file. These are the most of one kind, on A4 with 11 point Times:

| Document | Most | Pages | Time |
| --- | --- | --- | --- |
| Text, in paragraphs of 133 words | about 1,240 paragraphs | 197 | 0.6 s |
| Text with bold, code and links in each line | 2,502 paragraphs | 79 | 1.0 s |
| A table of 5 columns | 1,999 rows: one table has at most 10,000 cells | 58 | 0.3 s |
| A list | 9,999 entries | 239 | 1.0 s |
| Code | 9,000 lines | 153 | 0.3 s |
| Footnotes, one in each paragraph | 2,598 | 124 | 0.7 s |
| Formulas on their own line, such as the roots of a square one | 871 | 44 | 0.5 s |
| Text with a font file of 186 KB | 544 paragraphs | 109 | 0.4 s |

Pictures have about 1,000,000 bytes together, such as five photos of 190 KB. A PDF keeps the same picture once.

The largest of these take about 24 million of the 50 million steps a program has. A document that needs many more is also a `pdf.TooLarge`, because no program can catch the end of its steps. `pdf.pages(doc)` counts the pages, and takes as many steps as the file.

One paragraph has at most 9,000 words, 100,000 letters, 1,500 lines and about 2,200 short formulas, and one word 9,000 letters.

Tests: [pdf.test.kscript](../../tests/pdf.test.kscript) and [documents.py](../../tests/documents.py), which reads each file with its own strict reader. The pages were also opened and looked at with Quick Look on a Mac and with Poppler. The letter widths come from Adobe's font metrics, with their [notice](src/fonts.kscript).
