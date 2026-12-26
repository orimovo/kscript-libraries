# Files in a bucket, forms, tries, redirects and cookies

Parity bunch A11. ⚠️ Security: a new provider operation that holds a secret, signs requests and reads XML from a server. An independent reader is needed before this lands.

| Change | Detail |
| --- | --- |
| New [kscript/bucket](../libraries/kscript-bucket/README.md) | S3 API: put, read, list, copy, move, delete, folders, create, signed links, large files both ways |
| `kscript-services` 0.1.0-rc.33 | `buckets` settings, `bucket.*`, `http.add`, `http.drop`, `http.startHeld`, `http.pause` |
| `kscript/client` 0.1.0-rc.9 | `postForm`, `upload`, `retry`, `follow`, cookie jar, `reason`, `get(headers:)` |

| Check | Command |
| --- | --- |
| Bucket, VM and standalone | `python3 -B tests/bucket.py KSCRIPT SERVICE` |
| Forms, tries, redirects, cookies | `python3 -B tests/client_web.py KSCRIPT SERVICE` |
| Long waits and large answers (row 06-060) | `tests/client_waits.py`, `tests/client_files.py` |
| Signatures against the published AWS examples | `cargo test --manifest-path services/Cargo.toml --bin kscript-services bucket` |

| Gap | Detail |
| --- | --- |
| Real servers | S3, RustFS and MinIO are not tried. The tests use a loopback server that checks each signature |
| `AWS_*` variables | Not read: the provider gets no variables from the host |
| Upload speed | Each part of 8 MiB has 4.5 s |
| Linux, Windows | Run on macOS only |

## Repairs after the security read

| Fault | Repair |
| --- | --- |
| A huge `Retry-After` or `Max-Age` stopped the caller with `KS_OVERFLOW` | Long numbers are cut short before they are read |
| `/admin/%2e%2e/public` got the `/admin` cookie | The path check reads `.`, `..` and `%2e` as the request is sent |
| Loose expiry | `Expires` is read as a date, `Max-Age` runs out, a `Max-Age` that is no number is ignored, a cookie without `Path` is for the folder of its address |

Each has a case in `tests/client_web.py` that failed before the repair.

| Found by CI | Repair |
| --- | --- |
| A window program that imports `kscript/client` needed `"service": true` for `kscript/desktop` | `postForm` and `upload` pass their pieces on as data. They passed a function that called the provider, and a window calls the functions of an application (`tests/window.py`) |
