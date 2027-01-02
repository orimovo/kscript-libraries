# kscript/orm

Describe a table once as a model. Then save, find, filter and join its rows. The compiler checks every field, value and condition.

Take request data into a shape of your own and give the shape to `create` or `update`. A field you leave out of the shape cannot be set by a visitor. Never bind a request body to the model's own type. See [request data](#request-data).

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

type Title with [string] { trim, min: 1, max: 60 }
orm Author { id: orm.Id, name: string(unique), books: orm.HasMany<Book> }
orm Book { id: orm.Id, author_id: Author.Id, title: Title, pages: int = 100, author: orm.BelongsTo<Author> }

database.migrate([database.tables([Author, Book])])

let ada = Author->create(name: "Ada")
let dune = Book->create(author_id: ada.id, title: " Dune ")
echo "{dune.id}: {dune.title}, {dune.pages} pages"

let longer = Book->update(dune.id, pages: 412)
for book in Book->where(.pages > 300)->latest()->rows(20) => echo book.title
```

It prints `1: Dune, 100 pages` and `Dune`.

Follow the [SQL setup](../kscript-sql/README.md) first, and give the program service access to `kscript/sql`, `kscript/orm` and [kscript/database](../kscript-database/README.md). Needs KScript 0.17.0.

## Request data

```kscript
import "kscript/database" as database
import "kscript/orm" as orm
import "kscript/routes" as routes

orm Member { id: orm.Id, name: string(unique), bio: string, role: string = "user" }

// What a visitor may choose. `role` is not in it.
struct Profile { name: string, bio: string }

database.migrate([database.tables([Member])])

fn join(input: Profile): string => Member->create(input).role
fn edit(id: Member.Id, input: Profile): string => Member->update(id, input).role

routes {
    post("/members", join)
    put("/members/:id", edit)
}
```

A body of `{"name":"ann","bio":"Hi","role":"admin"}` to either route answers `user`: `role` is not read. This also needs [kscript/routes](../kscript-routes/README.md) with `"listen": true`. Anybody may call these two routes, so in a real site [check who asks](../kscript-auth/README.md) before a change.

## Models

| In the block | Meaning |
| --- | --- |
| `id: orm.Id` | The database numbers the row. `create` takes no ID and gives the row back with it |
| `id: orm.Uuid` | You give the key, a uuid in small letters, to `create`. `Country.Id` then links to the model as it does for `orm.Id`. ⚠️ Needs a KScript release later than 0.18.0 |
| `code: orm.Code` with `key: "code"` | The same for a code or another text, 1 to 191 characters. ⚠️ Needs a KScript release later than 0.20.0 |
| `int`, `float`, `bool`, `string`, `email`, `uuid`, `slug` | A column. A type of your own, or an enum of text, works too |
| `money`, `handle`, `ip`, `cidr`, `mac`, `semver`, `hex`, `port`, `duration` | See [money and other types](#money-and-other-types) |
| `price: float?` | May be null |
| `pages: int = 100` | Used when you leave the field out |
| `name: string(unique)` | No two rows with the same value |
| `secret: hidden string` | Read as a hidden value: never in output, logs or JSON |
| `password: hidden string(hashed)` | [Kept as a hash](#hashed-fields), never as the text |
| `author_id: Author.Id` | The ID of an author. The table gets a foreign key |
| `rule starts < ends` | Checked before anything is saved |

A hidden field may be named in a list of fields, and comes back hidden. `kscript/orm` refuses to sort, group or search by one (`ModelError`). A field chosen from outside is refused in both.

### Email columns

An address stays as it was typed, and every other letter case is the same address.

| With `address: email(unique)` | |
| --- | --- |
| `findBy`, `where`, `ask` | `ANN@x.test` finds `Ann@x.test`. Also `!=`, `in`, `startsWith`, `endsWith` and `contains` |
| `unique`, `index:`, `unique:` | The index is over `lower(address)`, so two spellings are one value |
| A table that holds both spellings | `db migrate` stops and names the two rows by their key |
| ⚠️ An email that is the key | Compared exactly, as every key |
| ⚠️ A database made before the field was an `email`, or by an older `kscript/orm` | Run `kscript db make` and `kscript db migrate` before you serve it. Until then two spellings can be saved. `findBy(address:)` takes the one that is written as asked, but `where(address:)->updateAll` and `deleteAll` reach both |
| `Model->schema(dialect)` | `unique` and `unique:` hold for every spelling. It makes no `index:`: make tables with `database.tables` |
| ⚠️ A rule of the model | Compares exactly |
| Order, `distinct`, `countBy` | As written: the two spellings stand apart |

The table name is the model name in snake case and plural: `BlogPost` is `blog_posts`, `Category` is `categories`. Write `orm Shelf(table: "shelves")` for another one. A key of your own is `key: "code"` in the header, and then `create` takes it.

A key can be several columns, named in the header. `find`, `update` and `delete` then take them by name:

```text
orm Stock(key: ["shop", "item"]) { shop: string, item: int, count: int }

