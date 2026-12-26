# A wrong stored list of records is an error a program catches

26 December 2026. `kscript/orm` 0.1.0-rc.34.

| Change | Test |
| --- | --- |
| `[7]` stored in a `list<Tag>` field ended `find`, `rows` and `fromSql` with `KS_TYPE`, and `pluck` handed the value out. Each now throws `Unavailable`, code `schema_mismatch` | `tests/storage-fields.test.kscript` |
| The error names the field and the row (`path`, `row`), never the stored value. `pluck` checks every value as the other reads do | same |

Left, and needing the compiler: an item of the right outer type that is still wrong (a text that is no enum case or no record, a record with other fields) still ends with `KS_TYPE`. A library is not told whether a list holds records or enums, nor their fields.
