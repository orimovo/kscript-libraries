# A person's own settings over the project's (A10, group N2)

| Row | What | Test |
| --- | --- | --- |
| 10-095, 15-068 | Already works with the app folders: read `io.app("config")->readOrNull(..)`, `App->merge(own)` into a typed record. Now in the README of `kscript/io` with a test | `tests/app_folders.py` `personal` |

- `kscript/io` 0.5.1 (README only). Needs KScript 0.17.0 for `io.app`.
- A key the record does not have is ignored. A wrong type, an empty or a broken file is `KS_TYPE`. A link out of the folder is `KS_GRANT`.
- Not checked: a file that another user can write. Windows and Linux (Branch tests).
