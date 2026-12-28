# The settings of a sidecar are ones that kscript-services accepts

`kscript/run` and the providers gave `database.connections`, `search` and `storage.s3`, which `kscript-services` refuses. They now give its own lines.

## Breaking changes

- `settings` of the Postgres, MySQL and MariaDB providers and of `kscript/run`: `database` is one address. On this machine it holds `PASSWORD` for you to fill in. In Docker it has no password, with `databasePasswordFile` and `privateNetwork`.
- `kscript/run` with Redis or Valkey: `redis`, in the same way. It no longer gives `cache`, `queue` or `auth`, which were never read.
- Meilisearch: `origins`. RustFS: `buckets`, with the key and secret to fill in. In Docker both are asked by name.
- `kscript/run` 0.11.0 and the five providers 0.2.0.

## Plain HTTP to a name

`kscript-services` 0.1.0-rc.46 asks a listed origin or bucket by name over plain HTTP when `privateNetwork` is on. The name must resolve to private or loopback addresses only, checked at each connection, and those addresses are the ones connected to. Private IP addresses written as numbers stay refused.

`allowPlainHttp` in the application's `kscript.json` names buckets or exact origins that are asked over plain HTTP with neither rule. The host records it in the lock, passes it to the provider as `KSCRIPT_ALLOW_PLAIN_HTTP`, and warns for each entry. Both need a security review.

## Release note

`kscript/run` turns `privateNetwork` on for a Docker setup with Meilisearch or RustFS. That also allows Redis and PostgreSQL without TLS on private addresses of that network. Buckets on one origin share what `allowPlainHttp` gives.

## Not yet

- `kscript-services` does not speak to MySQL or MariaDB.
- `allowPlainHttp` needs the compiler of the branch `feat/k7-data`, or a release after 0.18.0.
- `kscript --service` gives the provider no variables, so `secretEnv` cannot serve a sidecar there.
