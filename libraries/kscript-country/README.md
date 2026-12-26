# kscript/country

Countries, languages and telephone numbers, for address forms and language menus. No right is needed.

```kscript
import "kscript/country" as country

let uk = country.find("GB")
echo uk?.name                                     // United Kingdom
echo uk?.flag                                     // 🇬🇧
echo uk?.alpha3                                   // GBR
echo uk?.currency                                 // GBP

echo country.locale("fr-CA")?.name                // French (Canada)
echo country.locale("fr-CA")?.ownName             // Français

let phone = country.phone("020 7946 0958", country: "GB")
echo phone?.number                                // +442079460958
echo phone?.national                              // 2079460958
echo phone?.link                                  // tel:+442079460958
```

| Call | Gives |
| --- | --- |
| `find(code)` | `Country?` for two or three letters: `code`, `alpha3`, `name`, `flag`, `currency`, `callingCode` |
| `all()` | The 249 countries of ISO 3166 and Kosovo (`XK`), by code |
| `locale(code)` | `Locale?` for `fr`, `fr-CA`, `zh-Hant-TW`, `es-419`: `code`, `language`, `script`, `region`, `name`, `ownName` |
| `languages()` | Every language of two letters, for a menu |
| `phone(text, country:)` | `Phone?` with `number`, `countryCode`, `national`, `link`, `countries` |

| Rule | Detail |
| --- | --- |
| Names | In English. `ownName` is the language's own name, without the region |
| Currency | The ISO code. `money` holds only some, see [kscript/money](../kscript-money/README.md) |
| Numbers | Start with `+` or `00`, or give `country`. The length is 7 to 15 digits. Nothing asks whether the number is in use |
| Tables | `tools/generate.py` writes them from ICU, CLDR and ITU-T E.164 |
