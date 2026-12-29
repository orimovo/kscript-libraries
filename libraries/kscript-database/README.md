# kscript/database

Writes, runs and undoes the changes of your tables. It reads them from your [models](../kscript-orm/README.md).

```sh
kscript db make                          # writes database/migrations/0001_create_tables.kscript
kscript db migrate --service SERVICES    # runs it
```

Then change a model and do both again. `SERVICES` is the path of `kscript-services`, whose [configuration](../../services/README.md) names the database.

| Command | Does |
| --- | --- |
| `kscript db make [NAME]` | Compares the models with the migrations and writes one new file. No database needed |
| `kscript db migrate` | Runs what waits, all of it or nothing |
| `kscript db status` | Shows which files ran and which wait |
| `kscript db rollback [--steps N]` | Undoes the last one, or the last N |
| `kscript db check` | For CI: exit code 1 when a file waits or a model changed. `--models` looks at the models only, without a database |
| `kscript db fresh` | Drops every table and runs everything again |
| `kscript db seed [NAME]` | [Fills the database](#fill-the-database): every seeder, or one |
| `kscript db adopt` | Starts with [a SQLite file that has tables already](#start-with-a-database-that-has-tables) |

| Option | Means |
| --- | --- |
| `--plan` | Show the SQL and change nothing |
| `--lose NAME` | Yes, delete this. Repeat it for more. `fresh` takes `--lose all` |
| `--production` | Yes, change a database on another machine |
| `--seed` | With `migrate` and `fresh`: run the seeders afterwards |

`db` writes new files only and never changes one. It does not run your program, only your seeders, and it is refused when `KSCRIPT_ENV` is `prod`.

## A further database

Each database has its own migrations and its own history. A migration names the further one in its header, and `db` takes `--database NAME` to work there:

```sh
kscript db make --database reports --service SERVICES
kscript db migrate --database reports --service SERVICES
```

```text
export migration createSales(database: "reports") { .. }
```

| | |
| --- | --- |
| Without `--database` | Only the database of `database`, also with `kscript serve --migrate` |
| Commands | `make`, `status`, `migrate`, `rollback`, `check` and `fresh`. Not `seed`, `--seed` or `adopt` |
| From a program | `database.migrate(database: "reports")`, `status` and `rollback` alike |
| `database.tables([..])` | The models of one call are in one database |
| File numbers | One series for all files |

## What a file looks like

```kscript
import "kscript/migration" as migration

export migration addPages {
    table("books") {
        bigInteger("pages")->default(0)
        renameColumn("note", "summary")
    }
}
```

Read it before you run it, and change it as you like: [all steps](../kscript-migration/README.md). After it ran it must stay as it is. `kscript db make NAME --empty` gives a file for SQL of your own.

## Fill the database

A file of `database/seeders` exports one `seeder` with `fn run()`. `kscript make seeder books` writes one.

```kscript fragment
import "kscript/database" as seeder
import "kscript/orm" as orm
import "../../models.kscript" { Book }

export seeder books {
    fn run() {
        Book->create(title: "Dune")
    }
}
```

| | |
| --- | --- |
| Order | The order of the file names |
| Twice | Runs twice. Look before you save what must be there once |
| A failure | Stops the run and names the file. ⚠️ Rows saved before it stay |
| Migrations wait | `seed` is refused |
| Another machine | Needs `--production`. `--plan` only names the seeders |
| A seeder that reads a file or a variable | Needs `"handlers": true` on `kscript/database` in your `kscript.json`, and the flag, such as `--read DIR` |
| From a program | `database.seed()` or `database.seed("books")` give the names that ran |
| What it prints | Is shown. ⚠️ A KScript without this ends the command with `KS_COMMAND_RESULT` |

## Move data in a migration

A migration that names a seeder runs it at that place, in order, once. `database/migrations/0003_titles.kscript`:

```text
import "kscript/migration" as migration

export migration titles { seed("2_titles") }
```

| What | How |
| --- | --- |
| Order | One `kscript db migrate` runs the migrations before it, then the seeder, then the rest |
| A seeder fails | It stops there. What ran stays, and the next run starts at this step. ⚠️ Rows that the seeder had saved stay too, so write it to run twice |
| `--plan` | Names the seeder. Steps after it are not tried on the rows until it ran |
| `db seed` without a name, `--seed` | Leaves out the seeders that migrations name |
| `rollback` | What the seeder saved stays |
| Production | It runs with `--production`, like every migration |

## When make asks

It writes nothing until it knows what you mean.

| You did | It asks for |
| --- | --- |
| Renamed `note` to `text` | `--rename books.note=books.text`, or `--drop books.note` when it is another field |
| Added a required field without a default | `--fill authors.born=1900`, the value for the rows that are there |
| Made a field `email` | Nothing. It moves the index to `lower(..)`. Rows with both spellings stop `migrate` until you change one |
| Gave a model another name | Nothing. It makes a new empty table and says how to say `--rename books=novels` |
| Took a model away | Nothing. The table stays until you say `--drop notes` |

| It cannot write | Do this |
| --- | --- |
| Another key, or a number that becomes a text. `check` fails until it is done | A new field, `statement("UPDATE …")` to copy the values, then drop the old one |
| Changes of a table that a `statement()` made | Write them yourself |

## Nothing is lost by itself

Undoing or dropping something with data in it stops first:

```text
This would delete data that is there now:
  authors.born
Nothing was changed. To go on: --lose authors.born
```

| | |
| --- | --- |
| It looks at the rows | An empty column or table goes without a question. The look and the change are one transaction |
| Your own `statement()` | Stops when it says `DROP`, `DELETE` or `TRUNCATE`. The name to give is that of the migration. ⚠️ An `UPDATE` is not noticed |
| Rows that point to a dropped table | Stay. The run stops, also with `--lose authors`: drop the reference or those rows first |
| Two people at once | Only what a person was shown runs. When somebody undid a migration in between, nothing happens |
| ⚠️ A program that writes meanwhile | On PostgreSQL a value it saves after the look is not seen. Stop it first |
| Another machine | Needs `--production` too. `fresh` is always refused there |
| Stopped halfway, or a row does not fit | Every file of that run is undone. The next `migrate` starts from the same place |
| Brought back by `rollback` | The column and the table, not the values |

## From a program

A program that you built has the files in it.

```kscript
import "kscript/database" as database

echo database.migrate()
```

| Call | Does |
| --- | --- |
| `database.migrate(lose: ["books.note"])` | Runs what waits. Gives the version the database now has |
| `database.migrate([…])` | The same with a list of your own |
| `database.status()` | `{version: 2, waiting: ["0003_add_pages"]}` |
| `database.rollback(steps: 1, lose: […])` | Undoes the last ones |
| `database.tables([Author, Book])` | One migration that makes these tables, for a test or a small script |

| `MigrationError` with code | Means |
| --- | --- |
| `refused` | Something would be lost. The message names it |
| `stale_schema` | A file changed after it ran, stands before one that ran, or somebody changed the tables. The message says which |
| Another code | The database refused a step. The message names the file, the statement of it and the code, such as `sql_no_column`. The database's own text can quote a row, so it is not in the message: `kscript db` prints it as one line beside the result, only for a database on this machine, when the command's errors are a terminal and nothing says production or CI. A pipe or a log does not get it. The statement's number is its place in what `--plan` shows. Needs `kscript-services` 0.1.0-rc.30, and rc.31 for the database's own text |

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Author { id: orm.Id, name: string(unique) }
orm Book { id: orm.Id, author_id: Author.Id(cascade), title: string, pages: int = 100 }

echo database.migrate([database.tables([Author, Book])])
```

It prints `1`. ⚠️ `tables` follows its models, and a migration that ran must not change. So it is for tables that you make again each time.

## Start with a database that has tables

For a SQLite file that another program made, such as one of the C# KScript:

```sh
chmod 600 app.db
kscript db adopt --service SERVICES
kscript db make
```

| | |
| --- | --- |
| First | A copy goes beside the file, `app.db.before-adopt` |
| Then | `0001_existing.kscript` describes every table, and counts as run. No table or row changes |
| Last | `make` writes what your models need beyond that |
| A table that no step can say | Is written with its own SQL, for example one with a computed column |
| Views and triggers | Stay. Migrations do not know them. [Write new ones](../kscript-migration/README.md#views-triggers-and-full-text-search) with `statement()` |
| ⚠️ Virtual tables, such as full-text search | `adopt` stops, after its copy. No table or row changes |
| Stopped halfway | Run it again |

PostgreSQL has no `adopt`. Write the first migration by hand and use it for new databases only.

## Limits

| | |
| --- | --- |
| Databases | SQLite and PostgreSQL. There is no MySQL or MariaDB |
| Files | 256 migrations, and 256 statements in each direction of one |
| Time | `kscript db` waits up to 15 minutes for one run, or `--deadline SECONDS`. ⚠️ `database.migrate()` in a program gets 5 seconds, so run a change of a very large table with the command |
| Folder | `database/migrations`, in the order of the names. Another one: `"paths": {"migrations": "sql/changes"}` in `kscript.json` |

Give the program service access to `kscript/sql`, `kscript/orm` and `kscript/database`. Needs KScript 0.17.0 and `kscript-services` 0.1.0-rc.20. Tested with [database_command.py](../../tests/database_command.py) on both databases, with rows in the tables before, after, undone and stopped halfway.
