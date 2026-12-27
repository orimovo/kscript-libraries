# Native CI critical path

The macOS package list matched all 52 command names from job 161239982337. Four workers share the host compiled with the original release flags. Both the merge and tag gates require the verifier. Intel job 161239860297 spent 428 seconds compiling before testing even after a dependency restore. Keep the guarded timing test on an idle machine. Reuse exact Cargo release targets for tests and for the separate Intel window build.

Local checks passed with actionlint and python3 -B on tests/compilers.py, tests/cut_release.py, tests/test_list.py and tests/builds.py. Compare two manual libraries.yml dispatches at the same revision against original 52142970175. Check both Intel cache outcomes and compare the timing artifact IDs before reporting a speedup. Hosted results pending.