Stock->find({shop: "north", item: 7})
```

A key of several columns has 2 to 4 of them, each a number or a text. The model has no `orm.Id`, no relations and no `claim`, and no other model links to it.

## A further database

A model is in the database of `database` unless its header names one of [`databases`](../kscript-sql/README.md#another-database), which `kscript.json` lists:

```text
orm Sale(database: "reports") { id: orm.Id, total: int }
```

| | |
| --- | --- |
| Reads and writes | Every verb goes there, also in a `parallel` entry |
| The name | Written as text in the header, and listed: else the program does not build |
| Relations and references | Between models of one database only: `ModelError` |
| Table names | Still unique over all models of the program |
| ⚠️ `->atomic()` | Not there. A call in an atomic function throws `InTransaction` |
| ⚠️ MySQL and MariaDB | `claim` and writes that need a transaction for their row throw `ModelError` |
| ⚠️ One of several models | A field such as `Post.Id \| Video.Id` is for the database of `database` |
| Needs | A KScript after 0.18.0 and the services of its release |

Test: [named_model.py](../../tests/named_model.py).

## Hashed fields

```kscript
import "kscript/orm" as orm
import "kscript/database" as database
import "kscript/crypto" as crypto

type Password with [string] { min: 12, max: 200 }
orm Member { id: orm.Id, name: string, password: hidden Password(hashed) }
database.migrate([database.tables([Member])])

let ann = Member->create(name: "ann", password: "correct horse battery")
echo crypto.verifyPassword("correct horse battery", ann.password->reveal())
```

It prints `true`. The column holds an Argon2id hash. The service makes it, so `kscript-services.json` needs `"crypto": true`. Without it the write throws `Unavailable` and saves nothing. The program also needs `kscript/crypto`, with service access, to check a password.

| | |
| --- | --- |
| `create`, `update`, `updateAll`, `claim`, `fake` | Hash what you give |
| `save` | Never writes the field. A record with a new value throws `ModelError` with code `hashed_field`: use `update` |
| `save` of a record with `null` there | Leaves the stored hash. `update(id, password: null)` clears it |
| A value that already is such a hash | Refused with `Validation`, code `hashed` |
| `where`, `findBy` | `null` only. Read the row, then `crypto.verifyPassword` |
| `unique`, `unique:`, `index:`, a default, a rule of the model | Refused |
| The type of the field | Checks what you give. A record holds the hash, so a type that refuses one is refused: a `max` below 128, a `pattern`, a list or case folding |
| ⚠️ `trim` | The hash is of the trimmed text. Trim before you verify |
| `creating` and `saving` hooks | See the text as given |
| Longer than 1,024 bytes, or empty | Refused with `Validation`, code `rule` |

**What `hashed` protects:** someone who reads the table, a backup of it or a record does not read the password.

**What it does not:**

| | |
| --- | --- |
| A weak password | The hash can be guessed at by someone who has it. Ask for a length |
| The text before it is hashed | Your program, its hooks and the request still hold it. Do not log it |
| Written SQL | `sql.execute`, a seeder in SQL or another program can store anything |
| Rows from before the flag | Stay as they are. Set each with `update`: `save` refuses a row that holds no hash |
| Guessing at your sign-in | Nothing here counts attempts. For accounts use [kscript/auth](../kscript-auth/README.md) |
| A value you must read back | A hash cannot be turned back. It is no place for an API key |

## Money and other types

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Item { id: orm.Id, price: money, server: ip, at: port = 443, wait: duration = "30s" }
database.migrate([database.tables([Item])])

Item->create(price: GBP12.50, server: "10.0.0.2")
Item->create(price: GBP3, server: "10.0.0.9", wait: 5m)

echo Item->orderBy(.price)->rows(10)->map(fn(item) => item.price)
echo Item->sum(.price)
echo Item->where(price: GBP3)->findBy(server: "10.0.0.9")?.wait
```

It prints `[GBP3.00, GBP12.50]`, `GBP15.50` and `5m`.

| Type | Columns |
| --- | --- |
| `money` | `price`, a whole number of the smallest unit (pence), and `price_currency`, such as `GBP` |
| `duration` | A whole number of milliseconds |
| `port` | A whole number |
| `handle`, `ip`, `cidr`, `mac`, `semver`, `hex` | Text in its standard form, so `==` finds every spelling |

| Money | |
| --- | --- |
| `==`, `!=`, `in` | Amount and currency together: `GBP1` is not `EUR1` |
| `sum`, `average`, `min`, `max`, `sumBy` | Money, or null when no row has a value. `average` rounds as money division does |
| `orderBy` | By amount |
| ⚠️ Two currencies | An order or a total over rows of two currencies throws `ModelError` with code `currencies`. Narrow them with `where` |
| ⚠️ Not for money | `unique` on the field alone (use `unique:`), `distinct`, `countBy`, `ask`, `.price > …`, `rule` |

| Limit | |
| --- | --- |
| ⚠️ `ip`, `cidr`, `semver` | No `orderBy`, `min` or `max`: their text would sort `10.0.0.9` after `10.0.0.10`. `distinct` and `countBy` sort them as text |
| ⚠️ Conditions | `.field == value` works for `handle`, `ip`, `money` and `duration`. For `cidr`, `mac`, `semver`, `hex` and `port` write `where(at: 443)` |
| ⚠️ Defaults | Write money and durations as text: `wait: duration = "30s"` |
| `list<money>`, `list<ip>`, … | Kept as JSON text, like other lists |

## Lists, unique sets and indexes

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Vote(unique: [["poll_id", "voter"]], index: ["voter"]) { id: orm.Id, poll_id: int, voter: string, tags: list<string>, meta: map? = null }
database.migrate([database.tables([Vote])])

