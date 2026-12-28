# Server addresses from variables (15-062, 15-063)

Every address of a server in `kscript-services.json` takes `{"variable": NAME}`, when `passVariables` lists the name: `database`, `databases`, `identity`, `identitySessions`, `redis`, `redisNamed`, `jobs`, `jobsNamed` and `shared.url`. Nothing is read unless a setting names it. See [the services README](../services/README.md#an-address-from-a-variable).

A value that is no server address of the right kind is refused, so it can never be taken for a file.

Checked on Linux with `cargo test --locked --manifest-path services/Cargo.toml` (415 passed, 24 ignored, which need servers). Not run: a live server through a variable.

## The list of further databases (09-017)

On a KScript with kscript-lang's `"databases"` list, `tests/named_database.py` and `tests/written_sql.py` write it, and check that an unlisted name is refused. An older compiler skips that part. kscript/sql is 0.1.0-rc.20 for its README.

Release note: a program that uses `sql.on(..)` now has to list its databases beside `kscript/sql` in `kscript.json`, then run `kscript lock`.
