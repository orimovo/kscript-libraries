# The Other KScript run goes on after a failed test

It stopped at the first failed test, so once one test is red for a known reason, no run showed the faults behind it.

| Part | With `carry_on`, which only `other-kscript.yml` sets |
| --- | --- |
| `tools/test_list.sh` | A failed test is named at the end of the list, which then fails |
| `tools/test_windows.sh` | The same for its five tests |
| `branch.yml` | A step also runs after a failed one |

Branch tests and `libraries.yml` still end at the first failure. The same tests run.

| Still hidden | Why |
| --- | --- |
| What comes after the first failed check inside one test script | A script is one test |
| `tools/companions.sh`, `tools/window_program.sh` and the offline package checks | They do not use the compiler, so `libraries.yml` shows their faults |

A job keeps its time limit, so many slow failures can end it before the last test.

Checks: `python3 -B tests/test_list.py` and `python3 -B tests/compilers.py` on macOS. No run on GitHub has had a failed test yet.