let vote = Vote->create(poll_id: 1, voter: "ada", tags: ["early"], meta: {from: "web"})
echo Vote->find(vote.id)?.tags

fn again(): string {
    let copy = Vote->create(poll_id: 1, voter: "ada", tags: []) catch Validation => return err.errors[0].code
    return "saved"
}
echo again()
```

It prints `[early]` and `unique`.

| In the model | Meaning |
| --- | --- |
| `tags: list<string>`, `meta: map?`, a struct | Kept as JSON text and read back typed. A condition compares it with `null` only, and no order, group or index takes it |
| `unique: [["poll_id", "voter"]]` | No two rows with the same pair. One name alone is `name: string(unique)` |
| `index: ["voter", ["poll_id", "voter"]]` | An index to read by, on one field or several |

`database.tables` and `kscript db make` write both. ⚠️ Taking one out of the model leaves it in the database.

Models that share fields through an interface can share their rules too, as an `orm.Shared`:

```text
interface Slugged { slug: string, section: string = "a" }

fn slugged(): orm.Shared => orm.Shared(unique: ["slug"], index: ["section"], saving: shout)

orm Book(shared: slugged()) with [Slugged] { id: orm.Id, title: string }
orm Film(shared: slugged()) with [Slugged] { id: orm.Id }
```

`orm.Shared` takes `unique:`, `index:` and the hooks of a header. `shared:` takes one or a list, and adds to what the header says. A hook that is given twice is refused. A step on the rows of every model is a function with `self: orm.Model`.

## Owned rows

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Note with [orm.Owned] { id: orm.Id, text: string }
database.migrate([database.tables([Note])])

let mine = Note->ownedBy("ann")
let note = mine->create(text: "milk")
Note->ownedBy("bob")->create(text: "bread")
echo mine->all()->map(fn(found) => found.text)
echo "{note.owner} {Note->ownedBy("bob")->find(note.id)} {Note->anyOwner()->count()}"
```

It prints `[milk]` and `ann null 2`.

`with [orm.Owned]` adds `owner`, the user's subject or any other text. Forgetting whose rows you read is an error, not a leak.

| Call | Result |
| --- | --- |
| `Note->ownedBy(user.subject)` | Only that owner's rows, for every read, count, change and delete. `create` writes the owner |
| `Note->anyOwner()` | Every row, for a task or an administrator. It cannot `create` |
| `Note` without either | Refused with `ModelError`, also in route-model binding: find the row in the handler |

| Rule | |
| --- | --- |
| Changing the owner | Refused. Only `anyOwner()->update(id, owner: …)` gives a row away |
| Relations, `having`, `counts` | Owned rows on the other side keep to the same owner. From a model that has no owner, say it: `from: Note->ownedBy(me)` |
| `link`, `unlink`, `toggle`, `sync` | Both rows must be the owner's. So from a model that has no owner they are refused for owned rows: call them on the owned model |
| An ID in a row of an owner | `create`, `update`, `save` and `updateAll` take the ID of your own row, or of a row without an owner. Another's reads as a missing one: `Validation` `reference` |
| ⚠️ A bare `Note.Id` | It is checked against a column named `owner`. When the other model's owner field has another name, or `owner` there means something else, add its `BelongsTo` relation |
| ⚠️ A model without an owner | Nothing checks whose row its ID names, link models included. Check `Note->ownedBy(me)->find(id)` first |
| ⚠️ Written SQL | `sql.query` knows no owner. `fromSql` needs `anyOwner()` alone |
| Unique values | Unique among all owners. `unique: [["owner", "slug"]]` makes them unique for each owner |

A guest needs no table of its own: keep `guestId` of [kscript/auth](../kscript-auth/README.md) as the owner, and move the rows at sign-up.

```kscript fragment
let guest = auth.guestId(request)
let cart = Note->ownedBy(guest.id)
// only after the sign-in was checked
cart->handOver(user.subject)
http.redirect("/")->addCookie(auth.forgetGuest())
```

| `handOver(to)` | |
| --- | --- |
| ⚠️ When | Only after the sign-in is checked. `to` comes from the checked session, never from the request |
| ⚠️ The guest id | Forget it afterwards, so the next person at this browser starts with none |
| How | One statement, so one transaction. It gives the number of rows that moved |
| What moves | Every row of the owner, or those that `where` keeps. Deleted rows too after `withDeleted()` |
| Refused | Without `ownedBy`, after `anyOwner()`, or to the same owner |
| Clash | A second row of a `unique:` set of the new owner throws `Conflict`, and nothing moves |
| ⚠️ Several models | Hand each one over, in one `->atomic()` change |

## Save

| Call | Result |
| --- | --- |
| `Book->create(title: "Dune", author_id: 1)` | The new row |
| `Book->create(book)` | The same from a whole record, such as checked form data. An ID in it is left out |
| `Book->update(id, pages: 412)` | The row with those fields changed |
| `Book->save(book->set("title", "Emma"))` | The row with every field of the record saved |
| `Book->upsert({code: "a1", title: "Dune"}, .code)` | Creates the row, or updates the one with that value in the primary key or a `unique` field. A field you leave out keeps what the row holds |
| `Book->delete(id)` | True, or false when there was no such row |

A field that you write yourself, as `book.pages = 412` on a `var` row, changes only the row in memory: save it with `save`. ⚠️ Needs a KScript release later than 0.25.0.

Nothing is saved unless every value passes its type and the rules of the model. Each call either works or throws, so there is no code to check:

