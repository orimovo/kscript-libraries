# kscript/search-server

Search a [Meilisearch](https://www.meilisearch.com/) server: typos forgiven, any number of records. For a site of ordinary size, `Book->search(..)` of [kscript/orm](../kscript-orm/README.md#search-by-words) needs no server.

## Set up

1. Start a server. [kscript/meilisearch](../../providers/kscript-meilisearch/README.md) writes its deployment.
2. `kscript lib add kscript/search-server@rc`, and in `kscript.json` add `"service": true` to `kscript/client` and `kscript/search-server`.
3. Name the server's origin in `kscript-services.json`: `{"origins": ["http://127.0.0.1:7700"]}`.

## Fill and search

`reindex.kscript`, run with `kscript run` when you want the index to match the database:

```kscript
import "kscript/search-server" as searchserver
import "kscript/settings" as settings

settings App { searchUrl: string = "http://127.0.0.1:7700", searchKey: hidden string }

let books = searchserver.index("books", url: App.searchUrl, key: App.searchKey)
books->configure(searchable: ["title", "body"], filterable: ["pages"], sortable: ["pages"])
books->fill([{id: 1, title: "Dune", body: "Frank Herbert", pages: 412}])
echo books->status()
```

In a page:

```kscript
let found = books->find(q, filter: "pages > ?", values: [100], sort: ["pages:desc"], page: page)
for hit in found.hits => echo hit.title
```

## Calls

| Call | Does |
| --- | --- |
| `index(name, url:, key:, primaryKey:, timeout:)` | Names one index. Nothing is sent |
| `find(text, filter:, values:, sort:, limit:, page:)` | `hits`, `total`, `page`, `perPage`, `lastPage`, `hasMore` |
| `put(rows)` | Adds or replaces. Keep it beside each save of a record |
| `forget(id)` | Removes one. Keep it beside each delete |
| `fill(rows)` | Empties the index, then puts these |
| `clear()` | Removes every document |
| `configure(searchable:, filterable:, sortable:)` | Which fields are searched, filtered and sorted |
| `status()` | `documents` and `indexing` |
| `task(id)` | How one change went |

| Rule | |
| --- | --- |
| Changes | `put`, `fill`, `forget`, `clear` and `configure` answer before the work is done. `task(id)` says how it went |
| Filter | The text stands in the program. A visitor's text goes in `values`, one for each `?`, without quotes around it |
| Filter limits | A text value holds at most 1000 characters, the whole filter 65536 |
| ⚠️ Same value | `=` and `IN` ignore letter case, outer spaces and character width: `Ab1` also finds the hits of `ab1` |
| ⚠️ Backslash | A value with a backslash does not match. It never changes the filter |
| Hidden fields | Not sent |
| Who may see a hit | The server has no idea. Filter by an owner's number id, not by a name or a text key, or check each hit again |
| `forget(id)` | A number or a text key of up to 511 characters. `null` is refused |
| Key | Sent to the server only. It is in no error, and `echo books` shows `<hidden>`. Use a search key for pages and keep the master key out |
| Errors | `SearchServerError` with `code` and `status` |
