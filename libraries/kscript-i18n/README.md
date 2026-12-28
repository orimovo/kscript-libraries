# kscript/i18n

Choose the language of a page, build a local link or redirect, translate a message, and write numbers, money, dates and times for people. This [package](src/index.kscript) needs no dependencies or host capabilities. The application supplies the path, preferences and message maps.

```kscript
import "kscript/i18n" as i18n

let locales = ["en", "fr", "pt-BR"]
let messages = {en: {hello: 'Hello {name}'}, fr: {hello: 'Bonjour {name}'}}
let code = i18n.pageLanguage("/fr/download", locales) ?? "en"
echo i18n.translate(messages, "hello", code, values: {name: "Ada"}) // "Bonjour Ada"
echo i18n.localePath("/fr/download#start", "en", locales) // "/download#start"
echo i18n.languageRedirect("/download", locales, cookie: "pt") // "/pt-BR/download"
echo i18n.languageRedirect("/fr", locales, asked: "pt") // "/pt-BR?lang=pt-BR"
```

To try the package locally, copy this directory into the application as `kscript-i18n`. Add `"kscript/i18n": {"path": "kscript-i18n"}` under `dependencies` in the application's `kscript.json`. Save the example as `main.kscript`, run `kscript lock main.kscript` and then `kscript run main.kscript --locked`.

## Page addresses

The first locale is the default and has no prefix. Supply 1–128 distinct codes, ignoring case. Each code has two or three ASCII letters, optionally followed by hyphen-separated groups of 2–8 ASCII letters or digits. The maximum length is 35. Invalid configuration fails with `LocaleError`.

- `pageLanguage(path, locales)` matches the complete first segment against configured codes, ignoring case. Other paths use the default.
- `localePath(path, code, locales)` replaces an existing prefix or adds one. The root becomes `/fr` in French. It accepts an optional fragment such as `#start` and treats a fragment alone as a link to the home page.
- `languageRedirect(path, locales, asked: null, cookie: null)` returns a local destination or `null` to skip the redirect. Pass the parsed `lang` query value as `asked`. An explicit choice takes priority and keeps `?lang=` with the configured code. The cookie applies only to unprefixed paths. Unknown, malformed or unchanged choices produce no redirect.

Both links and redirects match preferences case-insensitively, looking for an exact match first and then the first configured locale with the same primary language. An unsupported language returns `null`. The application decides which routes participate and handles cookies and HTTP responses.

Use a path beginning with `/` and up to 2,048 characters. Segments and link fragments accept ASCII letters, digits and `-._~`. Repeated slashes, dot segments, double language prefixes, percent escapes, query strings and other invalid inputs return `null`. Pass the path without a fragment to the redirect and language selectors.

## Messages

`translate(messages, key, locale, fallback: "en", values: null, count: null)` reads a table of messages for each locale. It tries the exact locale, then the fallback code, then returns the key unchanged. An empty translation is valid. Invalid tables or non-string, non-null messages fail with `LocaleError`.

A key such as `cart.items` also reads a nested table. With `count`, a message may be a table of plural forms, and `{count}` is written for the language of the message:

```kscript
import "kscript/i18n" as i18n

let messages = {
    en: {cart: {items: {one: '{count} item', other: '{count} items'}}},
    ru: {cart: {items: {one: '{count} товар', few: '{count} товара', many: '{count} товаров'}}}
}
echo i18n.translate(messages, "cart.items", "en", count: 1)    // "1 item"
echo i18n.translate(messages, "cart.items", "en", count: 1250) // "1,250 items"
echo i18n.translate(messages, "cart.items", "ru", count: 3)    // "3 товара"
```

Use single-quoted strings for literal `{name}` slots. Missing values leave slots intact. Substituted values are converted to text once and never scanned for further slots. Escape the result for its destination when rendering HTML.

### Files of messages

`messages` reads every locale at once, from the JSON text of each file or from maps. Run it with `--read .`.

```text
import "kscript/io" as io

let words = i18n.messages({en: io.readText("locales/en.json"), fr: io.readText("locales/fr.json")})
echo words->text("cart.items", "fr", count: 3)
```

```kscript
import "kscript/i18n" as i18n

let words = i18n.messages({en: '{"hello": "Hello", "bye": "Bye"}', fr: '{"hello": "Bonjour"}'})
echo words->text("hello", "fr-CA")   // "Bonjour"
echo words->missing("fr")            // ["bye"]
```

| Call | Gives |
| --- | --- |
| `words->text(key, locale, count, values)` | As `translate`. `fr-CA` without a file takes `fr`, then the fallback |
| `words->missing(locale)` | The keys that the fallback has and this locale lacks. Check in a test that it is empty |

`messages(files, fallback: "en")` fails with `LocaleError` for a name that is no locale code, text that is not a JSON object, or a fallback without a file.

