# Service tests on pull requests that touch services

Before this, a pull request ran no service test. A fault showed only in the
merge queue.

- `quick.yml` starts `branch-services.yml` when `tools/service_touched.py` says
  that the pull request changes the service, a provider, a package that needs
  `kscript/service`, the tests, the examples or what builds and runs them. The
  compiler is the gate's. Every test runs, also after one failed.
- Other pull requests start no such job.
- `ci-quick` is as it was. The new job shows on the pull request and does not
  hold it back from the queue, which runs the service tests for every change.
- A test that skips itself now says so as a warning on the run. So does a list
  without Docker. The two provider checks that skip outside Linux are unchanged:
  a change to them needs a new package version.

Checks: `python3 -B tests/test_service_touched.py`, `tests/cut_release.py`,
`tests/test_list.py`, `tests/releases.py`, `tools/releases.py`.
