# Test calls in `kscript/test` and `kscript/client` (A16)

| Change | Detail |
| --- | --- |
| `kscript/test` 0.1.6 | `run`, `check`, `output`, `within` |
| `kscript/client` 0.1.0-rc.10 | `reply`, `fake`, `sent` |
| Plan tests | Six `plans.py` files give a command 600 s instead of 120 s (run: 90 s), for a busy Mac |

⚠️ Both libraries need the KScript that has these calls (kscript-lang `feat/a16-test-calls`). With an older one they do not build.

Tried by hand with that build: both READMEs' calls, `client.start`, `postForm`, `requestBytes`, `retry`, and `kscript test libraries/kscript-test`.
