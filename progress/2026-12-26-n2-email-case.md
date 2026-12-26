# Email columns ignore letter case (09-009)

26 December 2026. Libraries only. Row of plans/parity in kscript-lang: 09-009.

| Change | Test |
| --- | --- |
| `where`, `findBy`, `askFree`, `askExists` on an `email` field compare `lower(..)`; the address stays as typed | `tests/storage-email.test.kscript` |
| `unique` and `index` over an email column are over `lower(..)`; migrations have `unique(.., lower: [..])` | same, `migration.test.kscript` `testLowerCaseIndexes` |
| `db make` writes the change for an existing table; `db migrate` stops on two spellings and names the rows by key | `tests/database_command.py` `emails` |
| `sql.indexes` lists such an index with its columns, on both databases | `tests/storage-email.test.kscript` |

An email key is compared exactly. Under SQLite `lower` folds A to Z only.
