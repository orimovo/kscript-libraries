# The settings of a sidecar are ones that kscript-services accepts

`kscript/run` and the providers gave `database.connections`, `search` and `storage.s3`, which `kscript-services` refuses. They now give its own lines.

## Breaking changes

- `settings` of the Postgres, MySQL and MariaDB providers and of `kscript/run`: `database` is one address. On this machine it holds `PASSWORD` for you to fill in. In Docker it has no password, with `databasePasswordFile` and `privateNetwork`.
- `kscript/run` with Redis or Valkey: `redis`, in the same way. It no longer gives `cache`, `queue` or `auth`, which were never read.
- Meilisearch: `origins`. RustFS: `buckets`, with the key and secret to fill in. Both give nothing for a program in Docker.
- `kscript/run` 0.11.0 and the five providers 0.2.0.

## Not yet

- `kscript-services` does not speak to MySQL or MariaDB.
- A server beside the program in Docker is not asked over plain HTTP by name.
- `kscript --service` gives the provider no variables, so `secretEnv` cannot serve a sidecar there.
