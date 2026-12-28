# Functions come from the operator (09-107)

Release note: from `kscript-services` 0.1.0-rc.52, a `database.migrate()` that makes a function or a procedure on PostgreSQL fails. Run the migration with `kscript db migrate`. A test cannot make one either, as it has no such mark. Migrations that have run already are not run again.

Checked on PostgreSQL 17: `schema_objects` tests.
