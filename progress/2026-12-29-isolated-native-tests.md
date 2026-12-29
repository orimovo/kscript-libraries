# Main push test harness reuse

[Attempt 2 of the #484 main run](https://github.com/orimovo/kscript-libraries/actions/runs/52516725724/attempts/2)
rebuilt the Linux service and registry test executables in about 62 seconds.
Intel restored a 501 MB cache in 72 seconds, then spent 83 seconds building
desktop tests after Clippy. These are measured step timings before this change.

The Linux x64 test job now checks for the verified merged Preflight test
pair. The desktop test host on Apple Silicon relays the three verified
desktop harnesses to the Intel test job. The native Intel job retains Clippy,
doctests and local Cargo fallback. It keeps a separate dependency cache
without debug symbols for main pushes. The Linux tests still use the same
TLS, Redis, PostgreSQL and MariaDB checks. No release producer, package,
permission, test filter or required job changes. A missing or rejected
bundle causes local compilation. A failed workflow upload still fails CI.

Local checks passed across 136 tests. Run `python3 -B` with each of
`tests/test_pr_native.py`, `tests/test_pr_host.py`, `tests/test_signed_native.py`,
`tests/test_signed_source.py`, `tests/test_package_schedule.py`, `tests/compilers.py`
and `tests/cut_release.py`. The last two use PyYAML. The workflow passed
`actionlint -shellcheck= .github/workflows/libraries.yml`. Full actionlint
reports the same two SC2035 and one SC2001 ShellCheck findings as the base.

Verify that the first main run records fresh signed build receipts, then
compare a matching main run with the baseline. Check every native test and
the producer logs. Hosted timings and the resulting Intel cache size remain
unverified.
