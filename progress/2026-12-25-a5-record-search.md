# Search a model's records by words

`Book->search(text, [.title, .body])` in `kscript/orm` (A5: 09-119, 09-120, 09-121, 09-122, 09-124, 09-125).

| Point | How |
| --- | --- |
| SQL | One bound pattern per word: `GLOB` on SQLite, `~` on PostgreSQL. No column is folded, no index or migration |
| Accents and case | A class of letter forms in the pattern, such as `[eèéêëEÈÉÊË]` |
| Order | A score in `ORDER BY`, after `orderBy` and before the key |
| Gate | Inside `matching`, so every read and write keeps to it |

Run: `python3 -B tests/storage.py KSCRIPT SERVICE --entry storage-search.test.kscript` (SQLite, and PostgreSQL with `KSCRIPT_TEST_POSTGRES`).

| Limit | |
| --- | --- |
| Scan | Every row that `where` leaves is read |
| Accents | Latin letters of the table in `accents`. Stored text in decomposed form is matched only in part |
