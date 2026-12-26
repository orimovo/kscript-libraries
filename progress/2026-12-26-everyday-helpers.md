# Everyday helpers: names, picks, Markdown, CSV and shapes

| Package | New | Test |
| --- | --- | --- |
| collections 0.2.0 | Name cases, `combinations`, `permutations`, `deepMerge`, `percentile`, lazy pipelines | src/collections.test.kscript |
| markdown 0.1.0-rc.11 | `escape(text)`, `highlight(code, language)` | tests/markdown-helpers.test.kscript |
| csv 0.3.0 | `Separator.space`, `separatorOf(text, spaces: true)` finds it, `hasHeader(rows)` | src/csv.test.kscript |
| mask 0.2.0 | Shapes, `plot(points)`, `find(.., pad:, most:)` | src/mask.test.kscript |

Checked on macOS arm64 with a release build of kscript-lang `f6f2017e` and with 0.17.0: the four packages' tests and README examples. 0.17.1 itself, Linux and Windows were not run here.

Found on the way:

* 0.17.0 has no match arm with several values, so `highlight` maps its language names through a map first.
* A combination or permutation list over 10,000 items still stops with `KS_VALUE_LIMIT` until KScript drops that limit (kscript-lang #464).

## After the first review

| Fault | Repair |
| --- | --- |
| `space` left a text untouched from 10,000 quote marks | Spaces are counted as one by a pattern, with no list of pieces |
| `separatorOf` answered `space` for files that it read as one column before | Spaces are looked for only with `spaces: true` |
| `md.escape` kept a lone carriage return, which `render` reads as a line break | Read as a line break |
| `md.highlight` in `sh` took the quote before `#` into a mark | The quote starts a string |
| `"userIDs"->snakeCase()` gave `user_i_ds` | The `s` of a plural stays with its capitals |
