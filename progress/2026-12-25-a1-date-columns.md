# A1: date and datetime columns

25 December 2026. Row 09-005 of plans/parity in kscript-lang.

| Change | Where |
| --- | --- |
| A model field may be a `date` or a `datetime`: a text column, compared in the order of time | kscript/orm |
| `sql` sends both as text | kscript/sql |

| Every read gives the type back, also `max`, `min`, `pluck`, `distinct`, the groups and lists of dates | kscript/orm |
| A stored text that is no date throws `Type` with the field (`path`) and the row (`row`) | kscript/orm |

It needs the compiler change in kscript-lang that adds the types with `toDate()` and `toDateTime()`. On an older compiler the libraries work as before, for models without dates. `tests/storage-dates.test.kscript` is not skipped there: it fails. Run: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-dates.test.kscript`.
