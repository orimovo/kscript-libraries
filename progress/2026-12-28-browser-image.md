# Prepare the browser runtime before the host arrives

In job 161620913991 the Ubuntu mirror was still transferring 222 MB of
packages ten minutes into installation. Use the official Playwright
1.62.1 Noble image pinned by its OCI index digest with the same npm version.
The runner mounts Python 3.12 and its standard library read-only. A dedicated Docker bridge supplies a default route. The old installer remains the fallback
when the image, imports or browser executables are unavailable. A failed
test never triggers fallback. The two required lanes still test three engines
each and branch tests run both modes together.

Check with python3 -B tests/cut_release.py, actionlint, shellcheck and the
hosted browser logs for both VM and standalone. Image timing is unverified.

In run 52268931814 the pinned image loaded but loopback alone made
Chromium and WebKit report an offline client. We tried an internal network
with an interface and keep the clock and connectivity assertions intact.
The same run exposed a stale setup in postgres_queries_cannot_write after
operator-only migrations. Assert application setup is refused, then use
an operator fixture connection and a fresh ordinary connection for every
existing query assertion. Verify on the disposable PostgreSQL service.

Run 52270133925 showed WebKit still offline on an internal network.
Use a dedicated bridge with outbound access as in the runner installer,
no published ports and no inter-container communication. Check online
state in all three engines before selecting the image. The same run
exposed the second PostgreSQL function fixture in service_reads.rs.
Check denial, create the fixture in test-only operator mode, then reopen
ordinary services. The example requiring a service is now migration:7.
