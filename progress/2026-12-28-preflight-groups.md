# Group Preflight builds by target

The same PR workflow calls prebuild-package.yml once for each target. There are six independent groups. The 10 host builds and 19 native builds have no dependencies on one another. Intel macOS still cross-compiles on Apple Silicon. Each job checks out the PR head. The caller retains its event, run name, workflow path and cancellation group so the merge queue can still identify the run.

Compared the expanded YAML to 26d4fff. All 29 rows, both timeouts and the checkout, build, cache and upload steps matched after substituting workflow inputs for matrix fields. Local actionlint and 72 Python cases passed. Recheck with python3 -B on tests/test_pr_host.py, tests/test_pr_native.py, tests/cut_release.py and tests/compilers.py. Confirm the grouped Actions view and early artifact reuse in the next hosted PR run.
