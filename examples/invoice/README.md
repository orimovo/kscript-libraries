# An invoice as a PDF download and a Word file

One function makes the invoice of an order. A route sends it as a PDF, and a script saves it as a Word file that a person can change. Both have the same amounts. It needs KScript 0.17.0.

| File | What it does |
| --- | --- |
| [orders.kscript](orders.kscript) | The orders, and `invoiceOf(id)` with [kscript/invoice](../../libraries/kscript-invoice/README.md) |
| [main.kscript](main.kscript) | `GET /invoices/42` downloads `Invoice-42.pdf` with [kscript/pdf](../../libraries/kscript-pdf/README.md) |
| [save.kscript](save.kscript) | Saves `Invoice-42.docx` with [kscript/word](../../libraries/kscript-word/README.md) |

Run it from the root of this repository.

```sh
app=$(mktemp -d)
cp -R examples/invoice/. "$app/"
for name in component document html http i18n invoice io latex markdown middleware pdf policy query router routes view web word zip; do cp -R "libraries/kscript-$name" "$app/"; done
cd "$app"
kscript save.kscript --edit .
kscript serve main.kscript
```

Then open `http://127.0.0.1:8080/invoices/42`.

[office.py](../../tests/office.py) downloads the PDF, saves the Word file and reads both.
