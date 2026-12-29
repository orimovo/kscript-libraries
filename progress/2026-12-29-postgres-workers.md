# Isolate PostgreSQL store tests on Linux

[Run 52562028408](https://github.com/orimovo/kscript-libraries/actions/runs/52562028408/job/162632564449)
reported an OIDC step-up test failing as it opened its store. PostgreSQL
reported a timeout on the database-wide citext advisory lock within 2 ms
of that failure. The test and the server did not log a common request ID.

Run OIDC alone in a disposable database, one libtest case at a time. Leave
the identity suite on its own database. A name matching both filters runs
once in identity. Run the jobs and shared-state checks in parallel with
both suites, keeping plain and TLS in order in their existing database.
The Redis lock checks still finish before these workers start. All five
workers must finish successfully. Application locks and deadlines stay
unchanged.

The local release harness listed 185 cases with the previous filter,
142 in identity and 43 in OIDC with the new filters. The names matched
exactly. Jobs and shared state listed 44 cases per transport.
Run these checks with the services test executable from the package directory.

```sh
"$harness" --list identity:: oidc::
"$harness" --list identity::
"$harness" --list oidc:: --skip identity:: --test-threads 1
"$harness" --list jobs:: shared::
```

Locally, `bash -n tools/companions.sh`, `python3 -B tests/cut_release.py`,
`python3 -B tests/test_pr_native.py` and `python3 -B tests/test_signed_native.py`
passed. The scheduling tests use disposable stand-ins. Real database
timings and the live Linux check still need the hosted runner.
