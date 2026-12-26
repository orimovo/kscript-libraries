# `->timeout` on a route (A6, rows 06-069 and 15-094)

| What | Where | Test |
| --- | --- | --- |
| `modifyTimeout`, so a route may say how long it takes | `kscript/routes` 0.6.0-rc.25 | `tests/fixtures/routes/timeout.test.kscript` |
| An upload over 1 MiB has that time once all of it is in | the host | `tests/file_uploads.py` |

- The compiler and the service do the work: orimovo/kscript-lang, branch `feat/a6-long`.
- ⚠️ A compiler without the feature builds `->timeout` and gives no extra time.
