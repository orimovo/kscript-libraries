# kscript/database

Makes the tables of your [models](../kscript-orm/README.md) and runs migrations.

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Author { id: orm.Id, name: string(unique) }
orm Book { id: orm.Id, author_id: Author.Id(cascade), title: string, pages: int = 100 }

echo database.migrate([database.tables([Author, Book])])
```

It prints `1`, the version the database now has. Running it again changes nothing.

| Call | Does |
| --- | --- |
| `database.tables([Author, Book])` | One migration that makes these tables. The order of the list is free |
| `database.migrate([…])` | Runs the migrations that did not run yet, in order. Gives the version, or throws `MigrationError` |

| A table gets | From |
| --- | --- |
| A numbered key | `id: orm.Id` |
| Defaults, `NOT NULL`, unique fields and checks | The fields and their types |
| A foreign key with an index | `author_id: Author.Id`, with `cascade` or `setNull` as [its delete rule](../kscript-orm/README.md#when-the-other-row-is-deleted) |
| A link table | `orm.ManyToMany<Tag>` without a link model |

## Change a model later

A migration that ran must not change, and `tables` follows its models. So give the migration its own copy of the models, as they were. Then change yours and write what is new.

```kscript
import "kscript/orm" as orm
import "kscript/migration" as migration
import "kscript/database" as database

// migrations/first.kscript: the model on the day the table was made.
orm FirstBook(table: "books") { id: orm.Id, title: string }

// migrations/add_pages.kscript
migration addPages {
    table("books") { integer("pages")->default(100) }
}

// The model as it is today.
orm Book(table: "books") { id: orm.Id, title: string, pages: int = 100 }

echo database.migrate([database.tables([FirstBook]), addPages])
echo Book->create(title: "Dune").pages
```

It prints `2` and `100`.

| When it fails | |
| --- | --- |
| `MigrationError` with code `stale_schema` | A migration that already ran is no longer the same, or somebody changed the tables. Nothing was run |
| Another code | The failed migration was undone. The ones before it stay, and the next `migrate` goes on from there |
| `ModelError` from `tables` | Two models that each need the other's row first: let one field be null. Or more than 64 statements: make two migrations |

Going back is `sql.rollback(migration.plan(list, sql.dialect()))`. ⚠️ It deletes the tables of the last migration with their rows. See [kscript/migration](../kscript-migration/README.md) for the other steps and [kscript/sql](../kscript-sql/README.md) for setting up the database.

Give the program service access to `kscript/sql`, `kscript/orm` and `kscript/database`. Needs KScript 0.17.0. SQLite and PostgreSQL. Tested with `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-tables.test.kscript`.
