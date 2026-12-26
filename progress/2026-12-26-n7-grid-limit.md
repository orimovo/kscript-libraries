# N7: a large table as text ends with TooLarge (12-037)

A table with a line between rows could pass the size check of `toText()` and then stop the program with `KS_VALUE_LIMIT`, which nothing catches. Found in the security read of #262.

| Cause | Change |
| --- | --- |
| The check counted rows, not the lines between them | It counts both |
| The lines went into the text without the byte check | Each row and the line under it pass the check before they join |
| A row and its line were two of the 10,000 pieces that a list holds, so 5,001 rows of a grid stopped it too | They are one piece |

`document` is 0.4.1. Checked with `python3 -B tests/documents.py /path/to/kscript` on macOS: the new cases in `tests/documents-limits.test.kscript` stopped with the uncatchable error before the change.
