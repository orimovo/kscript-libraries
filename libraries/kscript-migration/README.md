# kscript/migration

Describe schema changes as blocks, one file per migration. The package renders SQL for SQLite or PostgreSQL and hands the plan to [kscript/sql](../kscript-sql/README.md). With models, [`kscript db make`](../kscript-database/README.md) writes these files for you, and `kscript db migrate` runs them.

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

The block name is free. Columns are `id`, `string(name, length: 255)`, `text`, `integer`, `bigInteger`, `boolean`, `float`, `foreignId(name, references: table)`, `timestamps` and `softDeletes`. Model field types have their own words: `email`, `uuid`, `date`, `datetime`, `json` and `password` (all text columns, as `kscript db make` writes them), and `enum("state", ["draft", "done"])`, which the database checks. A key that is not a number is `string("code", length: 2)` with `primary(["code"])`. Modifiers follow a column: `->nullable()`, `->unique()`, `->index()` and `->default(literal)`. Columns are `NOT NULL` unless nullable. `timestamps` adds nullable text columns, because the SQL provider returns timestamps only as text. `softDeletes` adds `deleted_at`. An [orm](../kscript-orm/README.md#time-stamps-and-soft-deletes) model fills both.

| Step | Where | Effect |
| --- | --- | --- |
| `create(table) { … }` | migration | `CREATE TABLE`, plus an index for each `->index()` |
| `table(table) { … }` | migration | `ADD COLUMN` for each column, `dropColumn(name)`, `renameColumn(from, to)` |
| `drop(table)`, `dropIfExists(table)`, `rename(from, to)` | migration | One statement each |
| `numberKey(table, key: "id")` | migration | PostgreSQL numbers the rows of a table that an older migration made. New rows go on after the highest key. SQLite does so already |
| `addReference(table, column, to: table, onDelete: "restrict")` | migration | A foreign key and an index for a column that is there. It fails when a row points to nothing. |
| `statement("UPDATE books SET …")` | migration | SQL of your own, one statement. Needs `down()` |
| `seed("2_titles")` | migration | Runs the [seeder](../kscript-database/README.md#move-data-in-a-migration) of that file here. The only step of its migration, never the first migration |
| `up() { … }` and `down() { … }` | migration | Explicit directions. Required when `up` drops anything |

Without `down()`, the plan reverses `create`, `table` additions, and renames in the opposite order. A migration that drops data must say how to go back. Dropped data cannot be restored.

A migration of [a further database](../kscript-database/README.md#a-further-database) says so in its header: `export migration addSales(database: "reports") { .. }`.

## MySQL and MariaDB

`plan(list, "mysql")` renders for both, and `kscript db` uses it for a `mysql://` or `mariadb://` database. Needs `kscript-services` 0.1.0-rc.46. What differs:

- `text` is `MEDIUMTEXT`. While a key, an index, a unique rule, a default or a reference reads the column, it is `VARCHAR(255)`, and a step that shortens it fails when a row is longer.
- Text is compared byte for byte, as elsewhere, spaces at the end too. `ignoreCase()` works: see [what it takes as equal](#what-ignorecase-takes-as-equal). A column in the `lower:` of an index ignores letter case in every comparison, as MySQL has no index over `lower()`.
- A rule of `restrict` is looked at row by row, so a row that points to itself cannot be deleted in one statement.
- `numberKey` leaves the key a `BIGINT`, also after it is undone.
- Each statement is saved at once: see [what a failed migration leaves](../kscript-sql/README.md#mysql-and-mariadb).
- A step on the index or reference of a table that only a `statement()` made is refused. Write it with `statement()`.

### What ignoreCase() takes as equal

| Server | Equal | Kept apart |
| --- | --- | --- |
| SQLite | The letters A to Z in either case | Every other difference, so `Å` and `å` |
| MySQL, MariaDB | Letter case by Unicode rules (`Å`, `å`). A full-width letter and the plain one, `ﬁ` and `fi`. A text with and without an invisible character such as a zero-width space | Accents (`e`, `é`). `ß` and `ss` |

A unique column counts two equal texts as one value.

## Change a column that is there

```kscript
import "kscript/migration" as migration

export migration createBooks {
    create("books") {
        numberedId()
        string("title", length: 40)
        integer("pages")->nullable()
        text("code")->unique()
    }
}
export migration tighter {
    table("books") {
        text("title")->change()
        integer("pages")->fill(0)->check("pages >= 0")->change()
        text("author")->fill("nobody")
        dropUnique("code")
        index(["author", "title"])
    }
}
```

| In `create` or `table` | Does |
| --- | --- |
| `text("title")->change()` | Makes the column that is there look like this. Say all of it: a default that you leave out goes away. Its key, index and reference stay |
| `->fill(0)` | The value for rows that have none, in a new column or a changed one. It is no default |
| `->check("pages >= 0")` | A rule in SQL. ⚠️ Never build it from data |
| `->references("authors", key: "id", onDelete: "cascade")` | A reference from a column of any type. `reference(…)` is the short way for a numbered key |
| `->ignoreCase()` | `A@x.test` equals `a@x.test`. SQLite, MySQL and MariaDB: [what else is equal](#what-ignorecase-takes-as-equal). PostgreSQL throws |
| `primary(["book", "tag"])` | A key of several columns, in `create` only |
| `index(["a", "b"])`, `unique(["a", "b"])` | One index of several columns. `name:` gives it another name |
| `unique(["address"], lower: ["address"])` | The named columns count in lower case, so `A@x.test` and `a@x.test` are one value. Both databases |
| `dropIndex(name)`, `dropUnique(column)`, `dropReference(column)` | Takes the rule away and keeps the values |

SQLite cannot change a column in place. The library makes the table again and copies every row, in the same transaction, and then checks every reference. A number stays a number and a text stays a text: for anything else add a column, copy with `statement()` and drop the old one.

| On SQLite | |
| --- | --- |
| An index or a view that a `statement()` made | Stays, with the table that is made again |
| A column that a `statement()` made | The change stops, so no value is lost. Drop the column with a `statement()` first |
| A trigger on the table | The change stops |
| ⚠️ `statement("DELETE …")` in the same run as a change like this or a `drop` | Other tables do not follow by `cascade` or `setNull`. When a row would point to nothing, the run stops: delete or change those rows first |
| `length: 40` | Not checked. PostgreSQL refuses a longer text |

`drop("authors")` stops on both databases while rows of another table point to it. PostgreSQL also stops when that table is empty: drop its reference first.

These steps need to know the table, so the list must hold the migration that made it. One made by `statement()` is not known.

## Views, triggers and full-text search

On SQLite a `statement()` can make a view, a trigger and an `fts5` table. PostgreSQL has views this way, and [functions and triggers](#functions-and-triggers-on-postgresql).

```kscript
import "kscript/migration" as migration

export migration addSearch {
    up() {
        statement("CREATE VIRTUAL TABLE books_search USING fts5(title, content='books', content_rowid='id')")
        statement("CREATE TRIGGER books_added AFTER INSERT ON books BEGIN INSERT INTO books_search (rowid, title) VALUES (new.id, new.title); END")
    }
    down() {
        statement("DROP TRIGGER books_added")
        statement("DROP TABLE books_search")
    }
}
```

| | |
| --- | --- |
| Who runs them | `kscript db migrate`, `rollback` and `fresh`, and `kscript serve` for its own local database. ⚠️ `database.migrate()` in a program or a test is refused |
| After a seeder | One run makes one marked change. When a migration names a seeder, run `kscript db migrate` again for the views after it |
| `sql.execute`, `sql.query`, a transaction | Make and drop none of them. They read a view, and search with `MATCH`, `bm25`, `highlight` and `snippet` |
| A trigger | Can do what `sql.execute` can do: no `ATTACH`, `PRAGMA`, file or extension |
| A table with a trigger | A change that copies the table stops. Drop the trigger first and make it again |
| Rows that were there before the search table | `statement("INSERT INTO books_search (books_search) VALUES ('rebuild')")` |

This needs a `kscript` and a kscript-services that know the operator's mark. Older ones refuse these statements.

### Functions and triggers on PostgreSQL

A trigger runs a function, so a migration makes both. Needs `kscript-services` 0.1.0-rc.51.

```kscript
import "kscript/migration" as migration

export migration shoutTitles {
    up() {
        statement("CREATE OR REPLACE FUNCTION shout() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN NEW.title := upper(NEW.title); RETURN NEW; END; $$")
        statement("CREATE TRIGGER shouted BEFORE INSERT ON books FOR EACH ROW EXECUTE FUNCTION shout()")
    }
    down() {
        statement("DROP TRIGGER shouted ON books")
        statement("DROP FUNCTION shout()")
    }
}
```

| | |
| --- | --- |
| Who makes them | Only the commands that run the views above. From `kscript-services` 0.1.0-rc.52 `database.migrate()` and a test make no function and no procedure |
| A body with `;` | Only after `CREATE OR REPLACE FUNCTION`. One statement, as everywhere |
| What it may do | All that the database user of the migrations may do, also for whoever calls a `SECURITY DEFINER` function |
| ⚠️ `kscript db fresh` | Drops tables, their triggers and views, and no function. `OR REPLACE` makes it again. One whose result type a later migration changed has to be dropped by hand first |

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

Table and column names must be lowercase words of at most 63 letters, digits or `_`. `_kscript_` and `sqlite_` prefixes are refused, and every name is quoted. Defaults take only numbers, booleans and text, which are escaped. A bad name or a misplaced step throws before any SQL is sent. A fault in a plan names the migration and the number of its step, such as `Migration addPages, step 2, dropColumn books missing`. A migration built by hand as a map is checked again when the plan renders: unknown types, lengths outside 1–65535, and defaults that are not short text, numbers or booleans throw. Text defaults cannot contain a backslash or NUL. The package needs no host access. Only `sql.dialect()` and the run functions reach the database, with the grants of `kscript/sql`.

For a tool: `migration.replay(list)` gives the tables that a list makes, and `migration.losses(list, from, to)` what a run would delete, with a query for each that finds a row when there is something to lose.

Write raw SQL with `statement()` when the builder cannot express a change. See the [migration tests](../../tests/migration.py).
