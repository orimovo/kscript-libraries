# Email columns ignore letter case (09-009)

26 December 2026. Libraries only. Row of plans/parity in kscript-lang: 09-009.

| Change | Test |
| --- | --- |
| `where`, `findBy`, `askFree`, `askExists` on an `email` field compare `lower(..)`; the address stays as typed | `tests/storage-email.test.kscript` |
| `unique` and `index` over an email column are over `lower(..)`; migrations have `unique(.., lower: [..])` | same, `migration.test.kscript` `testLowerCaseIndexes` |
| `db make` writes the change for an existing table; `db migrate` stops on two spellings and names the rows by key | `tests/database_command.py` `emails` |
| `sql.indexes` lists such an index with its columns, on both databases | `tests/storage-email.test.kscript` |
| `Model->schema(dialect)` holds `unique` and `unique:` for every spelling | same |
| `findBy` takes the address written as asked while a database is not migrated | same |

⚠️ Run `db make` and `db migrate` before serving a database made before the field was an `email`, or by an older `kscript/orm`. Known gap until then: two spellings can be saved, and `where(address:)->updateAll` and `deleteAll` reach both. `database.tables` writes a lower index for an email column in place of `UNIQUE`. Rules of a model still compare exactly.

An email key is compared exactly. Under SQLite `lower` folds A to Z only.

## Views, triggers and full-text search on SQLite (09-107)

The user's yes of 26 December, relayed by Robin: on SQLite, only in a migration that the operator runs. The provider needs the operator's mark, `KSCRIPT_OPERATOR_MIGRATION=1`, which kscript-lang 447 sets. No released `kscript` has it yet, so the row stays unticked.

| Change | Test |
| --- | --- |
| `CREATE`/`DROP` of a view, trigger or fts5 table in a marked migration only; `sql.execute`, queries and transactions refuse them | `services/src/storage/tests_schema.rs` |
| A trigger body may have `;`; SQLite refuses a second statement | same |
| Defensive mode: no statement writes the tables a search table keeps | same |
| `db fresh` drops the views that any migration of the project makes, also one after a seeder; a table with a trigger is still not copied | same, `tests/database_command.py` `seeded_views` |
| `db adopt` compares under the settings, limits and authorizer of the database, one statement at a time; a table may call any function there | same |
| `sql.tables()` leaves out the tables a search table keeps | `tests/database_command.py` `searched` |

One refusal test now uses `fts4` where it used `fts5`. PostgreSQL takes `CREATE VIEW` in a migration as before, and `db fresh` also drops such a view when it reads no table.
