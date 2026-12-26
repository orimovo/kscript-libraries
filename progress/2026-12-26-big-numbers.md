# Whole numbers past int (rows 02-009, 03-048)

| Change | Detail |
| --- | --- |
| `kscript/math` 0.2.0 | `math.big(value)` and `math.Big`: `plus`, `minus`, `times`, `dividedBy`, `remainder`, `power`, `compare`, `text` |
| Limit | 1,000 characters, the minus included: text in, fields loaded from data and results |
| Still open | A bare JSON number past `int` needs the compiler, so 02-009 stays partly |
| `split(fn)` on text (03-056) | A library cannot add it: an exported `split` on text is `KS_METHOD_AMBIGUOUS` with the built-in one |

Checks on macOS arm64: `kscript test libraries/kscript-math` with KScript 0.17.0 and main `f6f2017e`, and a comparison with Python's integers over about 1,800 pairs of up to 499 digits. Not run: Linux, Windows.