| Thrown | When | [routes](../kscript-routes/README.md) answers |
| --- | --- | --- |
| `Type` | A field is missing, or a value breaks its type or a rule. `errors` lists each field | 422 when the handler reads the form as the model |
| `Validation` | The stored data refuses the change. `errors[0].path` is the field and `.code` says why: `unique` for a value another row has, `reference` for an ID that leads to no row, `rule` when an `update` and the stored row break a rule together | 422 |
| `NotFound` | `update` or `save` found no row | 404 |
| `Conflict` | The key you chose is taken, or other rows still need the row you delete | 409 without a body, unless you catch it |
| `Unavailable` | The database failed. `code` says how | 503 without a body |

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Stay { id: orm.Id, guest: string(unique), starts: int, ends: int, rule starts < ends }
database.migrate([database.tables([Stay])])

fn book(guest: string, starts: int, ends: int): string {
    let stay = Stay->create({guest: guest, starts: starts, ends: ends}) catch Validation => return "taken: {err.errors[0].path}"
    return "stay {stay.id}"
}
echo book("Sam", 3, 5)
echo book("Sam", 6, 7)
```

It prints `stay 1` and `taken: guest`.

| Good to know | |
| --- | --- |
| Rules and `update` | `Stay->update(id, ends: 2)` is checked against the stored `starts` in the same statement, so no other change can slip between |
| ⚠️ Data from outside | JSON and forms never take a default. A field that is missing there is refused |
| ⚠️ IDs have gaps | PostgreSQL uses up a number when a `create` fails |
| A stored row that does not fit | A read throws `Unavailable` with code `schema_mismatch`, `path` (the field) and `row` (the key, or null) |
| ⚠️ The key is in that error | `message` and `row` hold the key of the row, so it reaches your logs. Do not use a private text, such as an email address, as the key |
| ⚠️ Do not retry a `create` on it | `create` and `update` read the row back after writing it. If that read throws `schema_mismatch`, the row is already written, and a retry inserts a second one |

## Time stamps and soft deletes

Add `with [..]` to a model. The library keeps the times, and `delete` then keeps the row.

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Post with [orm.Timestamps, orm.SoftDeletes] { id: orm.Id, title: string }
database.migrate([database.tables([Post])])

let post = Post->create(title: "Hello")
echo post.created_at == post.updated_at

Post->delete(post.id)
echo "{Post->count()} {Post->withDeleted()->count()}"

Post->restore(post.id)
echo Post->count()
```

It prints `true`, `0 1` and `1`.

| `with [..]` | Fields | What happens |
| --- | --- | --- |
| `orm.Timestamps` | `created_at`, `updated_at` | `create` writes both. `update`, `save`, `delete` and `restore` move `updated_at` |
| `orm.SoftDeletes` | `deleted_at` | `delete` writes it. Every read, count, relation and `ask` line leaves the row out |

| Call | Result |
| --- | --- |
| `Post->touch(id)` | The row with `updated_at` set to now |
| `Post->withDeleted()->find(id)` | Reads deleted rows too |
| `Post->onlyDeleted()->rows(20)` | Only the deleted rows |
| `Post->restore(id)` | Takes a delete back. True, or false when there was nothing to take back |
| `Post->forceDelete(id)` | Removes the row for good |

| Good to know | |
| --- | --- |
| A time | Text in UTC, `2026-12-25T10:00:00Z`, so it sorts by time: `Post->latest(.created_at)` |
| ⚠️ A unique value | Stays taken by a deleted row |
| ⚠️ A person's data | A soft delete keeps it. Use `forceDelete` when it must go |
| ⚠️ Rows that point to it | A soft delete leaves them, also with `cascade`: `cascade` and `setNull` run only on `forceDelete` |
| ⚠️ Tokens and memberships | Those of a deleted owner are still there. Check the owner too: `User->find(token.user_id)` is null |
| A new pointer to it | `create` and `update` refuse the ID of a deleted row (`Validation`), and `link` throws `NotFound`. A column that is not `deleted_at` is known only through a `BelongsTo` |
| `with` and a relation | A deleted row is not loaded. Say `from: Post->withDeleted()` to load it |
| The three times | `create`, `update` and `save` leave yours out, so a request cannot choose them. Bring in old times with SQL |
| A table that is there | `timestamps()` and `softDeletes()` of [kscript/migration](../kscript-migration/README.md) add the columns. Old rows hold `null` |
| Your own fields | `made: orm.CreatedAt?`, `changed: orm.UpdatedAt?` and `gone: orm.DeletedAt?` work without `with` |
| ⚠️ The name `deleted_at` | Belongs to soft delete. A model that has it without soft delete is refused where it is declared. Add `with [orm.SoftDeletes]` and leave the field out, or name yours otherwise, such as `removed_at` |

## Dates and times

A field may be a `date` or a `datetime`. It needs a KScript release that has these types.

```kscript fragment
orm Book { id: orm.Id, title: string, published: date, sold: datetime? = null }

Book->create(title: "Dune", published: "2026-03-01")
Book->where(.published > "2026-01-01")->count()
```

The column holds the text, `2026-03-01` or `2026-12-25T10:00:00Z`, so it sorts by time. Every read gives the type back, also `max`, `min`, `pluck` and the groups. A value that is no date is refused. A stored text that is no date throws `Type`, and the error names the field and the row.

