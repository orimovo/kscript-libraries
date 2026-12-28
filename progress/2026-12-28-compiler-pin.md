# Verify the compiler before reusable worker checkout

The six compiler-consuming workflows verify the discovery pin before checking
out KScript. They resolve the existing release policy independently and use
the verified commit for both checkout and host artifact names. If upstream
main moved, GitHub must confirm the original pin is the merge base with the
new head. A changed release, an unrelated revision or an API failure stops
that worker. Only a manual test on a non-default branch with an explicit
compiler override and no release options can select a different revision.
GitHub must resolve the override to the same full commit in each worker.

Discovery uploads one 40-byte pin per attempt. Workers accept a single
numeric artifact ID from that upload, download within the same run into a
fresh temporary directory with strict digest checking, then verify the file
and upstream provenance separately. Partial reruns after the one-day
artifact expiry must include discovery again.

Local checks passed with `actionlint`, `git diff --check` and
`python3 -B tests/<suite>.py` for cut_release, test_pr_host, test_pr_native,
compilers and releases (83 tests). The provenance tests mock the GitHub API.
Hosted worker timing and CodeQL results remain to be verified.
