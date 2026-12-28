# Prepare the browser runtime before the host arrives

In job 161620913991 the Ubuntu mirror was still transferring 222 MB of
packages ten minutes into installation. Use the official Playwright
1.62.1 Noble image pinned by its OCI index digest with the same npm version.
The runner mounts Python 3.12 and its standard library read-only. An internal Docker network keeps the browser online without internet access. The old installer remains the fallback
when the image, imports or browser executables are unavailable. A failed
test never triggers fallback. The two required lanes still test three engines
each and branch tests run both modes together.

Check with python3 -B tests/cut_release.py, actionlint, shellcheck and the
hosted browser logs for both VM and standalone. Image timing is unverified.

In run 52268931814 the pinned image loaded but loopback alone made
Chromium and WebKit report an offline client. Use an internal network
with an interface and keep the clock and connectivity assertions intact.
The same run exposed a stale setup in postgres_queries_cannot_write after
operator-only migrations. Assert application setup is refused, then use
an operator fixture connection and a fresh ordinary connection for every
existing query assertion. Verify on the disposable PostgreSQL service.
