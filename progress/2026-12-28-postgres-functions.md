# Function bodies on PostgreSQL (09-107)

A migration that the operator runs takes `CREATE OR REPLACE FUNCTION` with a body, so PostgreSQL has triggers too. See [kscript/migration](../libraries/kscript-migration/README.md#functions-and-triggers-on-postgresql). `kscript-services` 0.1.0-rc.51.

Checked on PostgreSQL 17 and SQLite: `schema_objects` tests and `tests/database_command.py`.

Still partly done: a program's `database.migrate()` makes no view, trigger or function, so a built migration program cannot deploy them.
