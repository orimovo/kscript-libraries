# A wrong stored value in a list, record or enum is an error a program catches

26 December 2026. `kscript/orm` 0.1.0-rc.36. Needs the compiler with the `fits` member of `FieldType`. An older compiler reads as before.

| Change | Test |
| --- | --- |
| A stored value that does not fit its declared type now ends `find`, `rows`, `fromSql`, `pluck`, `pick` and `distinct` with `Unavailable`, code `schema_mismatch`. Before, they ended with `KS_TYPE` or `KS_ENUM`, and `pluck` handed the value out | `tests/storage-checked.test.kscript` |
| The error names the field and the row (`path`, `row`), never the stored value | same |
| A field called `k` or `n` keeps its own order in `pluck`, `countBy` and the other grouped figures. The query gave its own columns those names | `tests/storage-queries.test.kscript` |

| ⚠️ Good to know | |
| --- | --- |
| `message` and `row` hold the key of the row | a private text used as the key reaches logs |
| `create` or `update` of a record that cannot be read back throws after the row is written | a retry inserts twice |
