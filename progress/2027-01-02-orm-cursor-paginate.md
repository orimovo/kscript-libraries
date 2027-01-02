# Pages by cursor

`->cursorPaginate(20, cursor: text)` of `kscript/orm` gives `items` and `next`. The cursor holds the sort values and key of the last row, so a deleted row moves no page. It is read strictly: bounded in length, of this order only, each value of its column's kind, and only ever a value of the statement. `kscript/orm` 0.1.0-rc.51 (gap row C-32 of kscript-lang).

Decided 2 January 2027: the cursor is readable, and the docs say to sort only by columns the client may know. A sealed cursor waits for a key to seal with.

Checked: `tests/storage.py --entry storage-queries.test.kscript` with SQLite and PostgreSQL, and `tests/library_examples.py`, on Linux.
