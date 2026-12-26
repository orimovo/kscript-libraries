# Cookie path, SameSite=None and chunked bodies (25 December)

The user allowed both, with strict rules.

| Change | Where |
| --- | --- |
| `path:` and `SameSite.None` on a cookie, `http` 0.3.0-rc.16 | `kscript-http` |
| A plain chunked body is read by the host | kscript-lang; end to end in `tests/http_requests.py` |

For the security reader: `cookieLines`. Checks on macOS arm64: `tests/http_requests.py`, `tests/http_policy.py`.
