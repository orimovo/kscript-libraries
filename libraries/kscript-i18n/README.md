# kscript/i18n

Choose the language of a page, build a local link or redirect, and translate a message. This [package](src/index.kscript) needs no dependencies or host capabilities. The application supplies the path, preferences and message maps.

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

`translate(messages, key, locale, fallback: "en", values: null)` uses a flat map of string keys for each locale. It tries the exact locale, then the fallback code, then returns the key unchanged. An empty translation is valid. Invalid tables or non-string, non-null messages fail with `LocaleError`.

Use single-quoted strings for literal `{name}` slots. Missing values leave slots intact. Substituted values are converted to text once and never scanned for further slots. Escape the result for its destination when rendering HTML.

## Plurals and dates

```
let forms = {one: "{count} приложение", few: "{count} приложения", other: "{count} приложений"}
let form = i18n.plural(2, "ru")           // "few"
i18n.longDate("2026-12-03", "de")         // "3. Dezember 2026"
```

- `plural(count, locale)` returns the CLDR cardinal form of a whole number: `one`, `few`, `many` or `other`. A message map need not hold every form, so fall back to `other`.
- `longDate(date, locale)` writes a `YYYY-MM-DD` date out. It returns `null` for a date that does not exist.
- Both know `de`, `en`, `es`, `fr`, `it`, `ja`, `pt`, `ru` and `zh`, with any subtags. Another locale fails with `LocaleError`. Fractions, time zones and other date styles are not covered.

## Checks

Run the [unit cases](src/i18n.test.kscript) and [locked application checks](../../tests/i18n.py) from the repository root. The standalone build needs Rust and a native linker.

```sh
kscript test libraries/kscript-i18n
python3 -B tests/i18n.py /path/to/kscript
```
