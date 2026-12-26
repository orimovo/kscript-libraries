# N2, bunch A4: migrations, seeders and connections

## 09-116: a test case that saves nothing

- `->undone()` of `kscript/sql` runs a test case in one database transaction and always undoes it.
- A call to another service inside throws `InTransaction`, also when the case catches it. `limit` above 30s is `SqlError`.
- Test: `tests/atomic.py` (`UNDONE`), SQLite and PostgreSQL.

## Gaps

- A case that calls `app.get` of `kscript/test-app` cannot be undone: the compiler refuses the whole file (`KS_GRANT`).
- A migration inside an undone case is refused, so tables are made in `beforeEach()`.
- Each test file still migrates its own database.
