# Stylesheets with loops, choices and theme data (bunch A9)

`kscript/style` 0.1.0-rc.8. No right added.

| Row | What | Test |
| --- | --- | --- |
| 07-065 | `rule(selector, declarations, minWidth:)`: loops, choices and variables are the script's own | `style.test.kscript` testRulesFromLoopsAndChoices, testRuleInAScreenWidth; README example `style:2` |
| 07-066 | `properties(theme)` for data read from a JSON file, no `--exec` | testThemeData; `style:2` serves a `theme.json` |
| 07-078 | A route answers the text of `kscript make css` with `routes.text(css, type: "text/css")`; worked before, now shown | `style:2` checks the type |

| Note | Detail |
| --- | --- |
| Input | `rule` reuses the selector and value checks of `compile`; new: `:root` and `--name`. `compile` is unchanged (testRuleRefuses) |
| Still open | 07-064: `kscript css` writes `{$gap * 2}` out unchanged (compiler). 07-075, 07-013, 07-079 (compiler) |

Check on macOS with a KScript of main bd80185f: `kscript test libraries/kscript-style` (7 passed) and the README examples `style:1`, `style:2`.
