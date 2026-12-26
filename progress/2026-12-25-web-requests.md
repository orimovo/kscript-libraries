# Web requests: what a handler reads and keeps (25 December)

The library half of kscript-lang #414. It needs that compiler: `kscript/http` 0.3.0-rc.15 is reviewed there.

| Package | Change |
| --- | --- |
| `http` rc.15 | `target()`, `url()`, cookies for one visit with any text, `ETag` and 304, `formLimit`, `Expect: 100-continue` |
| `routes` rc.23 | `back`, `current`, `request.route` |
| `web` rc.26 | Forms hold `formLimit` |
| `query` rc.5 | A URL reads `?draft` and `a=1&` as browsers do. Forms stay strict |
| `crypto` rc.8 | `signLink`, `validLink` |
| `component` rc.16 | Keeps `formLimit` of a press |

## For the reader

- `validLink` in `kscript/crypto`: what is signed, expiry and the separator before `signature=`.
- `receive` in `kscript/http`: `Expect`.
- Cookie values are encoded and decoded in `kscript/http`.

Checks: `tests/http_requests.py`, `tests/signed_links.py`. macOS arm64 only.
