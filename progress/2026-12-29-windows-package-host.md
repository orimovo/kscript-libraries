# One Windows test host per run

In Libraries run 52500266555 four Windows package workers built the same host
for 209, 143, 166 and 150 seconds. The Windows host now checks the compiler pin
and restores an eligible host or builds one. Only a local main build may seed
the longer-lived test cache. A separate one-day artifact supplies the exact
three Windows executables to this run's package workers. Each worker verifies
the compiler pin independently, requires the producer's artifact ID and digest,
and installs only the expected executables. The catalogue, four assignments,
VM and standalone checks, receipts and single-worker custom suite are unchanged.

Run python3 -B on tests/cut_release.py, tests/compilers.py, tests/test_pr_host.py
and tests/test_package_schedule.py. The new one-producer regression failed
before the split. The four suites passed locally (94 tests), as did actionlint.
The reusable workflow needs the shared host cache action in the same change.
Hosted timings and transfer overhead remain to be measured.
