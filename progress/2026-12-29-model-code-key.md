# A code or a text as the ID of a model

`orm.Code` is the third key type, beside `orm.Id` and `orm.Uuid` (parity 09-130): `orm Country(key: "code") { code: orm.Code }` declares `Country.Id`, so other models link to it. `kscript/orm` 0.1.0-rc.47. Test: `tests/storage-code.test.kscript`, on SQLite and PostgreSQL 16, skipped on 0.20.0. MySQL was not run.
