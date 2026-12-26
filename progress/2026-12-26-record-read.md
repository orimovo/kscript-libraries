# A wrong stored value in a list, record or enum is an error a program catches

26 December 2026. `kscript/orm` 0.1.0-rc.36. Needs the compiler with the `fits` member of `FieldType`. An older compiler reads as before.

| Change | Test |
| --- | --- |
| A stored value that does not fit its declared type now ends `find`, `rows`, `fromSql`, `pluck`, `pick` and `distinct` with `Unavailable`, code `schema_mismatch`. Before, they ended with `KS_TYPE` or `KS_ENUM`, and `pluck` handed the value out | `tests/storage-checked.test.kscript` |
| The error names the field and the row (`path`, `row`), never the stored value | same |