⚠️ A `string` column that you turn into `datetime` keeps its old text, so `where`, `orderBy` and `after` compare that raw text for old rows.

## Hooks

A function named in the header runs around every write of one row, so no caller can go round it.

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

fn slugged(values: map): map {
    if values->get("title", null) == null { return values }
    let title: string = values["title"]
    return values->set("slug", title->lower()->replace(" ", "-"))
}
fn announce(post: map) { echo "new post: {post.slug}" }

orm Post(saving: slugged, created: announce) { id: orm.Id, title: string, slug: string = "" }
database.migrate([database.tables([Post])])
echo Post->create(title: "Dune Part Two").slug
```

It prints `new post: dune-part-two` and `dune-part-two`.

| Hook | Runs | Gets |
| --- | --- | --- |
| `creating` | Before `create` | The values. It gives nothing back, or all of them, changed or with more |
| `saving` | Before `create`, `update`, `save` | The values, or only those being changed |
| `created`, `saved` | After the row is written | The row |
| `deleting`, `deleted` | Around `delete` and `forceDelete` | The row |

| Rule | |
| --- | --- |
| Refuse a write | Throw in `creating`, `saving` or `deleting`: nothing is written |
| ⚠️ Taking a value out | Refused with `ModelError` code `hook_field`. To stop a value, throw |
| One change | Call the write in an `->atomic()` function, and what a hook writes is saved or undone with the row |
| Values a hook sets | Checked against the type and rules. Not the key, a field with a `pattern` or one that a `rule` line reads |
| Bulk verbs | `updateAll` and `claim` are refused with a `saving` or `saved` hook, `deleteAll` and `forceDeleteAll` with a `deleting` or `deleted` one |
| ⚠️ No hook runs for | `touch`, `restore`, `handOver`, and rows the database itself deletes or clears (`cascade`, `setNull`) |

## Find and filter

| Call | Result |
| --- | --- |
| `Book->find(id)` | The row, or null |
| `User->findBy(email: address)` | The one row that matches, or null. Two matching rows throw `ModelError`, so name a unique field |
| `Book->where(author_id: 1, pages: 412)` | Every named field must be equal. `null` means the field is null |
| `Book->where(.pages > 300 and .title->contains("sea", ignoreCase))` | A condition over the fields |
| `Book->search(text, [.title, .body])` | The rows that hold every word, best match first. See [Search by words](#search-by-words) |
| `->rows(20, offset: 40)` | At most 100 rows |
| `->paginate(20, page: text)` | `items`, `page`, `lastPage`, `total`, `from`, `to`, `hasMore`. Text that is no page number is page 1 |
| `->cursorPaginate(20, cursor: text)` | `items` and `next`, null on the last page. A row added or deleted meanwhile moves no page. Text that is no cursor of this order is the first page. ⚠️ Sort only by columns that the client may know: the cursor shows the names of the table and the sort columns, the sort values and the key, and a client can write one and try values |
| `->orderBy(.price, desc)`, `->latest()`, `->oldest(.day)` | The order. A second `orderBy` sorts the rows the first left equal |
| `->count()`, `->sum(.pages)`, `->average(.pages)`, `->min(.price)`, `->max(.price)` | One figure over the rows that match |

For a sort that a visitor chooses, declare the fields you allow in an enum:

```kscript fragment
enum BookSort { title, pages }
fn shelf(by: BookSort): list<Book> => Book->orderBy(by)->rows(20)
```

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Book { id: orm.Id, title: string, pages: int, price: float?, shelf: string = "new" }
database.migrate([database.tables([Book])])
Book->create(title: "Dune", pages: 412, price: 9.5)
Book->create(title: "Emma", pages: 474, price: 6.0)
Book->create(title: "The Sea", pages: 195, price: null, shelf: "old")

let thick = Book->where(.pages >= 400 and not (.price > 9))
echo thick->rows(10)->map(fn(book) => book.title)
echo Book->where(.shelf in ["new", "old"] and .title->startsWith("the", ignoreCase))->count()
echo "{Book->count()} books, {Book->sum(.pages)} pages, dearest {Book->max(.price)}"

let page = Book->orderBy(.title)->paginate(2, page: "2")
for book in page.items => echo "{book.title}, page {page.page} of {page.lastPage}"
```

It prints `[Emma]`, `1`, `3 books, 1081 pages, dearest 9.5` and `The Sea, page 2 of 2`.

A condition is made of these. The compiler refuses any other.

| | |
| --- | --- |
| Compare | `==` `!=` `<` `<=` `>` `>=` `in` `not in` |
| Text | `->startsWith(x)`, `->endsWith(x)`, `->contains(x)`, each with `ignoreCase` |
| Join | `and`, `or`, `not`, brackets, or a second `->where(…)` |
| Two fields | `.sold > .stock`, of the same kind. Not money, hidden, a list or a map. ⚠️ Needs a KScript release later than 0.18.0 |
| Worked out | On the left: `->lower()` and `->trim()` on a text, `??` for a value that is missing, and `+`, `-`, `*`, `/` on numbers, as in `.title->trim()->lower() == "sea"`, `(.price ?? 0.0) < 9.0` or `.sold * 2 > 10`. Not on a hidden field, money, a list or a map. No pattern. `/` gives a float, as in the language, and a divisor of zero leaves the side null. ⚠️ Division needs a KScript release later than 0.20.0, the rest one later than 0.18.0 |

