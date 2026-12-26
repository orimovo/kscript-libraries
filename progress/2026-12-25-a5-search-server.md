# Meilisearch client

`kscript/search-server` 0.1.0-rc.1 (A5: 09-127, 09-128, 15-122).

| Point | How |
| --- | --- |
| Transport | `kscript/client`, so the origin grant and TLS rules apply |
| Command line | No new command: a script with `fill`, `clear`, `status` |
| Key | `hidden string`, revealed only for the `Authorization` header |
| Filter | No quotes around `?`; a text value holds at most 1000 characters, a filter 65536 |
| `forget` | A number or a text key; `null` is refused |

Run: `python3 -B tests/search_server.py KSCRIPT SERVICE` (loopback stand-in), with `--real` also the pinned Meilisearch image.

| Not checked | |
| --- | --- |
| A search key with fewer rights than the master key | |
| Indexes of more than one batch | Batching has no test of its own |
