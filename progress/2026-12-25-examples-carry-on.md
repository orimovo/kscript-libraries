# The library examples report every package

| Change | Where |
| --- | --- |
| A bad package no longer ends the run. Every bad one is named at the end | `tests/library_examples.py` |
| The last line, `ecosystem-cases`, gives each failure by file, name and code, for the compiler's library check | `tests/library_examples.py` |
| Made-up packages and a made-up `kscript` hold both | `tests/test_library_examples.py` |

## Checks

- `python3 -B tests/test_library_examples.py`

Gaps:

- The compiler's check reads the line only with the `tools/ecosystem.py` change that goes with this. Without it, nothing changes there.
- A crash of the script itself prints no line.
