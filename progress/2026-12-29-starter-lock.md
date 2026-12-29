# The starter's lock matches kscript/io 0.5.3

- `libraries/_starter/kscript.lock` still held io 0.5.2 after #434, so publishing main failed. Locked again with the released kscript 0.20.0; only the io entry changed.
- PR checks did not show it: they do not run `tests/web.py`, and the merges went to main without the queue's full run. `tests/catalog.py` now compares the starter lock with the sources, and runs on each PR.
- #444 and #446 change `kscript/io` again: each needs the starter locked again.
