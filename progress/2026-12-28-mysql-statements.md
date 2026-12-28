# MySQL and MariaDB: statements and migrations

`kscript-services` 0.1.0-rc.46 takes a `mysql://` or `mariadb://` database for `sql.query`, `sql.execute`, `sql.executeReturning`, `sql.transaction`, `atomic` and the migration operations. `kscript/migration` renders for `mysql`, `sql.dialect` and the table listings know it, `kscript db` works, and so do typed models.

The service rewrites what MySQL writes another way (`$1`, some casts, `length`, `NULLS LAST`, `IS NOT DISTINCT FROM`, `DEFAULT VALUES`), so the libraries keep one SQL text. `kscript/orm` writes and reads back inside `atomic`.

`tests/storage.py`, `tests/claim_race.py` and `tests/migration.py` take `KSCRIPT_TEST_MYSQL`. Part 1 of the branch `services` job runs them on MariaDB; MySQL 8.4 is checked by hand. All typed-model files pass on MariaDB 11.8 and MySQL 8.4, apart from two that test what only SQLite and PostgreSQL have.

These servers commit each schema statement by itself. A plan is therefore applied version by version, each recorded when all its statements ran. A dry run runs no migration statement, and a refused loss stops before the statement. SQLite and PostgreSQL are unchanged.

Checked on MariaDB 11 and MySQL 8.4, with `cargo test mysql -- --ignored` and the variables named in `services/src/storage/tests_mysql.rs`. The `companion-linux` job runs a pinned MariaDB 11.8 beside it for these. MySQL 8.4 is checked by hand only.

The program grows by about 3.2 MB on Linux x64.

`tests/migration.py` takes `KSCRIPT_TEST_MYSQL` for the whole migration suite. Run by hand on MariaDB 11.8 and MySQL 8.4.

From `kscript-services` 0.1.0-rc.49, release note: on MySQL and MariaDB, hand-written SQL that makes a text safe by doubling its quotes is no longer safe, as a backslash starts an escape there. Bind values.

Owners (`orm.Owned`) are compared byte for byte, and the tables and sessions use collations without padding. Before that, `bob `, and on a create also `BOB` and `bób`, passed for `bob`.

On MySQL and MariaDB, what an `->atomic()` function reads stays locked until it ends, and `claim` gives each row to one caller. Versions before 0.1.0-rc.49 did not keep this for reads made before the first write. The service turns MariaDB's `innodb_snapshot_isolation` off, so that a writer waits for another one, as on MySQL and PostgreSQL, and is not refused.
