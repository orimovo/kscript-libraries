# Documents, Markdown and graphs

| Package | Change |
| --- | --- |
| [kscript/markdown](../libraries/kscript-markdown/README.md) | Link definitions, `math:`, and `most:` for texts up to 262,144 characters. The default stays 65,536 |
| [kscript/latex](../libraries/kscript-latex/README.md) | New `check(source, most:)` for up to 262,144 characters. `docblock` stays at 8,192 |
| [kscript/document](../libraries/kscript-document/README.md) | `letter` takes `date: clock.today()` |
| [kscript/graph](../libraries/kscript-graph/README.md) | `fromDrawing`, `layout`, `matches`, `svg` |
| [kscript/mail](../libraries/kscript-mail/README.md) | A test and a README line for a long HTML newsletter |

Every limit ends in an error of the package, never in a limit of the run. `tests/portable.py` tries each Markdown mark at full length.

Checked on KScript 0.17.0:

- `python3 -B tests/portable.py KSCRIPT`
- `python3 -B tests/latex.py KSCRIPT`
- `python3 -B tests/documents.py KSCRIPT`
- `python3 -B tests/graph.py KSCRIPT`
- `python3 -B tests/library_examples.py KSCRIPT`
