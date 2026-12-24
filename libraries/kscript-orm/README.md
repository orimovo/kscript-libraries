# kscript/orm

Define a model with a trusted table, a field map and an application-supplied primary key. Follow the [SQL setup](../kscript-sql/README.md) and grant service access to both SQL and ORM. This example assumes a migrated `books` table with an integer primary key and a non-null text title.

```kscript
import "kscript/orm" as orm

let books = orm.model("books", {id: orm.Field.integer, title: orm.Field.text})
let saved = books->create({id: 7, title: "First edition"})
if not saved.ok or saved.affected != 1 => throw ExampleError "Unable to create book"
let hit = books->find(7)
if not hit.ok or hit.row?.title != "First edition" => throw ExampleError "Book lookup failed"
if books->update(7, {title: "Second edition"}).affected != 1 => throw ExampleError "Unable to update book"
let titles = books->page(20, offset: 0)
if not titles.ok => throw ExampleError "Book page unavailable"
if books->delete(7).affected != 1 => throw ExampleError "Unable to delete book"
```

With a compiler that supports block-declared types, a `model` block declares the model and the record type `Book` together:

```kscript
import "kscript/orm" as model

model Book(table: "books") {
    id: int,
    title: string,
    price: float?
}

let saved = Book->create({id: 7, title: "First edition", price: null})
let found: Book = Book->find(7).row ?? {}
```

