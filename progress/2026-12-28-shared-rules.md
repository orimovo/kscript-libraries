# Rules that several models share

Parity row 09-013. `kscript/orm` exports `Shared`, which holds `unique`,
`index` and the hooks, and a header takes it as `shared:`. Fields and defaults
come from an interface as before. A key stays in each model's header.

`tests/storage-shared.test.kscript` runs it on SQLite, PostgreSQL, MySQL and
MariaDB.
