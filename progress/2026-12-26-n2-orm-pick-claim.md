# ORM: several columns at once, and claims

26 December 2026. Rows of plans/parity in kscript-lang: 09-052, 09-068, 09-032.

| Change | Test |
| --- | --- |
| `Book->pick([.title, .pages])`, `unique: true` | `tests/storage-queries.test.kscript` |
| `Task->where(..)->claim(n, ..)`: changes and gives rows back in one statement, `SKIP LOCKED` on PostgreSQL | same |

## Checked here

On macOS arm64 with the KScript of kscript-lang bd80185f: `storage-queries` on SQLite and PostgreSQL 17, and the README example. Four processes claimed 150 rows at once on both databases: each row was taken once. That check is not in CI.

## Guest rows (09-032)

`Note->ownedBy(guest.id)->handOver(user.subject)` moves a guest's rows to the account. Tested in `storage-queries` on SQLite and PostgreSQL. The owner comes from the program, never from the request body.