| Rule | |
| --- | --- |
| A condition holds everywhere | `Book->where(author_id: me)->update(4, title: "x")` throws `NotFound` when book 4 is another author's. The same for `delete`, `find` and every figure |
| Values never become SQL | Each one is a bound parameter. A field name comes from the model only |
| Null | A row without a price matches `.price == null`, `.price != 5` and `not (.price > 9)`, and never `<` or `>` |
| An empty list | `.id in []` matches nothing |
| Two fields that are null | Are equal. A null has no order, so `.sold > .stock` leaves such a row out and `not (..)` takes it |
| Nothing named | `where({})` and `findBy({})` throw. They never mean every row |
| A column that no migration made | Throws on both databases |
| `ignoreCase` | Folds the letters A to Z only, and so does `->lower()` in a condition |
| A worked out side that is null | Passes no test, so `not (..)` takes the row |
| The character `\u0000` | A text may not hold it, on either database |
| Limits | 64 tests, 8 levels of brackets, 200 values in a list, 256 values together |
| ⚠️ Text order | `orderBy` sorts text as the database does. SQLite puts capitals first. `<` and `>` in a condition compare by character code on both |

Name a step of your own with a function that takes `self: Book.Query`, and return `Book.Query` so that the next call follows. ⚠️ This needs a KScript release later than 0.18.0:

```text
fn novels(self: Book.Query): Book.Query => self->where(.genre == "novel")

Book->novels()->orderBy(.title)->rows(10)
```

## Many rows, groups and counts

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Author { id: orm.Id, name: string, books: orm.HasMany<Book> }
orm Book { id: orm.Id, author_id: Author.Id, title: string, pages: int = 100, shelf: string = "new", tags: orm.ManyToMany<Tag> }
orm Tag { id: orm.Id, name: string, books: orm.ManyToMany<Book> }
database.migrate([database.tables([Author, Book, Tag])])

let ada = Author->create(name: "Ada")
let ben = Author->create(name: "Ben")
let dune = Book->create(author_id: ada.id, title: "Dune", pages: 412)
Book->create(author_id: ada.id, title: "Emma", pages: 474, shelf: "old")
let maths = Tag->create(name: "maths")
Book->sync(dune.id, .tags, [maths.id])

for book in Book->having(.tags, Tag->where(name: "maths"))->all() => echo book.title
echo Author->notHaving(.books)->all()->map(fn(author) => author.name)

let authors = Author->orderBy(.name)->rows(20)
echo Author->counts(.books, authors)
for shelf in Book->countBy(.shelf) => echo "{shelf.key}: {shelf.value}"

echo Book->where(.pages > 450)->updateAll(shelf: "long")
echo Book->orderBy(.title)->pluck(.title)
echo Book->distinct(.shelf)
```

It prints `Dune`, `[Ben]`, `[2, 0]`, `new: 1`, `old: 1`, `1`, `[Dune, Emma]` and `[long, new]`.

| Call | Result |
| --- | --- |
| `Book->all()` | Every row that matches, in the order of `orderBy`, as far as memory goes. ⚠️ One list still holds at most 10,000 items |
| `Book->after(last)->rows(500)` | The rows after the record `last`, to go through any number of rows piece by piece |
| `Book->where(…)->updateAll(shelf: "old")` | Changes every matching row in one statement and gives the number |
| `->where(…)->deleteAll()` | Deletes them, or marks them with `orm.SoftDeletes` |
| `->where(…)->forceDeleteAll()` | Removes them for good, deleted or not |
| `Book->deleteAll(everyRow: true)` | Really every row. `updateAll` and `forceDeleteAll` take it too |
| `Book->countBy(.shelf)` | `key` and `value` for each shelf, `null` last |
| `->sumBy(.shelf, .pages)`, `averageBy`, `minBy`, `maxBy` | The same with a figure of another field |
| `Author->orderBy(.name)->withCount(.books)` | `items`, each a `row` and its `count` of books |
| `Author->counts(.books, authors)` | How many books each of these authors has, in their order. `from:` counts only some |
| `Book->having(.tags, Tag->where(…))` | Only rows with such a related row. `Book->having(.tags)` takes any |
| `Author->notHaving(.books)` | Only rows without one |
| `Book->pluck(.title, limit: 20)` | One column, so long texts are not read |
| `Book->distinct(.shelf)` | Each value once, sorted |
| `Book->pick([.title, .pages], limit: 20)` | Several columns, one map for each row. `unique: true` gives each combination once, sorted by those fields |
| `Book->random()`, `Book->sample(3)` | One row, or some, picked at random without sorting the table |
| `Book->fake(3, values: {shelf: "new"})` | [Made-up rows](#made-up-records) for tests and seeders |
| `Book->where(…)->toSql()` | The SQL and its values that `rows` would send. Nothing runs |
| `Book->dirty(book)` | The fields of a changed record that differ from the stored row |
| `Book->fresh(book)` | The stored row again |
| `Book->create(book->set("title", "Dune II"))` | A copy of a row, with a new ID |
| `Book->sync(id, .tags, [1, 2])` | The links are exactly these |
| `Book->fromSql("SELECT * FROM books WHERE pages > $1", params: [300])` | Your SQL, read as records with their relations. All columns, no `where` |
| `Book->toggle(id, .tags, 1)` | Links them, or unlinks them. True when linked now |

| Good to know | |
| --- | --- |
| ⚠️ No `where` | `updateAll`, `deleteAll` and `forceDeleteAll` refuse, so a forgotten one never changes every row. A search for no text (`startsWith("")`) or `not in []` is no `where`. To mean every row, write `everyRow: true` |
| A rule between fields | `updateAll` must name every field that the rule reads |
| Through another relation | `Note->having(.book, Book->where(author_id: ada.id))` reads the notes of an author. `with([.books], from: Book->where(…))` limits what is loaded |
| A hidden field | `distinct` and grouping by it are refused, and `toSql` shows `[hidden]` |
| Limits | 1,000 groups or distinct values, 200 links in one `sync`, 4 relation conditions inside each other |

## Take rows for one worker

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Order { id: orm.Id, state: string = "new" }
database.migrate([database.tables([Order])])
for n in 0..5 { let made = Order->create({}) }

let mine = Order->where(state: "new")->oldest(.id)->claim(2, state: "packing")
echo mine.length
echo Order->where(state: "new")->count()
```

