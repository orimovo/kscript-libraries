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

Each field type maps to a column kind: `int`, `float`, `bool`, `string`, `email`, `uuid` and `slug`. A refinement or enum of `string` stores text. A nullable type such as `float?` adds the field to `nullable`. Pass `key: "book_id"` in the header for another key. Defaults such as `days: int = 0` are accepted but not used yet. Other types throw `ModelError`. See [the model test](../../tests/storage-model.test.kscript).

Declare the actual unique key with `key: "book_id"` when it differs from `id`. Names use lowercase ASCII letters, digits and underscores, starting with a letter or underscore. Only declared fields are projected or writable. Use `nullable: ["price"]` to permit null values. Create requires every declared field. Update accepts only a nonempty subset and cannot change the key. Values are bound separately on both databases.

Supported fields are `integer`, `text`, `real`, `boolean`, `email`, `uuid` and `slug`. Store the last three as text columns. The package expects native KScript values when writing and revalidates them when reading. Invalid native text fails the language type check. SQLite boolean columns must hold zero or one. Application-specific interfaces can check the complete result at the read boundary, as shown by [Book](../../tests/storage-types.kscript) and the [CRUD tests](../../tests/storage.test.kscript).

Check `ok` and `code` first. An absent record gives a successful lookup with `row == null`. Mutations report `affected`. Pages contain up to 100 rows ordered by the key. An invalid field, type or attempted key change returns `invalid_field`. Keep ownership checks in the application. A model declaration grants no row-level authorization.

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
| `rows(limit, offset: 0)` | A `list` of the model, ordered by key, at most 100. `page` returns the same rows with a code |

The compiler checks each field and value, and every value is a bound parameter. A condition holds for `find`, `findBy`, `rows`, `page`, `bind`, `update` and `delete`: `Post->where(author: me)->update(4, {title: "x"})` changes nothing when post 4 is another author's. `create`, `link`, `unlink`, `schema` and `linkSchema` throw `ModelError` after a `where`. A failed read in `findBy` and `rows` throws `Unavailable`. Compare a hidden column with its plain value. Only equality is built. ⚠️ `rows` gives untyped maps before a compiler newer than 0.13.0. Bind them as `list<Post>` there.

Check: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-where.test.kscript` and `python3 -B tests/orm_queries.py KSCRIPT SERVICES`, which counts the queries of a relation.

## Hidden fields

Declare `secret: hidden string`, or use a `hidden` type. Rows from `find`, `page` and `bind` mark those values hidden, so output, logs and `toJson` leave them out until `->reveal()`. `create` and `update` accept hidden values and store the real value. A hidden value written to a column that is not hidden returns `invalid_field`, and a primary key cannot be hidden. Raw `sql.query` rows are not marked until you check them as a type. Needs a compiler with `hidden` (after 0.6.0).

## Unique fields

Flag a field in a model block, `title: Title(unique)`. The model records it in `unique`. Declare a table-wide `UNIQUE` constraint on each flagged column in the migration, because the database decides. The label comes from a follow-up lookup, so it can name the field when a different constraint (NOT NULL, CHECK) failed while the value exists elsewhere, and a concurrent change can mislabel it. On PostgreSQL a failed statement aborts an open transaction, so the lookup is skipped and the result stays `sql_constraint`. Keep authorization in the application. When `create` or `update` fails on a constraint and a flagged field holds that value, the result is `{ok: false, code: "unique", field: "title"}`. Answer 422 with `path: field`. Any other constraint failure, such as a duplicate key, keeps `sql_constraint`, so answer 409. Result text never includes SQL or driver messages. Needs a compiler with field flags (F21).

## Rules in the database

`Book->schema(sql.dialect())` returns the `CREATE TABLE` statement for a model: column types, the key, `NOT NULL`, `UNIQUE` for flagged fields, and a `CHECK` for each value rule SQL can express. Length (`min`, `max` on text), integer bounds, `oneOf`, `not` and enum members become `CHECK`s. `pattern` does not, because regular expression dialects differ. The type checks it when the value is typed. A `NULL` passes every `CHECK`, so nullable fields stay nullable. A rule describes the stored value, which the language has already trimmed and case-mapped (`trim`, `lower`, `upper`), so the `CHECK` does not map it again and a write that skips the type is checked as written. Text length counts characters, and an embedded NUL is not supported. Use the statement in a `sql.migration(...)` as it is.

When `create` or `update` fails on a constraint, the result is `{ok: false, code: "check", field}` if the value of `field` breaks its rule, and `{code: "unique", field}` for a unique field. Answer 422 with `path: field`. Neither result carries SQL or driver text. Any other constraint failure stays `sql_constraint`. Tested on SQLite. PostgreSQL uses `char_length` and `BIGINT` and is not tested here.

## Route-model binding

A routes handler or guard can take a model directly, as in `fn show(book: Book)`. The compiler calls `Book->bind(text)` with the path or query text. `bind` accepts canonical positive decimals for an integer key and text for other keys. Malformed text or a missing row gives `null`, so the route answers 404 without running the handler. A database failure throws `Unavailable` (500).

## Exposed models

Needs a compiler with plan step 19. A route handler may return a `Book` only when the header says `orm Book(table: "books", exposed) { ... }`. ⚠️ In a program that imports this package, a handler whose result is `any`, `map` or an untyped `list` no longer compiles (`KS_EXPOSE`). Declare a struct or `list<Book>`.

## IDs and relations

```kscript
import "kscript/orm" as orm

orm User(table: "users") { id: orm.Id, name: string, posts: orm.HasMany<Post>, profile: orm.HasOne<Profile> }
orm Post(table: "posts") { id: orm.Id, author: User.Id, title: string }
orm Profile(table: "profiles") { id: orm.Id, user: User.Id(unique), bio: string }

let user: User = User->with([.posts])->find(1).row ?? {}
for post in user.posts->all() => echo post.title
```

| Rule | Detail |
| --- | --- |
| IDs | `orm.Id` is a positive integer. It gives the model its own type, such as `User.Id` |
| Link | The other model needs a field typed as this model's ID. Index that column in the migration. With several, name one: `orm.HasMany<Post>(by: .author)` |
| Key | The `orm.Id` field must be the primary key. ⚠️ With `key:` naming another field, a model with a relation throws `ModelError`. It loaded wrong rows before |
| Loading | Only `with` loads. Each named relation costs one extra query for all the rows together. Reading a property never queries |
| Not loaded | `loaded` is false. `all()` and `one()` throw `NotLoaded` |
| JSON | A relation that was not loaded is left out. A loaded one is written under its field name: `"posts": [...]` (`[]` when empty), `"profile": {...}` or `null` |
| Limits | At most `orm.relatedRows` (1000) related rows a read, else `relation_limit`. One level. A second row for a `HasOne` is `schema_mismatch` |
| Writing | A relation is not a column. `create`, `update` and `schema` ignore it |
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
