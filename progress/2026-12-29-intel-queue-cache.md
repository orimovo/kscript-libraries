# Read the main dependency cache on Intel queue pushes

The [Intel queue worker](https://github.com/orimovo/kscript-libraries/actions/runs/52546710458/job/162578214443)
installed its verified test executables. Its Rust dependency key still
missed. Clippy took 4m48s and the documentation test build 5m04s.
Main builds these dependencies without debug symbols. The queue requested
debug symbols and could never seed its own cache.

Use the same setting on ordinary Mergify queue pushes. Only main saves
the dependency cache. The separate main-only relay stays main-only.
All three executables, Clippy and documentation tests still run on
real Intel hardware. Neither release settings nor assertions change.

Run `python3 -B tests/test_pr_native.py` from the root. The regression
failed on the old guard. All 27 checks passed after the change.
A queue run must confirm the hit. Changing the signed workflow recipe
requires the next main to rebuild native programs once.
