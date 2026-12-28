# MySQL and MariaDB: statements and migrations

`kscript-services` 0.1.0-rc.44 takes a `mysql://` or `mariadb://` database for `sql.query`, `sql.execute`, `sql.executeReturning`, `sql.transaction`, `atomic` and the migration operations. `kscript db`, `kscript/migration` and typed models follow.

These servers commit each schema statement by itself. A plan is therefore applied version by version, each recorded when all its statements ran. A dry run runs no migration statement, and a refused loss stops before the statement. SQLite and PostgreSQL are unchanged.

Checked on MariaDB 11 and MySQL 8.4, with `cargo test mysql -- --ignored` and the variables named in `services/src/storage/tests_mysql.rs`. The `companion-linux` job runs a pinned MariaDB 11.8 beside it for these. MySQL 8.4 is checked by hand only.

The program grows by about 3.2 MB on Linux x64.
