# A password field for kscript/orm (09-008)

`password: hidden string(hashed)` keeps an Argon2id hash and never the text. It is library code: the
compiler already passes a field flag that the ORM declares, so the binary does not change. An older
`kscript/orm` refuses the flag with `KS_ARGUMENT`, so none keeps the text in its place.

- `kscript/orm` 0.1.0-rc.41 asks `crypto.hashPassword` itself and so depends on `kscript/service`,
  which every program with the ORM already names for `kscript/sql`. It needs no new grant in the
  program. The service needs `"crypto": true`.
- `tree --why kscript/service` now answers through `kscript/orm`, the shorter chain.
  `tests/storage.py` expects it.
- `tests/storage-hashed.test.kscript` passes on SQLite and PostgreSQL, on the VM and standalone.
  Not run: MySQL, MariaDB, Windows, macOS.
- Written SQL is not covered. See [the README](../libraries/kscript-orm/README.md#hashed-fields),
  also for what a hash does not protect.
