# kscript/sql

Use the host-enabled CLI and the optional `kscript-services` executable. A service worker holds one application database connection and caches up to 64 prepared statements. SQLite and PostgreSQL support the same binding and transaction API.

## Configure the application

Place the reviewed packages in the application directory and declare them in `kscript.json`. Add the ORM only when using [models](../kscript-orm/README.md).

```json
{
  "schemaVersion": 1,
  "dependencies": {
    "kscript/service": { "path": "kscript-service" },
    "kscript/sql": { "path": "kscript-sql", "service": true },
    "kscript/orm": { "path": "kscript-orm", "service": true }
  }
}
```

In a private directory place `kscript-services.json` beside the service binary. Use mode 0600 for the configuration and SQLite file on Unix. A fresh database is created on first use. Keep the identity and queue databases separate.

```json
{"database":"/absolute/private/path/app.db"}
```

Alternatively use a `postgresql://` URI with a numeric loopback address or a percent-encoded absolute Unix socket directory. For example, `postgresql://app@%2Fvar%2Frun%2Fpostgresql/app?sslmode=disable` selects a Unix socket. Remote connections and TLS are unsupported. Use a dedicated database and a least-privilege role with access to the public schema. Keep passwords out of application source, arguments and logs.

```sh
kscript lock main.kscript
kscript run main.kscript --service /absolute/path/kscript-services --locked
kscript build main.kscript --out app --locked
./app --service /absolute/path/kscript-services
```

Review all code granted service access. This is a trusted SQL interface with the authority of the configured database role. Never forward an HTTP field as SQL, an identifier or a migration.

## Bound values and migrations

````kscript
import "kscript/sql" as sql

sql v1 {
    up(```sql
    CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT UNIQUE NOT NULL)
    ```)
    down("DROP TABLE books")
}
let plan = [v1]
if not sql.migrate(plan).ok => throw ExampleError "Migration failed"
if not sql.verify(plan).ok => throw ExampleError "Schema verification failed"
let saved = sql.execute("INSERT INTO books (id, title) VALUES ($1, $2)", params: [1, "O'Brien"])
if not saved.ok or saved.affected != 1 => throw ExampleError "Unable to save book"
let rows = sql.query("SELECT title FROM books WHERE id=$1", params: [1])
if not rows.ok or rows.rows[0].title != "O'Brien" => throw ExampleError "Book lookup failed"
````

A migration block is named after its version: `v1` to `v256`, with no leading zero. Each `up` or `down` child adds one statement in order. A `sql` fence is plain text, so it may span lines and end with one semicolon. Put each statement in its own child. The block builds the same value as `sql.migration(1, [...], ["DROP TABLE books"])`, which stays available for this prerelease, and both forms share checksums. The checksum covers the indentation and line endings inside a fence, so never re-indent an applied migration and keep its file in LF line endings, or `verify` reports `stale_schema`.

Use one statement per string. Bind consecutive `$1`, `$2` parameters. The provider supports integers, finite floats, booleans, text and null. KScript email, UUID, handle, IP and slug parameters become canonical text. SQLite returns booleans as integers. Use explicit casts for PostgreSQL parameters with no inferred type, and cast unsupported result types such as timestamps or numeric to text. Select distinct, nonempty column names. Each statement accepts at most 256 parameters and 64 KiB of SQL. A service frame fits 1 MiB and 8,192 fields, including headers. Limit and page larger queries.

Use `query` for SELECT and `execute` for INSERT, UPDATE or DELETE without RETURNING. The provider rejects embedded semicolons, leading comments and transaction control. SQLite also uses a restricted function list and denies extension loading, attachments, PRAGMAs, triggers and virtual tables.

```kscript
let result = sql.transaction([
    sql.statement("UPDATE books SET title=$1 WHERE id=$2", params: ["Book one", 1]),
    sql.statement("INSERT INTO books (id, title) VALUES ($1, $2)", params: [2, "Book two"])
])
if not result.ok or result.affected != 2 => throw ExampleError "Unexpected number of affected rows"
```

A transaction accepts 1–128 writes. The service commits all writes or rolls them back together on error. An update that matches zero rows succeeds. Inspect `ok` and `code` before using results. Codes include `sql_bind`, `sql_constraint`, `sql_columns`, `sql_limit`, `sql_busy`, `sql_type`, `invalid_sql` and `sql_error`. A transport failure after a commit can leave its outcome unknown. Use a unique operation identifier before retrying writes.

Run migrations as a deployment step. Number the full plan consecutively from 1. Each version has 1–64 up statements and 1–64 down statements. The service serializes migrations, verifies SHA-256 checksums of both directions and applies any pending versions atomically. Repeating the same plan is safe. Call `sql.verify(plan)` before serving traffic and stop on `stale_schema`. Verification checks the complete version history and a schema fingerprint. SQLite fingerprints the stored schema definitions. PostgreSQL covers public columns, indexes and constraints. It does not check routines, privileges or row contents.

With a backup in place, `sql.rollback(plan)` reverses the final applied version and checks that the prior fingerprint is restored. Supply the reduced plan for another rollback. Schema checks cannot restore lost data. Each database has one history in `_kscript_migrations`.

See the [locked VM and standalone tests](../../tests/storage.py) and [shared database cases](../../tests/storage.test.kscript). Set `KSCRIPT_TEST_POSTGRES` to a disposable local test database to include PostgreSQL.
