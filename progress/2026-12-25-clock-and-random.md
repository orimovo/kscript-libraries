# kscript/clock and kscript/random

Every package may read the clock and draw secure random bytes (decided 25 December), so both libraries need no right. They need the kscript-lang change on its branch `feat/time-and-ids`.

| Change | Detail |
| --- | --- |
| [kscript/clock](../libraries/kscript-clock/README.md) | `millis`, `now`, `today`, `isPast`, `isFuture`, `isToday`, `freeze` for tests |
| [kscript/random](../libraries/kscript-random/README.md) | `fraction`, `between`, `uuid`, `uuid7` |
| Tests | `tests/clock.py` (plain script, application file, standalone, no lock or flag), `src/random.test.kscript` |
| Also | `tests/web.py` checks that a program without a socket refuses an `Upgrade` request |

`kscript/clock` shares `kscript/calendar`, so its cases are in `tests/clock.test.kscript`: `tests/library_examples.py` cannot test a package that shares another.

Run: `python3 -B tests/clock.py KSCRIPT` with a compiler of that branch.