A form that a table leaves out uses `other`. `count` needs one of the [languages below](#languages). `plural(count, locale)` gives the form itself, for a whole number: `one`, `few`, `many` or `other`.

## Numbers, money and words

```kscript
import "kscript/i18n" as i18n

echo i18n.number(1234.5, "de")                // "1.234,5"
echo i18n.number(1234.5, "en", decimals: 2)   // "1,234.50"
echo i18n.percent(0.256, "fr")                // "26 %"
echo i18n.money(GBP1234.50, "en")             // "£1,234.50"
echo i18n.money(EUR9.50, "de")                // "9,50 €"
echo i18n.money(JPY1235, "en")                // "¥1,235"
echo i18n.ordinal(23, "en")                   // "23rd"
echo i18n.list(["Ann", "Bob", "Cy"], "en")    // "Ann, Bob and Cy"
echo i18n.list(["Ann", "Bob"], "es", either)  // "Ann o Bob"
echo i18n.timeAgo(3h, "en")                   // "3 hours ago"
echo i18n.timeAgo(-2d, "fr")                  // "dans 2 jours"
echo i18n.longDuration(1h30m, "en")           // "1 hour, 30 minutes"
echo i18n.fileSize(1400000, "fr")             // "1,4 Mo"
echo i18n.fileSize(1400000, "en", binary)     // "1.3 MiB"
echo i18n.longDate("2026-12-03", "de")        // "3. Dezember 2026"
echo i18n.fullDate("2026-12-03", "fr")        // "jeudi 3 décembre 2026"
echo i18n.shortDate("2026-12-03", "en-US")    // "12/3/26"
```

| Call | Rule |
| --- | --- |
| `number(value, locale, decimals: null)` | As many decimals as the number has, up to 10, or exactly `decimals` (0 to 15) |
| `percent(fraction, locale, decimals: 0)` | 1 is 100% |
| `money(amount, locale)` | Takes `money`. The currency sets the decimals: 0 for JPY, 2 for GBP, 3 for KWD |
| `ordinal(value, locale)` | The masculine form where a language has genders |
| `list(items, locale, either)` | "and", or "or" with `either`. English has no comma before the last word |
| `timeAgo(age, locale)` | `age` is the time now less the time it happened, so a time ahead is negative. Rounds to one unit: `now` below 45 seconds, hours from 45 minutes, days from 22 hours, weeks from 7 days, months from 28 days, years from 320 days |
| `longDuration(span, locale)` | Days, hours, minutes and seconds, to the nearest second |
| `fileSize(bytes, locale, binary)` | Steps of 1,000, or 1,024 with `binary`. One decimal below 10. A negative size fails with `LocaleError` |
| `shortDate(date, locale)`, `mediumDate`, `longDate`, `fullDate` | A `YYYY-MM-DD` date as `03/12/2026`, `3 Dec 2026`, `3 December 2026` or `Thursday, 3 December 2026`. `null` when it does not exist. ⚠️ `en-US` puts the month first |
| `shortTime(time, locale)` | `HH:MM` or `HH:MM:SS` as `16:05`, or `4:05 PM` in `en-US`. `null` when it is no time |

- A half rounds away from zero, on the digits the number prints. Money is never turned into a float, so no amount loses a penny.
- A value that shows as zero has no minus.
- Spaces inside a number, and before `€` or `%`, do not break across lines. They are not the plain space, which matters when you compare text.
- Escape the result when rendering HTML, as with any text.

### Languages

`de`, `en`, `es`, `fr`, `it`, `ja`, `pt`, `ru` and `zh`, with any subtags. Another locale fails with `LocaleError`. The number rules, currency signs and words follow the language's data in Unicode CLDR 48.

| Regions with their own numbers or money | Example |
| --- | --- |
| `de-AT`, `de-CH`, `de-LI`, `fr-CH`, `it-CH` | `CHF 12'345.50` in `de-CH`, `CHF 12.345,50` in `de-AT` |
| `en-IN`, `en-ZA` | `₹12,34,567.00` in `en-IN`, `R 1 234,50` in `en-ZA` |
| `en-AU`, `en-CA`, `en-NZ`, `en-SG` | `$5.00` is the local dollar, and `US$5.00` is the American one (`USD 5.00` in Australia) |
| `en-GB` and English in most other countries | `US$5.00` and `JP¥1,235`, where `en` writes `$5.00` and `¥1,235` |
| `es` in the Americas | `1,234.50` in Mexico, `1.234,50` in Argentina |
| `fr-CA`, `fr-LU`, `fr-MA` | `5,00 $ US` in `fr-CA`, `1.234,50 €` in `fr-LU` |
| `pt-PT` and Portuguese outside Brazil | `1234,50 €` |
| `zh-Hant`, `zh-TW`, `zh-HK`, `zh-MO` | `3 小時前`, and `¥5` is yen, where `zh` writes `¥5.00` for yuan |
| `zh-SG` | `$5.00` is the local dollar, and the yuan is `CN¥5.00` |

Any other region follows its language. English in Germany, for example, still writes `1,234.50`. Words follow the language too, so Mexico reads `dentro de 2 meses` and Hong Kong `1 天前`. A currency without a sign in that language is written as its code, such as `CHF 12.50`.

Italian, and Spanish and Portuguese in Europe, leave four digits together: `1234,50 €` in `es`, but `12.345,50 €`.

⚠️ Not covered: other date styles, time zones, names of currencies, languages and countries, ordinals in the feminine, and reading text such as `1.234,50` back into a number.

## Checks

Run the [unit cases](src/i18n.test.kscript) and [locked application checks](../../tests/i18n.py) from the repository root. The standalone build needs Rust and a native linker.

```sh
kscript test libraries/kscript-i18n
python3 -B tests/i18n.py /path/to/kscript
```

## A folder of translations and a default language

Keep the messages in a file of the project and the language in a [setting](https://github.com/orimovo/kscript-lang/blob/main/docs/settings.md):

```kscript
import "kscript/i18n" as i18n
import "kscript/io" as io
import "kscript/settings" as settings

settings Language(prefix: "app") {
    locale: string = "en"
}

let messages: map = io.readText("translations/messages.json")->parseJson()
echo i18n.translate(messages, "hi", Language.locale)
```

| To change the language | Do |
| --- | --- |
| For the project | `"settings": {"app": {"locale": "de"}}` in `kscript.json`, or `APP_LOCALE=de` in `.env` |
| For one run | `APP_LOCALE=de kscript run main.kscript --read . --read-env APP_LOCALE` |
