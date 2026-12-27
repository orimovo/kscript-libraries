# Test transfer cleanup

The cleanup workflow starts after its trigger completes, once merged to main. Only the cleanup job can delete temporary artifacts. It checks the current attempt, source repository, run, revision and allowlist. Preflight builds are reusable while the same PR head is open. Live deletions have not been tested.

Run the artifact cleanup unit tests and `actionlint`. The read-only selection against Lang run 52155928296 and Libraries run 52155928579 identified 200.68 MiB and 45.50 MiB of disposable transfers respectively. Timing reports and release outputs were excluded.
