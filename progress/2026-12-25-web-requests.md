# Web requests: what a handler reads and keeps (25 December)

The library half of kscript-lang #414. It needs that compiler: `kscript/http` 0.3.0-rc.15 is reviewed there.

| Package | Change |
| --- | --- |
| `http` rc.15 | `target()`, `url()`, cookies for one visit with any text, `ETag` and 304, `formLimit`, `Expect: 100-continue` |
| `routes` rc.23 | `back`, `current`, `request.route` |
| `web` rc.26 | Forms hold `formLimit` |
| `query` rc.5 | A URL reads `?draft` and `a=1&` as browsers do. Forms stay strict |
| `crypto` rc.8 | `signLink`, `validLink` |
| `component` rc.17 | Keeps `formLimit` of a press. rc.16 was published by main in the meantime |

## For the reader

- `validLink` in `kscript/crypto`: what is signed, expiry and the separator before `signature=`.
- `receive` in `kscript/http`: `Expect`.
- Cookie values are encoded and decoded in `kscript/http`.

## After the first read

| Fixed | Check |
| --- | --- |
| `validLink` takes only the separator that `signLink` writes | `tests/signed_links.py` |
| `signLink` refuses `//host`, `/\\host` and a tab or line break | `tests/signed_links.py` |
| A cookie that decodes to a control character stays as sent | `tests/http_requests.py` |
| The texts of one form stay below 896 KB in all | `tests/file_uploads.py` |
| `formLimit` with an `http` before rc.15 is `KS_MANIFEST` (compiler) | `a_session_policy_refuses_an_adapter_that_would_ignore_it` |

Checks: `tests/http_requests.py`, `tests/signed_links.py`, `tests/file_uploads.py`, `tests/http_policy.py`, and two compiler host tests on a candidate catalogue. macOS arm64 only.
