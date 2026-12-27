# Start workers during builds

The service, browser, macOS, Windows, compiler, Intel application and cost workers now prepare after compiler discovery, before their inputs finish building. Scurry checks transfer readiness and the existing download steps fetch the exact named artifacts. Only read-only jobs consume speculative transfers. The catalogue packager still requires the native producers, and the release and merge gates still require every check.

Local checks passed with actionlint and 63 tests across tests/cut_release.py, tests/compilers.py, tests/test_pr_host.py, tests/test_pr_native.py and tests/test_package_schedule.py. Compare hosted job start and wait times with runs 52169368781 and 52170085583. Verify the full command inventory against the current scripts, including the extra service partitions from #317.
