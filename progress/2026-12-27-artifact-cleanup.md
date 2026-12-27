# Test transfer cleanup

The cleanup workflow starts after its trigger completes, once merged to main. Only the cleanup job can delete temporary artifacts. It checks the current attempt, source repository, run, revision and allowlist. Preflight builds are reusable while the same PR head is open. Live deletions have not been tested.

Run `actionlint` here and `python3 -B -m unittest test_cleanup` in Scurry v0.3.0-beta.3. The shared workflow owns the cleanup logic and tests. The read-only selection against Lang run 52155928296 and Libraries run 52155928579 identified 200.68 MiB and 45.50 MiB of disposable transfers respectively. Timing reports and release outputs were excluded.