`table:` is optional. Without it the compiler names the table: the model name in snake case and plural. `BlogPost` is `blog_posts`, `HTTPLog` is `http_logs`, `Category` is `categories`, `Status` is `statuses` and `Box` is `boxes`. There are no irregular plurals. Two models that would share a table are a build error unless both write `table:`. The [rules are in the language reference](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#model-ids-and-relations). Needs `kscript/orm` 0.1.0-rc.14 and a compiler newer than 0.13.0. An older one throws `ModelError` for a model without `table:`.

Each field type maps to a column kind: `int`, `float`, `bool`, `string`, `email`, `uuid` and `slug`. A refinement or enum of `string` stores text. A nullable type such as `float?` adds the field to `nullable`. Pass `key: "book_id"` in the header for another key. `create` fills in a default such as `days: int = 0`. Other types throw `ModelError`. See [the model test](../../tests/storage-model.test.kscript).

Declare the actual unique key with `key: "book_id"` when it differs from `id`. Names use lowercase ASCII letters, digits and underscores, starting with a letter or underscore. Only declared fields are projected or writable. Use `nullable: ["price"]` to permit null values. Create requires every field without a default. Update accepts only a nonempty subset and cannot change the key. Values are bound separately on both databases.

Supported fields are `integer`, `text`, `real`, `boolean`, `email`, `uuid` and `slug`. Store the last three as text columns. The package expects native KScript values when writing and revalidates them when reading. Invalid native text fails the language type check. SQLite boolean columns must hold zero or one. Application-specific interfaces can check the complete result at the read boundary, as shown by [Book](../../tests/storage-types.kscript) and the [CRUD tests](../../tests/storage.test.kscript).

Check `ok` and `code` first. An absent record gives a successful lookup with `row == null`. Mutations report `affected`. Pages contain up to 100 rows, ordered by the key unless [sorted](#save-sort-count-and-page). An invalid field, type or attempted key change returns `invalid_field`. Keep ownership checks in the application. A model declaration grants no row-level authorization.

## Find rows by a field

```text
let user = User->findBy(email: address)
if user == null => return web.notFound()
for post in Post->where(author: user.id, draft: false)->rows(20) => echo post.title
```

| Verb | Result |
| --- | --- |
| `findBy(field: value)` | The one row as a `User`, or null. Two matching rows throw `ModelError`, so name a unique field |
| `where(field: value)` | The model with a condition. Several fields, or a second `where`, must all match. `null` means the field is null |
| `rows(limit, offset: 0)` | A `list` of the model, at most 100, ordered by key unless sorted. `page` returns the same rows with a code |

The compiler checks each field and value, and every value is a bound parameter. A condition holds for every verb that reads, counts, changes or deletes rows: `Post->where(author: me)->update(4, {title: "x"})` changes nothing when post 4 is another author's. `create`, `link`, `unlink`, `schema` and `linkSchema` throw `ModelError` after a `where`. A failed read in `findBy` and `rows` throws `Unavailable`. Compare a hidden column with its plain value. Only equality is built. ⚠️ `rows` gives untyped maps before a compiler newer than 0.13.0. Bind them as `list<Post>` there.

Check: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-where.test.kscript` and `python3 -B tests/orm_queries.py KSCRIPT SERVICES`, which counts the queries of a relation.

## Save, sort, count and page

```kscript
import "kscript/orm" as orm

type Title with [string] { trim, min: 1, max: 60 }
orm Book(table: "books") { id: orm.Id, title: Title, pages: int, price: float?, shelf: string = "new" }

let saved = Book->create({id: 1, title: " Dune ", pages: 412, price: 9.5})
if not saved.ok => throw ExampleError "Unable to save book"
let refused = Book->create({id: 2, title: " ", pages: 224, price: null})
echo "{refused.code}: {refused.field}"
Book->create({id: 3, title: "Emma", pages: 474, price: 6.0})

for book in Book->where(shelf: "new")->orderBy(.price, desc)->rows(20) => echo book.title
echo "{Book->count()} books, {Book->sum(.pages)} pages, dearest {Book->max(.price)}"

let page: orm.Paged<Book> = Book->latest()->paginate(1, page: "2")
for book in page.items => echo "{book.title}, page {page.page} of {page.lastPage}"
```

It prints `check: title`, `Dune`, `Emma`, `2 books, 886 pages, dearest 9.5` and `Dune, page 2 of 2`.

| Verb | Result |
| --- | --- |
| `create(record)` | Fills defaults, applies `trim`, `lower` and `upper`, then checks every field before anything is saved |
| `create(record)->orRefuse()` | The same, and a refused value ends the request with 422 at its field. See [below](#answer-a-refused-write) |
| `create(id: 1, title: "Dune")` | The same with named fields. The compiler checks names, types and written values |
| `update(1, {title: "Dune"})`, `update(1, title: "Dune")` | The same checks on the fields it changes |
| `orderBy(.price)`, `orderBy(.price, desc)` | Sorts by a field. A second `orderBy` sorts the rows the first left equal |
| `latest(.price)`, `oldest(.price)` | Largest or smallest first. Without a field they use the key |
| `count()` | How many rows match |
| `sum(.pages)`, `average(.pages)` | The total as an `int` or `float`, 0 without rows. The average is a `float`, or null |
| `min(.price)`, `max(.price)` | A value of the field's own type, or null. Also for text |
| `paginate(20, page: text)` | `items`, `page`, `perPage`, `total`, `lastPage`, `from`, `to` and `hasMore` |

| Rule | Detail |
| --- | --- |
| A refused record | `field` names the field. `code` is `invalid_field` for a missing field or a wrong type, `check` for a broken rule and `unique` for a taken value. A name the model does not have gives `invalid_field` without `field` |
| Left out | A field without a default must be written, also when it may be null. A `= null` default does not count, and neither does one from a composed struct |
| ⚠️ Values from a form | Pass a record: `create({...})`. With named fields a bad value stops the script with `KS_REFINEMENT` and no field name |
| ⚠️ Rules between fields | A `rule` line such as `starts < ends` is not checked by `create` or `update`, and one saved row that breaks it stops every `rows`, `findBy` and typed page that reads it. Make the struct that holds the rule first, `let dates: Dates = {starts: from, ends: to}`, and save its fields |
| Equal rows | Follow the key, so pages never repeat or skip a row. Null comes last in both directions |
| Page number | Pass a handler's `page: string?` as it is. Text that is no page number is page 1. A page after the last has no items |
| Typed items | Write the type: `let page: orm.Paged<Book>`. A handler that returns `orm.Paged<Book>` sends JSON without hidden fields |
| Refused | Sorting by a hidden field, by a relation or twice by one field, and a total of text, throw `ModelError`. A figure from a hidden field is hidden |
| Failed read | `count`, `sum`, `average`, `min`, `max` and `paginate` throw `Unavailable`, also when a total is too large. SQLite also refuses a total that passes the limit on the way |
| ⚠️ Text order | Text sorts as the database sorts it. SQLite puts capitals first |

The sort field may also come from text, as in `orderBy(name)`. Anything but a field of the model stops with `KS_ENUM`, so a request can never add SQL. Check it against your own list first to answer 422.

Tested with KScript 0.16.0. Check: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-everyday.test.kscript`.

### Answer a refused write

`orRefuse()` turns a refused write into the answer of the route. With [`->refused(page)`](../kscript-routes/README.md#show-a-refused-form-again) of kscript/routes the person gets the form back, with a message beside the field.

```kscript
import "kscript/orm" as orm

type Title with [string] { trim, min: 1, max: 60 }
struct NewBook { id: int, title: Title }
orm Book(table: "books") { id: orm.Id, title: Title(unique) }

fn store(input: NewBook): string {
    Book->create(input)->orRefuse()
    return "Saved {input.title}"
}
```

| The write | `orRefuse()` |
| --- | --- |
| Saved | Gives the number of rows, 0 when none matched |
| `unique` or `check` with a field | Throws `Validation` with the field and no value: 422 |
| Anything else, such as `sql_constraint` or no database | Throws `Unavailable`: 500 without a body |

### Questions of a form

`ask email free in User.email` in a struct asks this model before the handler runs. [kscript/routes](../kscript-routes/README.md#ask-the-database) shows a whole form.

| Line | True when | Query |
| --- | --- | --- |
| `ask email free in User.email` | No row has the value, except the record that is being edited | One. The field must be `unique`, or the request fails with `ModelError` |
| `ask team exists in Team` | A row has it as its key | One |
| `ask tags exists in Tag.name` | Every item of the list is there | One, for up to 100 items |

A value is asked as its column holds it, after `trim`, `lower` and `upper`. A failed read throws `Unavailable`, which is 500. The answer can be old by the time the row is saved, so keep `orRefuse()`: the unique index decides.

## Hidden fields

Declare `secret: hidden string`, or use a `hidden` type. Rows from `find`, `page` and `bind` mark those values hidden, so output, logs and `toJson` leave them out until `->reveal()`. `create` and `update` accept hidden values and store the real value. A hidden value written to a column that is not hidden returns `invalid_field`, and a primary key cannot be hidden. Raw `sql.query` rows are not marked until you check them as a type. Needs a compiler with `hidden` (after 0.6.0).

## Unique fields

Flag a field in a model block, `title: Title(unique)`. The model records it in `unique`. Declare a table-wide `UNIQUE` constraint on each flagged column in the migration, because the database decides. The label comes from a follow-up lookup, so it can name the field when a different constraint (NOT NULL, CHECK) failed while the value exists elsewhere, and a concurrent change can mislabel it. On PostgreSQL a failed statement aborts an open transaction, so the lookup is skipped and the result stays `sql_constraint`. Keep authorization in the application. When `create` or `update` fails on a constraint and a flagged field holds that value, the result is `{ok: false, code: "unique", field: "title"}`. `orRefuse()` answers it. Any other constraint failure, such as a duplicate key, keeps `sql_constraint`, so answer 409. Result text never includes SQL or driver messages. Needs a compiler with field flags (F21).

## Rules in the database

`Book->schema(sql.dialect())` returns the `CREATE TABLE` statement for a model: column types, the key, `NOT NULL`, `UNIQUE` for flagged fields, and a `CHECK` for each value rule SQL can express. Length (`min`, `max` on text), integer bounds, `oneOf`, `not` and enum members become `CHECK`s. `pattern` does not, because regular expression dialects differ. `create` and `update` check it instead. A `NULL` passes every `CHECK`, so nullable fields stay nullable. A rule describes the stored value, which the language has already trimmed and case-mapped (`trim`, `lower`, `upper`), so the `CHECK` does not map it again and a write that skips the type is checked as written. Text length counts characters, and an embedded NUL is not supported. Use the statement in a `sql.migration(...)` as it is.

`create` and `update` check these rules before they write, and return `{ok: false, code: "check", field}` when the value of `field` breaks one. A unique field gives `{code: "unique", field}`. `orRefuse()` answers both. Neither result carries SQL or driver text. Any other constraint failure stays `sql_constraint`. Tested on SQLite and PostgreSQL, which uses `char_length` and `BIGINT`.

## Route-model binding

A routes handler or guard can take a model directly, as in `fn show(book: Book)`. The compiler calls `Book->bind(text)` with the path or query text. `bind` accepts canonical positive decimals for an integer key and text for other keys. Malformed text or a missing row gives `null`, so the route answers 404 without running the handler. A database failure throws `Unavailable` (500).

## Exposed models

Needs a compiler with plan step 19. A route handler may return a `Book` only when the header says `orm Book(table: "books", exposed) { ... }`. ⚠️ In a program that imports this package, a handler whose result is `any`, `map` or an untyped `list` no longer compiles (`KS_EXPOSE`). Declare a struct or `list<Book>`.

## IDs and relations

```kscript
import "kscript/orm" as orm

orm User(table: "users") { id: orm.Id, name: string, posts: orm.HasMany<Post>, profile: orm.HasOne<Profile> }
orm Post(table: "posts") { id: orm.Id, author: User.Id, title: string, comments: orm.HasMany<Comment> }
orm Comment(table: "comments") { id: orm.Id, post: Post.Id, text: string }
orm Profile(table: "profiles") { id: orm.Id, user: User.Id(unique), bio: string }

let user: User = User->with([.posts])->find(1).row ?? {}
for post in user.posts->all() => echo post.title

// The newest posts first, each with its comments.
let posts = Post->latest()->with([.comments])
for user in User->with([.posts], from: posts)->rows(20) {
    for post in user.posts->all() => echo "{post.title}: {post.comments->all().length}"
}
```

| Rule | Detail |
| --- | --- |
| IDs | `orm.Id` is a positive integer. It gives the model its own type, such as `User.Id` |
| Link | The other model needs a field typed as this model's ID. Index that column in the migration. With several, name one: `orm.HasMany<Post>(by: .author)` |
| Key | The `orm.Id` field must be the primary key. ⚠️ With `key:` naming another field, a model with a relation throws `ModelError`. It loaded wrong rows before |
| Loading | Only `with` loads. Each named relation costs one extra query for up to 200 rows together. Reading a property never queries |
| `from:` | How to read the related rows: a query of that model with its own `where`, `orderBy` and `with`. Another model throws `ModelError`. Without it they are ordered by key |
| More levels | Give `from:` a query with its own `with`. ⚠️ `with([.posts.comments])` is not supported, and the compiler answers `KS_TYPE` |
| A second `with` | Adds to the first. Naming a relation again replaces its `from:` |
| Not loaded | `loaded` is false. `all()` and `one()` throw `NotLoaded` |
| JSON | A relation that was not loaded is left out. A loaded one is written under its field name: `"posts": [...]` (`[]` when empty), `"profile": {...}` or `null` |
| Limits | At most `orm.relatedRows` (1000) related rows for each relation and level, else `relation_limit`. The service holds about 8,190 values in one answer, so 1000 rows of more than 8 columns can give `sql_limit`. ⚠️ Rows and all their relations together must fit in 1 MB, else the script stops with `KS_VALUE_LIMIT`. A row under several parents counts each time. A second row for a `HasOne` is `schema_mismatch` |
| Writing | A relation is not a column. `schema` leaves it out, and naming it in `create` or `update` is `invalid_field` |
| Authorization | A relation returns every linked row. Check ownership in the application |

⚠️ JSON of a row with a relation field no longer checks back into the model, because the field is missing or is a plain list. Decode into a struct of your own, or read the row again. A relation value you build yourself, such as `{items: [], loaded: false}`, is written as it is. Needs a compiler with `jsonAs` (the first release after 0.12.0).

Check: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-relations.test.kscript`.

## The ID of one of several models

⚠️ Needs a compiler with [`Post.Id | Video.Id`](https://github.com/orimovo/kscript-lang/blob/main/docs/language.md#the-id-of-one-of-several-models), newer than 0.13.0.

```text
orm Comment { id: orm.Id, target: Post.Id | Video.Id, text: string }
orm Post { id: orm.Id, comments: orm.HasMany<Comment> }

Comment->create({id: 1, target: {type: "post", id: 3}, text: "Hi"})
let post: Post = Post->with([.comments])->find(3).row ?? {}
```

| Rule | Detail |
| --- | --- |
| Columns | `target_type`, with a `CHECK` that lists the models, and `target_id`. Another field may not use either name |
| Index | Add one on `(target_type, target_id)` in the migration |
| Loading | `with` on the other side matches the model and the ID, in one query. The target itself is not loaded: `match` it, then `find` |
| Finding | `Comment->where(target: {type: "post", id: 3})` |
| Refused | An unlisted model or a partial value is `invalid_field`. `unique` on such a field throws `ModelError` |
| ⚠️ No foreign key | One column cannot refer to several tables. Deleting a post leaves its comments, and a new row with that ID gets them |

Check: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-targets.test.kscript`.

## Many to many

⚠️ Needs the first compiler release after 0.11.0.

```text
orm Post(table: "posts") { id: orm.Id, title: string, tags: orm.ManyToMany<Tag> }
orm Tag(table: "tags") { id: orm.Id, name: string, posts: orm.ManyToMany<Post> }

let tables = [Post->schema(dialect), Tag->schema(dialect)]
let plan = [sql.migration(1, [tables, Post->linkSchema(dialect)]->flatten(), ["DROP TABLE post_tag", "DROP TABLE tags", "DROP TABLE posts"])]

Post->link(1, .tags, 7)
let post: Post = Post->with([.tags])->find(1).row ?? {}
```

| Rule | Detail |
| --- | --- |
| Hidden table | `post_tag`, at most 63 characters: both model names in lower case with underscores, in alphabetical order. Columns `post` and `tag`. The pair is the primary key, and each side has an index |
| Creating it | `linkSchema(dialect)` returns the statements for a migration. Take them from **one** side: both sides share the table, and a second `CREATE TABLE` fails. The migration's `down` drops it by name |
| `link`, `unlink` | Add or remove one pair. `affected` is 0 when a row or the link is missing. An existing link is `sql_constraint` |
| Your own table | `orm.ManyToMany<Tag>(through: PostTag)`, where `PostTag` is a model with one `Post.Id` and one `Tag.Id` field. It has its own `schema`, and you create its rows. `link`, `unlink` and `linkSchema` do not touch it |
| One model twice | `following: orm.ManyToMany<User>(through: Follow, by: .follower)` |
| Loading | One query for each named relation. Each linked row appears once. The same limit and hidden fields as `HasMany` |
| ⚠️ Deleting | Deleting a post or tag leaves its pairs. They load nothing, but a new row with the same ID gets them back. `unlink` first, or do not reuse IDs |

Check: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-many.test.kscript`.
