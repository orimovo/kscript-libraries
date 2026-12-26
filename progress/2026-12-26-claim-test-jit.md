# The claim test no longer compiles its queries

26 December 2026. `storage-claim.test.kscript --nested-loops` ran out of the five seconds of a service call (KS_TIMEOUT).

| | |
| --- | --- |
| Cause | `enable_sort=off` gives a sort that is needed a very high cost, so PostgreSQL JIT compiled every ordered query |
| Change | `tests/storage.py` adds `jit=off` to the nested-loop session and checks that a sort is not compiled |
| Unchanged | The planner switches, the claim assertions, the service and its queries |

Run: `python3 -B tests/storage.py KSCRIPT SERVICES --entry storage-claim.test.kscript --nested-loops`, with `KSCRIPT_TEST_POSTGRES` set and `psql` on `PATH`.
