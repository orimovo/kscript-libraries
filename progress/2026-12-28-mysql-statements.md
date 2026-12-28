# MySQL and MariaDB: statements

`kscript-services` 0.1.0-rc.44 takes a `mysql://` or `mariadb://` database for `sql.query`, `sql.execute`, `sql.executeReturning`, `sql.transaction` and `atomic`. Migrations and typed models follow.

Checked on MariaDB 11 and MySQL 8.4, with `cargo test mysql -- --ignored` and the variables named in `services/src/storage/tests_mysql.rs`. CI has no MySQL server, so it runs only the address rules.

The program grows by about 3.2 MB on Linux x64.
