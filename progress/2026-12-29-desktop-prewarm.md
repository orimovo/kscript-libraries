**29 December.** [Run 52495280378](https://github.com/orimovo/kscript-libraries/actions/runs/52495280378)
started each desktop application worker with its window producer. On Windows x64
the local compiler fallback took 91 seconds within the 223-second release build.
The toolkit restore used a shared key that omitted the platform. The main caches
still have the original platform and job ID, so both jobs now request that prefix.
The shipping target still requires its own exact key. No new cache is written.

The regression failed for both jobs before the fix. Local checks passed with
`python3 -B tests/test_pr_native.py`, `python3 -B tests/test_pr_host.py`,
`python3 -B tests/cut_release.py` and `actionlint .github/workflows/ci-desktop.yml`.
Confirm hosted hits against the prefix printed by rust-cache in the next run.
