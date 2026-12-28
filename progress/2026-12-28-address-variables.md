# Server addresses from variables (15-062, 15-063)

Every address of a server in `kscript-services.json` takes `{"variable": NAME}`, when `passVariables` lists the name: `database`, `databases`, `identity`, `identitySessions`, `redis`, `redisNamed`, `jobs`, `jobsNamed` and `shared.url`. Nothing is read unless a setting names it. See [the services README](../services/README.md#an-address-from-a-variable).

A value that is no server address of the right kind is refused, so it can never be taken for a file.

Checked on Linux with `cargo test --locked --manifest-path services/Cargo.toml` (415 passed, 24 ignored, which need servers). Not run: a live server through a variable.
