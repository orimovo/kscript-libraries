# kscript/migration

Describe schema changes as blocks, one file per migration. The package renders SQL for SQLite or PostgreSQL and hands the plan to [kscript/sql](../kscript-sql/README.md). With models, [kscript/database](../kscript-database/README.md) writes the first tables for you and runs the list.

## Write a migration

`migrations/create_books.kscript`

```kscript
import "kscript/migration" as migration

export migration createBooks {
    create("books") {
        id()
        string("title")->unique()
        integer("pages")->default(1)
        text("note")->nullable()
        timestamps()
    }
}
```

`migrations/add_owner.kscript`

```kscript
import "kscript/migration" as migration

export migration addOwner {
    table("books") {
        string("owner", length: 64)->index()->default("nobody")
        renameColumn("note", "summary")
    }
}
```

The block name is free. Columns are `id`, `string(name, length: 255)`, `text`, `integer`, `bigInteger`, `boolean`, `float`, `foreignId(name, references: table)` and `timestamps`. Modifiers follow a column: `->nullable()`, `->unique()`, `->index()` and `->default(literal)`. Columns are `NOT NULL` unless nullable. `timestamps` adds nullable text columns, because the SQL provider returns timestamps only as text.

| Step | Where | Effect |
| --- | --- | --- |
| `create(table) { … }` | migration | `CREATE TABLE`, plus an index for each `->index()` |
| `table(table) { … }` | migration | `ADD COLUMN` for each column, `dropColumn(name)`, `renameColumn(from, to)` |
| `drop(table)`, `dropIfExists(table)`, `rename(from, to)` | migration | One statement each |
| `numberKey(table, key: "id")` | migration | PostgreSQL numbers the rows of a table that an older migration made. New rows go on after the highest key. SQLite does so already |
| `addReference(table, column, to: table, onDelete: "restrict")` | migration | A foreign key and an index for a column that is there. It fails when a row points to nothing. ⚠️ PostgreSQL only: SQLite throws `MigrationError`, because it can only make a foreign key together with its column |
| `up() { … }` and `down() { … }` | migration | Explicit directions. Required when `up` drops anything |

Without `down()`, the plan reverses `create`, `table` additions, and renames in the opposite order. A migration that drops data must say how to go back. Dropped data cannot be restored.

## Point to another table

```kscript
import "kscript/migration" as migration

export migration createShop {
    create("authors") {
        numberedId()
        string("name")
    }
    create("books") {
        numberedId()
        reference("author_id", to: "authors", onDelete: "cascade")
        reference("editor_id", to: "authors", onDelete: "setNull")->nullable()
    }
}
```

| Column | Is |
| --- | --- |
| `numberedId(name: "id")` | The key of a model with an `orm.Id`. The database numbers it and never uses a number twice |
| `reference(name, to: table, key: "id", onDelete: "restrict")` | The key of a row in another table, with an index. `restrict` stops a delete of that row, `cascade` deletes this one too, `setNull` empties the column |

`id` and `foreignId` stay as they were, so migrations that already ran keep their checksums.

## Run the plan

```kscript
import "kscript/sql" as sql
import "kscript/migration" as migration

migration createBooks {
    create("books") {
        id()
        string("title")->unique()
    }
}
migration addPages {
    table("books") {
        integer("pages")->default(1)
    }
}

let plan = migration.plan([createBooks, addPages], sql.dialect())
if not sql.migrate(plan).ok => throw ExampleError "Migration failed"
if not sql.verify(plan).ok => throw ExampleError "Schema verification failed"
```

In an application, import each file and call it, for example `import "./migrations/create_books.kscript" as books` and `books.createBooks()`.

`migration.plan(list, dialect)` numbers the list from 1 and returns the list that `sql.migrate`, `sql.verify` and `sql.rollback` take. `sql.dialect()` asks the database, `"sqlite"` or `"postgres"`. Pass the dialect yourself to render without a database, as a dry run. Never edit or reorder a migration after it ships: its SQL is hashed, and a change reports `stale_schema`.

## Safety

Table and column names must be lowercase words of at most 63 letters, digits or `_`. `_kscript_` and `sqlite_` prefixes are refused, and every name is quoted. Defaults take only numbers, booleans and text, which are escaped. A bad name or a misplaced step throws before any SQL is sent. A migration built by hand as a map is checked again when the plan renders: unknown types, lengths outside 1–65535, and defaults that are not short text, numbers or booleans throw. Text defaults cannot contain a backslash or NUL. The package needs no host access. Only `sql.dialect()` and the run functions reach the database, with the grants of `kscript/sql`.

Write raw SQL with `sql.migration(version, up, down)` when the builder cannot express a change. See the [migration tests](../../tests/migration.py).