It prints `2` and `3`.

| `claim(limit, changes)` | |
| --- | --- |
| What it does | Changes up to 100 matching rows and gives them back, in one statement |
| Many callers | No two get the same row. PostgreSQL skips rows that another caller holds, so nobody waits |
| `orderBy` | Says which rows are taken first. The rows come back in no fixed order |
| `where` | Needed. ⚠️ Change a field that it reads, or the next call takes the same rows |
| Read, then decide | For a change that depends on what you read, use `->atomic()` of [kscript/sql](../kscript-sql/README.md#read-decide-and-write-as-one-change). ⚠️ Without it another caller can write between your read and your write, and is overwritten |
| Jobs | For work that needs retries and waits, use [kscript/queue](../kscript-queue/README.md) |

## Search by words

`Book->search(text, [.title, .body])` is for a search box. It works on the table itself, so there is no index to build, fill or clear.

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Book { id: orm.Id, title: string, body: string, pages: int }
database.migrate([database.tables([Book])])
Book->create(title: "Café Cosmos", body: "A diner among the stars", pages: 120)
Book->create(title: "Dune", body: "Frank Herbert", pages: 412)
Book->create(title: "Frank Herbert", body: "Wrote Dune and more", pages: 90)

echo Book->search("cafe cosm", [.title, .body])->rows(10)->map(fn(book) => book.title)
echo Book->search("dune", [.title, .body])->rows(10)->map(fn(book) => book.title)
echo Book->search("herbert", [.title, .body])->where(.pages > 100)->count()

let page = Book->search("", [.title])->orderBy(.pages, desc)->paginate(2, page: "1")
echo page.items->map(fn(book) => book.pages)
```

It prints `[Café Cosmos]`, `[Dune, Frank Herbert]`, `1` and `[412, 120]`.

| Rule | |
| --- | --- |
| Words | A row must hold every word, each in any of the fields |
| Match | Part of a word is enough. Letter case and accents do not count |
| Order | The best match first: a word in an earlier field counts for more. After `orderBy` your order comes first |
| No text | `null`, `""` or only spaces keeps every row |
| With `where` | Both hold, in either order. Every read and write keeps to them |
| Fields | 1 to 8 text fields. A `hidden` field is refused |
| Long input | The first 8 words of the first 512 characters. A word is cut at 64 |
| Speed | The database reads every row that `where` leaves. For many thousands of rows narrow with `where`, or use a search server |

## Relations

```kscript
import "kscript/orm" as orm
import "kscript/database" as database

orm Author { id: orm.Id, name: string, books: orm.HasMany<Book> }
orm Book { id: orm.Id, author_id: Author.Id, title: string, author: orm.BelongsTo<Author>, notes: orm.HasMany<Note>, tags: orm.ManyToMany<Tag> }
orm Note { id: orm.Id, book_id: Book.Id, text: string }
orm Tag { id: orm.Id, name: string, books: orm.ManyToMany<Book> }
database.migrate([database.tables([Author, Book, Note, Tag])])

let ada = Author->create(name: "Ada")
let dune = Book->create(author_id: ada.id, title: "Dune")
Note->create(book_id: dune.id, text: "Sand")
let tag = Tag->create(name: "space")
Book->link(dune.id, .tags, tag.id)

for author in Author->with([.books, .books.notes, .books.tags])->rows(20) {
    for book in author.books->all() => echo "{book.title}: {book.notes->all().length} note, {book.tags->all().length} tag"
}
for book in Book->with([.author])->rows(20) => echo "{book.title} by {book.author->one()?.name}"
```

It prints `Dune: 1 note, 1 tag` and `Dune by Ada`.

| Field | Reads | With |
| --- | --- | --- |
| `books: orm.HasMany<Book>` | The books with this author's ID | `->all()` |
| `profile: orm.HasOne<Profile>` | The one row with this ID | `->one()`, null when there is none |
| `author: orm.BelongsTo<Author>` | The row that `author_id` points to | `->one()` |
| `tags: orm.ManyToMany<Tag>` | Rows linked by a table that KScript makes. `link`, `unlink`, `sync` and `toggle` change the links | `->all()` |

| Rule | |
| --- | --- |
| Only `with` loads | Reading a field never asks the database. A relation you did not name throws `NotLoaded` and is left out of JSON |
| Cost | One query for each relation named, for up to 200 rows together. `.books.notes` is one more, not one for each book |
| All of them | A relation is never cut off. More than 10,000 rows for one owner, or 1 MiB in one read, fails |
| Order and conditions | `with([.books], from: Book->where(.pages > 100)->latest())` says how to read the last word of the path |
| Two fields for one model | Name the one you mean: `orm.HasMany<Letter>(by: .reader_id)` |
| Your own link table | `orm.ManyToMany<Tag>(through: PostTag)`, a model with one `Post.Id` and one `Tag.Id`. You create its rows |
| ⚠️ Who may see it | A relation returns every linked row. Check access in the application |

### Your own table of users

The accounts stay with [kscript/auth](../kscript-auth/README.md). Give your records a user to join by keeping a model of your own, keyed on `user.subject`:

```text
orm Member { id: orm.Id, subject: string(unique), email: email, posts: orm.HasMany<Post> }
orm Post { id: orm.Id, member_id: Member.Id, title: string, member: orm.BelongsTo<Member> }

let me = Member->findBy(subject: user.subject) ?? Member->create(subject: user.subject, email: user.email)
Post->with([.member])->latest()->rows(20)
```

⚠️ The address is a copy. Update it at sign-in when it changed.

## When the other row is deleted

`database.tables` makes a foreign key, with an index, for each field that holds another model's ID.

| Field | Deleting the author |
| --- | --- |
| `author_id: Author.Id` | Refused with `Conflict` while a book has it |
| `author_id: Author.Id(cascade)` | Deletes the books too |
| `author_id: Author.Id?(setNull)` | Keeps the books, with null |

Links of a `ManyToMany` always go with either row.

## The ID of one of several models

`target: Post.Id | Video.Id` holds either. `match` it to use it:

```text
Comment->create(target: {type: "post", id: post.id}, text: "Hi")
Post->with([.comments])->find(3)
```

It is stored in the columns `target_type` and `target_id`. ⚠️ One column cannot point to several tables, so there is no foreign key: deleting a post leaves its comments.

## Route-model binding

| Need | How |
| --- | --- |
| `fn show(book: Book)` in a [routes](../kscript-routes/README.md) handler | Finds the row by the text of the path. A missing row or a malformed key is 404 |
| Return a `Book` as JSON | Write `orm Book(exposed) { … }`. Without it the compiler refuses the handler |
| Page links | Pass the handler's `page: string?` to `paginate` as it is |

## Tables made before 0.1.0-rc.20

`Book->schema(dialect)`, `Book->linkSchema(dialect)` and `orm.model(…)->schema(dialect)` give the same SQL as before. It is built SQL, which [`sql.migration`](../kscript-sql/README.md#written-sql) does not take: make tables with `database.tables([Book])`.

| Old table | Do this |
| --- | --- |
| PostgreSQL, made by `schema` | It does not number its rows, so `create` throws `Unavailable` with code `not_numbered`. Add a migration with [`numberKey("books")`](../kscript-migration/README.md) |
| SQLite, made by `schema` | Nothing. ⚠️ A deleted last row's ID is used again |
| No foreign keys | `addReference` on PostgreSQL. SQLite cannot add one to a column that is there |

| Old call | Now |
| --- | --- |
| `create({id: 7, …}).ok`, `.code`, `.field` | `create(…)` gives the row or throws |
| `find(7).row` | `find(7)` |
| `update(7, {…}).affected`, `delete(7).affected` | `update` gives the row, `delete` a bool |
| `page(20)`, `orm.relatedRows` | `rows(20)`. Gone: a relation has no such limit |
| `orm.model("books", {…})->find(7)` | An `orm Book { … }` block. `orm.model` only has `schema` |

Tested on SQLite and PostgreSQL 17 with `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-NAME.test.kscript` for `everyday`, `where`, `relations`, `many`, `targets`, `tables`, `model`, `plans`, `queries`, `fields`, `search` and `fake`. `python3 -B tests/orm_queries.py KSCRIPT SERVICES` counts the queries.

## MySQL and MariaDB

The same models work on a `mysql://` or `mariadb://` [database](../kscript-sql/README.md#mysql-and-mariadb). Needs `kscript-services` 0.1.0-rc.48. What differs:

- `create`, `update` and `claim` write and then read the row back as one `atomic` change, as neither server returns every row it writes.
- A unique email field ignores letter case by the way its column compares, so every comparison of it does, [by Unicode rules](../kscript-migration/README.md#what-ignorecase-takes-as-equal).
- `ignoreCase` in a condition folds A to Z, as elsewhere.
- An owner of `ownedBy` is compared byte for byte, whatever the collation of the table.
- A sum too large for an `int` throws `Unavailable`, as elsewhere. A `rule` of a field that a deleted row changes or removes is checked by the model and not by the table.
- A statement that changes tables is saved at once: see [what a failed migration leaves](../kscript-sql/README.md#mysql-and-mariadb).

## Made-up records

`Book->fake(20)` saves 20 rows whose values follow the rules of the fields, and gives them back.

| Field | Value |
| --- | --- |
| In `values` | That one, in every row |
| With a default | The default |
| `oneOf`, an enum | One of them |
| Bounds of a number or a text | Inside them |
| `email`, `uuid`, `slug` | A well formed one |
| A link that must be there | A new row of the other model with `orm.BelongsTo`, else a row that is there |
| A link that may be null | Null |
| `pattern`, a list or a map, or a link to one of several models | Null where it may be, else give it in `values` |

⚠️ A type with a check of its own (`fn valid`) and a rule between two fields are not met by chance: give those values.
