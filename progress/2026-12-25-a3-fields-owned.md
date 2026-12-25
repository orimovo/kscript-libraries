# A3: JSON fields, unique sets, indexes, written SQL rows, owned rows

25 December 2026. Rows of plans/parity in kscript-lang. Built on the branch of the first A3 batch.

| Row | Change | Test |
| --- | --- | --- |
| 09-006 | `list<..>`, `map` and struct fields, kept as JSON text | `tests/storage-fields.test.kscript` |
| 09-021, 09-022 | `unique:` and `index:` in a model header; kscript/database makes them | same |
| 09-084 | `fromSql`: written SQL read as records with relations | same, `tests/written_sql.py` |
| 08-071, 09-033 | `with [orm.Owned]`, `ownedBy`, `anyOwner` | `tests/storage-fields.test.kscript` |

## Checked here

On macOS arm64 with KScript 0.17.0: every `storage-*` test on SQLite and PostgreSQL 17 (VM and standalone), `orm_queries`, `orm_sql`, `database_command`, `migration`, `form_asks`, `written_sql` and the eight examples of the ORM README. Linux and Windows run in CI.

## Gaps

| Gap | Why |
| --- | --- |
| A bare `Model.Id` knows no owner field of another name than `owner` | The compiler gives a library only the table and key. A `BelongsTo` relation gives the name |
| A list for `IN` in written SQL is still numbered by hand | The text must be the one written in the program |
| A `list<..>` field takes no default in a model | KS_CONST in 0.17.0 |
| `rows[0].author->one()` stops with KS_METHOD | A compiler gap in 0.17.0: a loop works |
