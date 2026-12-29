# A model on a further database (09-017)

`orm Sale(database: "reports")`, `migration ..(database: "reports")` and `kscript db .. --database reports`, under the application's list. Needs the compiler change of the same branch. kscript/sql 0.1.0-rc.21, orm rc.45, migration rc.14, database rc.9.

Checked on Linux with SQLite: `tests/named_model.py`, `storage.py`, `orm_queries.py`, `orm_sql.py`, `database_command.py`, `migration.py`, `written_sql.py`, `named_database.py` and `cargo test` of the services. Not run: PostgreSQL, MySQL, MariaDB, macOS, Windows.
