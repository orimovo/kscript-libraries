# kscript/report: failures and log lines to Sentry, a web address or a file (05-072, 01-078)

| What | Check |
| --- | --- |
| Sentry envelope by DSN, JSON to a web address, at most 100 at once, `start` without waiting | `tests/report.py` against a loopback server |
| Only type, code and message of a caught error; hidden fields left out; bad DSNs refused with `dsn` | `tests/report.test.kscript` |

No new right: the operator lists the host as for any `kscript/client` call. ⚠️ Sends data to another server, so it needs a security read.

Gaps: uncaught failures are not sent (06-074 stays partly); not tried against a real Sentry server.
