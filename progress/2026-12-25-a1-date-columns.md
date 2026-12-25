# A1: date and datetime columns

25 December 2026. Row 09-005 of plans/parity in kscript-lang.

| Change | Where |
| --- | --- |
| A model field may be a `date` or a `datetime`: a text column, compared in the order of time | kscript/orm |
| `sql` sends both as text | kscript/sql |

It needs the kscript-lang branch `feat/a1-date-types`. On an older compiler the libraries work as before and `tests/storage-dates.test.kscript` is skipped. Run: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-dates.test.kscript`.
