# KScript services

One optional executable provides access to resources selected by the operator. KScript applications use typed packages. Programs that do not call a service need neither the binary nor a service process.

## Install a provider

Choose the matching `kscript-services-{linux,macos,windows}-{x64,arm64}` asset from the [catalogue release](https://github.com/orimovo/kscript-libraries/releases). Windows executables end in `.exe`. Verify the file against the release checksum and use the [pinned verifier](../registry/README.md) for signed catalogues. Store it in a private, administrator-controlled directory. On Unix grant the owner execute permission. Keep configuration, executable and databases outside script write grants. On Windows restrict their ACLs to the service account and administrators.

Create `kscript-services.json` alongside that executable. Use a private directory, mode 0700 on Unix, and a regular file, mode 0600. Keep the database files private and separate. Start with an empty JSON object and add only what this app needs. A notebook configuration might contain these paths.

```json
{
  "database": "/srv/notebook/data/notes.sqlite",
  "identity": "/srv/notebook/data/accounts.sqlite",
  "crypto": true
}
```

| Property | Authority |
| --- | --- |
| `database` | [SQL](../libraries/kscript-sql/README.md) and [typed models](../libraries/kscript-orm/README.md) for a private SQLite file or local PostgreSQL role |
| `identity` | [Accounts and sessions](../libraries/kscript-auth/README.md) in their own SQLite file |
| `jobs` | [Persistent job queue](../libraries/kscript-queue/README.md) in its own SQLite file |
| `origins` | Array of exact [HTTP client origins](../libraries/kscript-client/README.md) |
| `crypto` | Set to true for [password hashing and random tokens](../libraries/kscript-crypto/README.md) |
| `desktop` | Explicit local [Linux display](../libraries/kscript-desktop/README.md) for short, public dialogs |

The service rejects unknown configuration fields, disabled operations and nonempty untagged SQLite databases. Protect PostgreSQL with a dedicated least-privilege role. Every trusted service library can use **all** enabled operations. Keep unrelated trust domains in separate applications and providers.

## Invoke the provider

Install `kscript/service@rc` and the packages you need from the matching preview catalogue. Select each trusted wrapper explicitly with `"service": true` in the application's dependency record. Run `kscript lib get` after reviewing the manifest. The [notebook](../examples/notebook/README.md) shows the full setup.

```sh
kscript lock main.kscript
kscript tree main.kscript --why kscript/auth --locked
kscript run main.kscript --service /srv/notebook/bin/kscript-services-linux-x64 --locked
```

Each active worker reuses a private subprocess and its database connections. The process receives no command arguments, environment credentials or service path from the script. The runtime passes UTF-8 fields over bounded pipes. A failed exchange retires that connection without replay. Never assume that a timed-out operation rolled back. Use idempotency keys and check persisted state before retrying writes. Monitor the combined memory of the app and its workers, including password hashing, database caches and native dialogs.
