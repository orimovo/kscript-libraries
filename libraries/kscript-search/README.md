# kscript/search

Build a small, in-memory word index from application records. Copy this folder into a project and add `"kscript/search": {"path": "kscript-search"}` under `dependencies` in `kscript.json`.

```kscript
import "kscript/search" as search

let books = search.index()
    ->upsert({id: "b", title: "Dune", body: "Frank Herbert"})
    ->upsert({id: "a", title: "Frank Herbert", body: "Author of Dune"})
let hits = books->query("DUNE", limit: 1)
echo hits.ids // ["b"]
echo hits.total // 2
let remaining = books->forget("b")
echo remaining->query("dune").ids // ["a"]
```

Save as `main.kscript`, run `kscript lock main.kscript` and `kscript run main.kscript --locked`. No host grants are needed.

## Keep the index current

Call `upsert` after a successful save and `forget` after deletion. Retain the returned index. Each update replaces all the document's prior terms while existing snapshots remain intact. Index only permitted fields. Separate access scopes before indexing and authorize the fetched records before display. Treat returned IDs as application data and escape them for the destination.

Queries match **all** distinct words after KScript's lowercase and word splitting. Repeated terms do not increase the score. Each keyword earns two points in the title or one in the body, with the title taking precedence. Hits sort by descending score then ascending ID text. Empty or punctuation-only input gives zero hits. `limit` defaults to 20 (1–100) and `offset` to 0 (0–256). `total` counts all matches before paging.

A snapshot holds at most 256 documents. Each has a nonblank ID of up to 128 characters, a title up to 256 characters and a body up to 4,096 characters. Allow 256 distinct words per document summed across both fields. Queries accept up to 512 characters and 16 distinct terms. Invalid bounds fail a refinement or raise `SearchError`. The index stores word weights per document, so queries check each document without rescanning its original text. Persistence, automatic synchronization, remote drivers, prefix and fuzzy matching are outside this package.

Run `kscript test libraries/kscript-search` and `python3 -B tests/portable.py /path/to/kscript` from the repository root.
