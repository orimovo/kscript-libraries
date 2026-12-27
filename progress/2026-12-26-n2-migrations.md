# N2, bunch A4: migrations, seeders and connections

## 09-116: a test case that saves nothing

- `->undone()` of `kscript/sql` runs a test case in one database transaction and always undoes it.
- A call to another service inside throws `InTransaction`, also when the case catches it. `limit` above 30s is `SqlError`.
- Test: `tests/atomic.py` (`UNDONE`), SQLite and PostgreSQL.

## Rows that already work

| Row | Test |
| --- | --- |
| 15-121, 09-114, 09-109 | `tests/database_command.py` |
| 09-097, 09-131 | `libraries/kscript-migration/src/migration.test.kscript` |
| 09-090, 09-091 | `tests/storage-tables.test.kscript` |
| 09-071 | `tests/storage-fake.test.kscript` |
| 09-115 | `tests/make_files.py` |

Run on 26 December with main kscript 6acc4068 and services da01de15, SQLite and PostgreSQL: all of the above but `make_files.py`, which needs `kscript-fmt` and was left to CI.

## Gaps

- A case that calls `app.get` of `kscript/test-app` cannot be undone: the compiler refuses the whole file (`KS_GRANT`).
- A migration inside an undone case is refused, so tables are made in `beforeEach()`.
- Each test file still migrates its own database.
