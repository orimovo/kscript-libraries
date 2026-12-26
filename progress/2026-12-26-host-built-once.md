# The host is built once on Linux, and Intel keeps its release crates

26 December 2026. Numbers 5 and 1 of the slow test jobs. No test is dropped.

| Change | Where |
| --- | --- |
| A `host` job builds `kscript` for Linux; `services` (three parts) and `relay` take it, named with the compiler commit | `.github/workflows/libraries.yml` |
| The `libraries` jobs build their own: one per system, and waiting for another job would make them later | |
| The window program on Intel Macs also keeps the crates of its release build (172 were compiled in every run) | |
| `branch.yml` is unchanged: there nothing runs beside a host build, so handing it on would save no time | |

Minutes, from run 51961590619 (main, `fc9ad0e3`):

| Job | Before | Expected | How sure |
| --- | --- | --- | --- |
| services (deaths) | 7.9 | 5.0 | the build step of that run, taken away |
| services (queues) | 8.6 | 5.9 | same |
| services (rest) | 11.7 | 9.0 | same |
| relay | 8.6 | 5.4 | same |
| desktop, macOS Intel | 17.8 | about 11.9 | estimate, unverified 2026-12-26 |

The Intel time shows from the second run on main after this: only main saves a cache.
The GitHub cache of the repository is over 10 GB, so no other system keeps these crates.
