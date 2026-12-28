# Independent service stores in CI

The companion log for job 161597895924 recorded about 60 seconds of PostgreSQL
identity and queue tests, 20 seconds of MariaDB tests and 51 seconds of Redis
queue and session tests in sequence. Run those three groups concurrently after
the PostgreSQL setup and the isolated Redis lock checks. Each group stays
serial, and every worker must finish before PostgreSQL shuts down.

Job 161597965938 ran the same 24 typed scripts on MariaDB and then MySQL.
The two loopback ports now run concurrently. Each server still resets only
its own app database before every script.

Passed local stand-ins with `python3 -B tests/cut_release.py` and
`python3 -B tests/test_pr_native.py`. Ran `shellcheck tools/companions.sh tools/test_servers.sh`.
Real server timings and performance under contention require the hosted run.
