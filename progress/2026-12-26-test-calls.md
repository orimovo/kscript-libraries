# Test calls in `kscript/test` and `kscript/client` (A16)

| Change | Detail |
| --- | --- |
| `kscript/test` 0.1.6 | `run`, `check`, `output`, `within` |
| `kscript/client` 0.1.0-rc.11 | `reply`, `fake`, `sent` |

⚠️ Both libraries need the KScript that has these calls (kscript-lang #453). With an older one they do not build.

`python3 -B tests/test_calls.py KSCRIPT` covers the calls as `docs/testing.md` of kscript-lang writes them, with the refusals. Not covered here: the 60 s limit of `test.run`.

Tried by hand with that build: both READMEs' calls, `client.start`, `postForm`, `requestBytes`, `retry`, and `kscript test libraries/kscript-test`.
