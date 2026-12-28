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

Alternatively use a `postgresql://` URI with a numeric loopback address or a percent-encoded absolute Unix socket directory. For example, `postgresql://app@%2Fvar%2Frun%2Fpostgresql/app?sslmode=disable` selects a Unix socket. Any other host needs TLS, described below. Use a dedicated database and a least-privilege role with access to the public schema. Keep passwords out of application source, arguments and logs.

To reach PostgreSQL on another host, such as a container on a private network, add `databaseCa` to the service configuration and require TLS in the URI. This needs `kscript-services` 0.1.0-rc.7 or later.

```json
{
  "database": "postgresql://app:password@postgres/app?sslmode=require",
  "databaseCa": "/srv/notebook/postgres-ca.pem"
}
```

`databaseCa` is an absolute path to a PEM file of the authority that signed the server certificate. Like the configuration, it must be a regular file with a single link and, on Unix, mode 0600. Only that authority is trusted. The certificate must name the host used in the URI. The service requires SCRAM authentication with channel binding, so the role needs a SCRAM password. Channel binding needs a server certificate with an ECDSA or RSA (PKCS#1) signature, so Ed25519 and RSA-PSS certificates fail to connect. PostgreSQL 17's `sslnegotiation=direct` is unsupported. Percent-encode `@` and other reserved characters in the password. A missing `sslmode=require`, a socket directory or SQLite together with `databaseCa` is rejected. There is no option to send credentials to another host without TLS, and client certificates and revocation checks are unsupported.

```sh
kscript lock main.kscript
kscript run main.kscript --service /absolute/path/kscript-services --locked
kscript build main.kscript --out app --locked
./app --service /absolute/path/kscript-services
```

Review all code granted service access. This is a trusted SQL interface with the authority of the configured database role. Never forward an HTTP field as SQL, an identifier or a migration.

## MySQL and MariaDB

From `kscript-services` 0.1.0-rc.46, `database` can be a `mysql://` or `mariadb://` address with a user and a database name:

```json
{ "database": "mysql://app:PASSWORD@127.0.0.1:3306/shop" }
```

`query`, `execute`, `executeReturning`, `transaction`, `atomic`, the migration functions, `dialect` (which answers `mysql` for both), `tables`, `columns`, `indexes` and `references` work, and so do [`kscript/migration`](../kscript-migration/README.md#mysql-and-mariadb), `kscript db` and [`kscript/orm`](../kscript-orm/README.md#mysql-and-mariadb). `describe`, `kscript db adopt` and `databasePasswordFile` do not yet.

- Bind with `$1`, `$2` as on the others. `?` works too.
- ⚠️ A backslash in quoted SQL text starts an escape, as MySQL has it. SQL that you build by doubling quotes, which was enough before `kscript-services` 0.1.0-rc.49, is no longer safe here. Bind the value.
- A session uses `ANSI` mode, so `"name"` quotes a name and `||` joins text. Values that do not fit are refused, and times are UTC.
- `executeReturning` needs MariaDB, for `INSERT` and `DELETE`. MariaDB has no `UPDATE ... RETURNING`, and MySQL has no `RETURNING` at all.
- A statement has 5 seconds. One that takes longer ends its session on the server.
- `CAST(x AS BIGINT)`, `AS DOUBLE PRECISION)` and `AS TEXT)`, `length()` in characters, `IS NOT DISTINCT FROM`, `NULLS LAST` and `DEFAULT VALUES` work as on the others.
- `BOOLEAN` columns read as booleans. Cast `DECIMAL`, dates and `JSON` to text or a number. The sum of whole numbers is a `DECIMAL`, so cast it too.
- Without TLS a password reaches this machine only, or with `privateNetwork` a name or address of a private network. `databaseCa` means TLS that trusts that authority and no other, and checks the host name. The address takes no settings after `?`.
- ⚠️ With `privateNetwork` and no TLS, somebody on that network can take the password itself, not only read what is sent.
- ⚠️ Compare text with text. MySQL compares a text column with a number or `false` as numbers, so `name = 0` matches most rows. Check the type of a value before you bind it.
- ⚠️ A column compares as its collation says, which by default ignores letter case, accents and spaces at the end. A session here, and the tables of `kscript/migration` and `kscript/orm`, compare byte for byte: `utf8mb4_bin` in your own SQL means the collation of the server that keeps a space at the end (`utf8mb4_nopad_bin` or `utf8mb4_0900_bin`). A table from elsewhere keeps its own. MariaDB needs 10.10 or later.

MySQL and MariaDB save each statement that changes tables at once, so a migration is not one change there:

- Each version is recorded when all its statements have run. A later one that fails leaves the earlier ones in place.
- When a statement fails, those before it in the same version stay. `verify` and `migrate` then answer `stale_schema`. Undo them by hand and run it again.
- A dry run of `change` runs no statement of a migration. It only looks for the data that would be lost.

Use a user with rights to this database only. Such a user cannot read or write files of the server.

## Writes that return rows

`executeReturning` accepts one INSERT, UPDATE or DELETE with RETURNING, or a statement starting with WITH, and returns rows like `query`. It needs `kscript-services` 0.1.0-rc.8 or later. The statement runs in its own transaction, so a reported constraint, size limit or column type error rolls the write back. A timeout or lost connection can leave the outcome unknown, so use a unique operation identifier before retrying. A statement that returns no columns is rejected before it runs. SQLite rejects recursive WITH.

For example, `sql.executeReturning("INSERT INTO books (title) VALUES ($1) RETURNING id", params: ["Dune"])` returns the new row. Check `ok` before using `rows`.

## Written SQL

The SQL text parameters here take only what stands in your program: a text, a constant, texts joined or chosen with `? :` or `match`, or a function with only such results. Anything else is `KS_SQL` when the program compiles. Send what changes as `params`. Make each migration with `sql.migration`, and never put a migration or a loss together from data. This needs a compiler with `written` parameters.

## Bound values and migrations

```kscript
import "kscript/sql" as sql

let plan = [sql.migration(1, [
    "CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT UNIQUE NOT NULL)"
], ["DROP TABLE books"])]
if not sql.migrate(plan).ok => throw ExampleError "Migration failed"
if not sql.verify(plan).ok => throw ExampleError "Schema verification failed"
let saved = sql.execute("INSERT INTO books (id, title) VALUES ($1, $2)", params: [1, "O'Brien"])
if not saved.ok or saved.affected != 1 => throw ExampleError "Unable to save book"
let rows = sql.query("SELECT title FROM books WHERE id=$1", params: [1])
if not rows.ok or rows.rows[0].title != "O'Brien" => throw ExampleError "Book lookup failed"
```

A list in `params` stands for its values, so no placeholder is numbered by hand: `sql.query("SELECT title FROM books WHERE id IN ($1)", params: [[3, 7, 9]])`.

| With a list in `params` | |
| --- | --- |
| Most values | 256 together in one statement |
| Where a list goes | Only as the whole of `IN ($n)` or `NOT IN ($n)`. A list at `= $1` or `LIMIT $1` is refused, so a request cannot send a list where one value belongs |
| Refused with `sql_bind` | An empty list (check for it first), a list in a list, a `$n` without its param, and a text with `\`, `?`, `[`, `$$` or a bare CR in a comment |
| Placeholders | Write `$1`, `$2`. One inside a text or a comment is left as it is |

Use one statement per string. Bind consecutive `$1`, `$2` parameters. The provider supports integers, finite floats, booleans, text and null. KScript email, UUID, handle, IP and slug parameters become canonical text. SQLite returns booleans as integers. Use explicit casts for PostgreSQL parameters with no inferred type, and cast unsupported result types such as timestamps or numeric to text. Select distinct, nonempty column names. Each statement accepts at most 256 parameters and 64 KiB of SQL. A service frame fits 1 MiB and 8,192 fields, including headers. Limit and page larger queries.

PostgreSQL `timestamptz` and `bytea` columns are read and written through casts. Times below are whole milliseconds since 1970. Declare such columns `timestamptz(3)`: a column with microseconds, such as one filled by `now()`, never equals the milliseconds read from it.

| Need | SQL |
| --- | --- |
| Write a time | `to_timestamp($1::int8 / 1000.0)` |
| Read a time to compare or subtract | `floor(extract(epoch FROM at) * 1000)::int8 AS at_ms` |
| Read a time to show | `to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') AS at` |
| Write or match bytes | `decode($1, 'hex')` |
| Read bytes | `encode(hash, 'hex') AS hash` |

A `parallel` entry may call `query` and `dialect`. The compiler refuses the functions that send a write or a migration. Entries still run one after another. This needs KScript 0.12.0 or later and `kscript-services` 0.1.0-rc.15 or later.

Use `query` for SELECT, `execute` for INSERT, UPDATE or DELETE without RETURNING, and `executeReturning` for writes that return rows. `query` never accepts a write. PostgreSQL also runs each query in a read-only transaction, rolls it back and releases session locks, so a function such as `nextval` fails, `set_config` does not outlive the query and `SELECT ... FOR UPDATE` is rejected. A read-only transaction does not stop server administration functions such as `pg_terminate_backend`, or extensions that write over their own connections, so use a least-privilege role. The provider rejects statements naming `_kscript_migrations`, including `U&"..."` anywhere in the text. That check prevents accidents and does not stop functions such as `query_to_xml` from reading the history. The provider rejects embedded semicolons, leading comments and transaction control. SQLite also uses a restricted function list and denies extension loading, attachments, PRAGMAs, triggers and virtual tables.

```kscript
let result = sql.transaction([
    sql.statement("UPDATE books SET title=$1 WHERE id=$2", params: ["Book one", 1]),
    sql.statement("INSERT INTO books (id, title) VALUES ($1, $2)", params: [2, "Book two"])
])
if not result.ok or result.affected != 2 => throw ExampleError "Unexpected number of affected rows"
```

`transaction` takes a list that is ready and sends it once. It accepts 1–128 writes. The service commits all writes or rolls them back together on error. An update that matches zero rows succeeds. Inspect `ok` and `code` before using results. Codes include `sql_bind`, `sql_constraint`, `sql_columns`, `sql_limit`, `sql_busy`, `sql_type`, `invalid_sql`, `sql_no_table`, `sql_no_column`, `sql_syntax` and `sql_error`, which is any other refusal. A code never carries the database's own text. From `kscript-services` 0.1.0-rc.30 the last three say what is wrong. A transport failure after a commit can leave its outcome unknown. Use a unique operation identifier before retrying writes.

## Count the queries in a test

A page that reads one row at a time works, and is slow. `sql.sent()` lets a test catch it.

```kscript fragment
import "kscript/sql" as sql

fn testListCostsTwoQueries() {
    let before = sql.sent().count
    showBooks()
    assert(sql.sent().count - before <= 2)
}
```

| `sql.sent()` | |
| --- | --- |
| `count` | Statements sent to the database so far, also through kscript/orm. Migrations are not counted |
| `texts` | The last 100, oldest first, each cut to 300 characters. Never a value |
| Server | Each worker counts its own, so compare two calls inside one request |
| ⚠️ Written SQL | A text that you wrote yourself shows as you wrote it, so keep secrets in parameters |

## Read, decide and write as one change

```kscript
import "kscript/sql" as sql { atomic }

fn move(from: int, to: int, amount: int): bool->atomic() {
    let found = sql.query("SELECT money FROM accounts WHERE id = $1", params: [from])
    if found.rows[0].money < amount => throw Short "Not enough money"
    if not sql.execute("UPDATE accounts SET money = money - $1 WHERE id = $2", params: [amount, from]).ok => throw Failed "Not saved"
    if not sql.execute("UPDATE accounts SET money = money + $1 WHERE id = $2", params: [amount, to]).ok => throw Failed "Not saved"
    return true
}
```

Everything the function reads and writes is one change, models included. It is saved when the function returns and undone when it throws, or when the program stops.

⚠️ A read and then a write outside `->atomic()` are two changes. Another caller can write in between, and your write then overwrites theirs.

| | |
| --- | --- |
| `atomic(limit: 5s)` | How long it may take, up to 30 seconds. Then it is undone and throws |
| `atomic(retries: 2)` | How often it runs again when somebody else changed the same rows. ⚠️ So the body can run more than once |
| One inside another | The inner one is undone alone when it throws and you catch it. Eight deep at most |
| Another service in the body | Throws `InTransaction`: a mail or a job cannot be undone. Do it after the function |
| ⚠️ A web request or a file that the body writes itself | Is not refused and not undone. Do it after the function too |

| Throws | When |
| --- | --- |
| Your own error | You threw it. Everything is undone |
| `Conflict` with code `sql_busy` | Others kept changing the same rows, after all retries |
| `Unavailable` with a code | `transaction_expired`: over its limit. `transaction_lost`: no connection. `unknown_outcome`: the connection broke while it was saving, so look before you do it again |

SQLite lets one writer in at a time. PostgreSQL uses `SERIALIZABLE`. Needs KScript 0.17.0 and `kscript-services` 0.1.0-rc.20.

## A test that saves nothing

```kscript
import "kscript/sql" as sql { undone }

fn testRenames()->undone() {
    sql.execute("UPDATE books SET title = $1", params: ["Dune"])
    assert(sql.query("SELECT title FROM books").rows->filter(fn(row) => row.title != "Dune")->isEmpty())
}
```

The rows that the case saves, changes or deletes are as before when it ends, also when it fails. The next case starts where this one did.

| | |
| --- | --- |
| Tables | Make them first, in `beforeEach()`. A migration inside an undone case is refused |
| `undone(limit: 30s)` | How long the case may take, at most 30 seconds. More is `SqlError`. A case that takes longer fails with `transaction_expired` |
| A job, a mail, shared state, Redis, `sql.on(..)` | Throws `InTransaction`, also when the case catches it: nothing takes them back |
| `->atomic()` inside | Works, and is undone with the case |
| ⚠️ A case that calls `app.get` of kscript/test-app | Cannot be undone: `KS_GRANT`. Give it a file of its own and `--temp-data` |

Run it with `kscript test --service FILE`. Needs KScript 0.17.0 and `kscript-services` 0.1.0-rc.20. Tested with [atomic.py](../../tests/atomic.py) on SQLite and PostgreSQL.

## Another database

`databases` in [kscript-services.json](../../services/README.md#further-connections) names further ones. The address stays there, or [in a variable](../../services/README.md#an-address-from-a-variable) such as `DATABASE_URL`.

The application lists each one that its program may reach, beside `kscript/sql` in `kscript.json`. A KScript after 0.18.0 [refuses any other](https://github.com/orimovo/kscript-lang/blob/main/docs/security.md#optional-service-processes):

```json
{ "dependencies": { "kscript/sql": { "path": "libraries/sql", "service": true, "databases": ["reports"] } } }
```

```text
let reports = sql.on("reports")
let found = reports->query("SELECT name, total FROM sales WHERE total > $1", params: [100])
```

| | |
| --- | --- |
| Calls | `->query`, `->read`, `->execute`, `->executeReturning`, `->transaction([..])`, with written SQL only, like the others |
| The name | Written in the program. A name from data fails to build with `KS_SQL` |
| A name that is not in `"databases"` | `KS_GRANT` |
| A listed name that is not in the settings | The reply has code `no_connection` |
| ⚠️ `->atomic()` | Not yet. A call in an atomic function throws `InTransaction`, and nothing is saved |
| `parallel` | `->read` only. The compiler refuses `->query` in an entry |
| Models | [`orm Sale(database: "reports")`](../kscript-orm/README.md#a-further-database) |
| Migrations | [`migration addSales(database: "reports")`](../kscript-database/README.md#a-further-database). `sql.migrate`, `verify`, `rollback`, `status` and `change` take `database:` |
| Needs | `kscript-services` 0.1.0-rc.35 or later |

## Look at the tables

The same calls on SQLite and PostgreSQL. `_kscript_` tables are left out, and an unknown table gives an empty list.

| Call | Gives |
| --- | --- |
| `sql.tables()`, `sql.hasTable("books")` | The table names, or whether one is there |
| `sql.columns("books")` | `name`, `type` (the database's own word), `nullable`, `default`, `key` |
| `sql.indexes("books")` | `name`, `columns`, `unique`. An index over `lower(address)` lists `address` |
| `sql.references("books")` | `columns`, `table`, `keys` |

## Migrations

Describe schema changes with blocks instead of SQL strings in [kscript/migration](../kscript-migration/README.md). `sql.dialect()` returns `"sqlite"` or `"postgres"` for its renderer. It tells them apart with `SELECT version()`, so pass the dialect yourself if a PostgreSQL role cannot call it.

Run migrations as a deployment step. Number the full plan consecutively from 1. Each version has 1–256 up statements and 1–256 down statements. The service serializes migrations, verifies SHA-256 checksums of both directions and applies any pending versions atomically. Repeating the same plan is safe. Call `sql.verify(plan)` before serving traffic and stop on `stale_schema`. Verification checks the complete version history and a schema fingerprint. SQLite fingerprints the stored schema definitions. PostgreSQL covers public columns, indexes and constraints. It does not check routines, privileges or row contents.

With a backup in place, `sql.rollback(plan)` reverses the final applied version and checks that the prior fingerprint is restored. Supply the reduced plan for another rollback. Schema checks cannot restore lost data. [`kscript db`](../kscript-database/README.md) does all of this from the command line and asks before it deletes something. Each database has one history in `_kscript_migrations`.

See the [locked VM and standalone tests](../../tests/storage.py) and [shared database cases](../../tests/storage.test.kscript). Set `KSCRIPT_TEST_POSTGRES` to a disposable local test database to include PostgreSQL.
