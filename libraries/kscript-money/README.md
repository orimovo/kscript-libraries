# kscript/money

Read, share and convert `money`, know the currencies, and check account and card numbers. No right is needed.

```kscript
import "kscript/money" as money

echo money.read("£1,234.50")                 // GBP1234.50
echo GBP100->allocate([1, 1, 1])             // [GBP33.34, GBP33.33, GBP33.33]

let fx = money.rates("GBP", {EUR: 0.85})     // 1 EUR is 0.85 GBP
echo money.total([EUR5, GBP2.50], fx)        // GBP6.75
echo EUR5->convert("GBP", fx)                // GBP4.25
echo GBP10->exchange("USD", rate: 1.25)      // USD12.50
```

## Amounts

| Call | Gives |
| --- | --- |
| `read(text, code:)` | `money?`. `£1,234.50`, `-£5`, `GBP 12`, `12.50 EUR`. A comma separates thousands, a point the decimals. `CA$`, `A$`, `US$`, `HK$`, `NZ$`, `MX$`, `EC$`, `R$` and `CN¥` are read too. `code` is the currency of a bare number and says which dollar `$` is. `null` for anything else and above 64 characters |
| `amount->allocate(ratios)` | Parts that add up to the amount exactly. Left over pennies go to the parts whose exact share was cut the most (largest remainder), and of equal ones to the first. Equal parts are also `amount->split(3)` |
| `currency(code)`, `currencies()` | `Currency` with `code`, `name`, `symbol`, `decimals`. Only currencies that `money` holds, for a list to choose from |

For the way a language writes an amount, use `money(amount, locale)` of [kscript/i18n](../kscript-i18n/README.md).

## Exchange rates

Money of two currencies never mixes by itself. You say the rates, and when.

| Call | Gives |
| --- | --- |
| `rates(base, table)` | `Rates`. Each value is what one unit of that currency is worth in `base` |
| `amount->convert(to, rates)` | The amount in `to`, to or from the base. Two other currencies are `NoRate`: go through the base in two steps, or say the rate with `exchange` |
| `total(amounts, rates)` | The sum in the base. Each amount is converted and rounded first |
| `amount->exchange(to, rate:)` | One conversion at a rate of your own, such as a bank's selling rate |

Keep rates in the project's settings:

```kscript fragment
import "kscript/settings" as settings

settings Shop { rates: map = {} }
let fx = money.rates("GBP", Shop.rates)
```

```json
{ "schemaVersion": 1, "settings": { "rates": { "EUR": 0.85, "USD": 0.79 } } }
```

A rate that is missing throws `NoRate`, one that is not above zero `BadRate`. Each conversion is rounded once, half away from zero, as `money * float` is. From the base it is `money / rate`. A cross rate that nobody quoted is never worked out for you. ⚠️ Before 0.2.0, `convert` between two other currencies went through the base.

## Account and card numbers

```kscript
import "kscript/money" as money

let account = money.account("GB82 WEST 1234 5698 7654 32")
echo account?.printed        // GB82 WEST 1234 5698 7654 32

let card = money.card("4111 1111 1111 1111")
echo card?.brand             // visa
echo card?.masked            // **** **** **** 1111
```

| Call | Gives |
| --- | --- |
| `isIban(text)`, `isCard(text)` | Whether the text passes, as a `bool` |
| `account(text)` | `Account?` with `number`, `country`, `check`, `printed` in groups of four. It checks the length of the country and the check digits (IBAN) |
| `card(text)` | `Card?` with `brand`, `last4`, `masked` and `number`. It checks the check digit. `number` is hidden: `echo`, logs and JSON leave it out |

`brand` is `visa`, `mastercard`, `amex`, `discover`, `diners`, `jcb`, `unionpay`, `maestro` or `null`. A number that passes can still be unknown to the bank.

In a form, the type `money.Iban` checks the shape and your handler the digits:

```kscript fragment
struct Payout { iban: money.Iban }

if money.account(payout.iban) == null => return page(form->problem("iban", "That IBAN is not right", payout))
```

⚠️ Do not store card numbers unless your business is allowed to. Keep `last4` and `brand`.
