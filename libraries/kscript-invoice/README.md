# kscript/invoice

An invoice from a list of items. It works out the amounts, the tax, the total and what is left to pay, and gives a [document](../kscript-document/README.md) for a PDF, a Word file, a web page or a mail. It needs KScript 0.17.0.

```kscript
import "kscript/invoice" as invoice
import "kscript/io" as io
import "kscript/pdf" as pdf
import "kscript/word" as word

var bill = invoice.new(
    number: "INV-2026-042", date: "2026-11-20", due: "2026-12-20", tax: 20,
    from: "Life Lab Ltd\n12 Grid Street\nCambridge CB1 2AB", to: "Example University\nOxford OX1 3QD"
)
bill->item("Workshop, half a day", GBP450, quantity: 2)
bill->item("Pattern library design", GBP85, quantity: 12.5)
bill->item("Travel", GBP64.20)
bill->paid(GBP500)

io.replaceBytes("invoice.pdf", pdf.bytes(bill->document(accent: "#1a5fb4")))
io.replaceBytes("invoice.docx", word.bytes(bill->document(accent: "#1a5fb4")))
```

```
Description                                           Quantity   Unit price     Amount
----------------------------------------------------  --------  -----------  ---------
Workshop, half a day                                         2      £450.00    £900.00
Pattern library design                                    12.5       £85.00  £1,062.50
Travel                                                       1       £64.20     £64.20
----------------------------------------------------  --------  -----------  ---------
                                                                   Subtotal  £2,026.70
                                                                    VAT 20%    £405.34
                                                                      Total  £2,432.04
                                                                       Paid    £500.00
                                                                Balance due  £1,932.04
```

## The sums alone

```kscript
import "kscript/invoice" as invoice

let bill = invoice.new(number: "7", date: "2026-05-03", from: "Ann", to: "Joe", tax: 20)
    ->item("Tea", GBP2.50, quantity: 4)
    ->item("Book", GBP12, tax: 0)
let sums = bill->totals()
echo sums.total
for one in sums.taxes { echo "{one.rate}% of {one.net} is {one.tax}" }
```

| `totals()` | |
| --- | --- |
| `lines` | The amount of each line |
| `subtotal`, `tax`, `total` | Before tax, the tax, and both |
| `taxes` | Each rate with its `net` and `tax` |
| `paid`, `balance` | The payments, and what is left |

## Settings

| `invoice.new` | |
| --- | --- |
| `number`, `date`, `from`, `to` | Needed. A `\n` starts a new line of an address |
| `due`, `notes` | A day, and a text below the table |
| `tax: 20` | The percentage of every line. `item(…, tax: 5)` changes it for one, and the table gets a column for it |
| `pricesIncludeTax: true` | The prices hold the tax already, so it is taken out of them |
| `locale: "de-DE"` | How money and dates are written: de, en, es, fr, it, ja, pt, ru or zh, with their places |

| `bill->document` | |
| --- | --- |
| `accent`, `font`, `paper` | As for `document.new` |
| `logo: io.readBytes("logo.png")` | A PNG or JPEG at the top on the right |
| `labels: invoice.Labels(tax: "GST", title: "Tax invoice")` | Words of your own. The ones for de, en, es, fr, it and pt are there |

Add more with the calls of a document: `bill->document()->text("Thank you.")`. That needs `import "kscript/document" as document`.

## Rules

| Rule | Detail |
| --- | --- |
| Money | Whole pennies, never a rounded number with a decimal point. A currency without pennies, such as JPY, has none here either |
| Rounding | A line is its price times its quantity, and a half goes away from 0. The tax is worked out once for each rate, on the sum of its lines. Ask an accountant if your country wants it line by line |
| Mistakes | `invoice.InvoiceError` with the `field` to change: a second currency, a quantity with more than three decimals, a tax out of 0 to 100, a day that does not exist, no lines, a sum above nine million million |
| Discounts | A line with a price below 0 |
| Size | 2,000 lines and 2,000 payments. A PDF takes 1,995 lines when they have different taxes. A Word file takes about 1,100 lines of a few words, and 890 with different taxes |

It fills in the sums, and does not know the law of a country: which rate a thing has, and what else has to stand on an invoice, is yours to check. It writes no e-invoice such as Factur-X or Peppol.

A route that sends the PDF and a script that saves the Word file are in [the example](../../examples/invoice/README.md). Tests: [invoice.test.kscript](../../tests/invoice.test.kscript) and [office.py](../../tests/office.py).
