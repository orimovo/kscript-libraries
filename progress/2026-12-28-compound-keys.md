# A key of several columns

Parity row 09-099. `orm Name(key: ["a", "b"]) { .. }` makes those columns the
primary key. `find`, `update` and `delete` take them as a map, `save`, `create`,
reads, counts and ordering use all of them, and `database.tables` makes the
constraint. Such a model has no `orm.Id`, no relations, no `claim` and no
route binding, and another model does not link to it.

`tests/storage-keys.test.kscript` passes on SQLite, PostgreSQL, MySQL and
MariaDB.
