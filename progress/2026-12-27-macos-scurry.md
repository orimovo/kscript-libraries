# Native CI critical path

The macOS package list matched all 52 command names from job 161239982337. Four workers share the host compiled with the original release flags. Both the merge and tag gates require the verifier. Intel job 161239860297 spent 428 seconds compiling before testing even after a dependency restore. Keep the guarded timing test on an idle machine. Reuse exact Cargo release targets for tests and for the separate Intel window build.

Local checks passed with actionlint and python3 -B on tests/compilers.py, tests/cut_release.py, tests/test_list.py and tests/builds.py. Compare two manual libraries.yml dispatches at the same revision against original 52142970175. Check both Intel cache outcomes and compare the timing artifact IDs before reporting a speedup. Times below start at the first active job and end at the last required job. The repeat was queued behind the first run. Initial queuing is excluded.

| Dispatch | macOS packages complete | Full CI | Runner minutes |
| --- | ---: | ---: | ---: |
| [Original](https://github.com/orimovo/kscript-libraries/actions/runs/52142970175) | 468 s | 536 s | 135.3 |
| [First Intel cache save](https://github.com/orimovo/kscript-libraries/actions/runs/52151550757) | 320 s | 504 s | 158.3 |
| [Exact cache hits](https://github.com/orimovo/kscript-libraries/actions/runs/52152439382) | 358 s | 501 s | 152.3 |

Both runs at 1332fec matched the original 52 macOS package commands, 81 desktop test names, 371 active companion tests and the same 17 ignored companion tests. Both verified all 109 service assignments. Compare the two Scurry timing artifacts to .scurry/packages.json and .scurry/services.json by ID, and the Intel logs by test name and status. Cargo's window release build took 201 s then 14.55 s. The service test executable still recompiled in 200 s despite the hit. Hosted runner performance varies. These runs preceded the merge of the parallel scheduling changes from #307. The integrated workflow also passed the local scheduling tests in tests/test_package_schedule.py.

## Scurry Preflight

Same-repository PRs build the Linux and macOS test hosts in advance. Check the two installs on a dispatch of the same head, then check a Mergify merge with identical inputs. Compare the aggregate runner time of the PR and the full run with the controls above. A different compiler or source tree must take the local build path. Hosted results are pending.

In run 52153671141 the Linux TLS lock test missed its 50 ms deadline and seven of eight Windows ARM writers saw storage errors. Run those cases separately from other store tests and require exactly one pass before testing the rest. Keep the original deadline on both Redis transports and all eight writers in the Windows race. The root cause on ARM is unconfirmed.

Local checks passed with actionlint, bash -n tools/companions.sh and python3 -B on tests/test_pr_host.py, tests/cut_release.py, tests/test_list.py, tests/test_package_schedule.py, tests/compilers.py and tests/builds.py. The host tests include changed compilers, malformed archives and partial installation.

## Preflight profiles

One PR workflow now prepares ten test hosts (three package builds, six desktop debug builds and one Linux cost build) and thirteen native builds (six window jobs and seven companion jobs). The workflow always uses the head of the PR. A newer push cancels it. The merge queue checks for matching artifacts without waiting. A failed or unfinished Preflight run means CI builds locally. The publisher uses its own main build.

Run the Python checks in the checks job of .github/workflows/quick.yml, tests/compilers.py, actionlint and bash -n on tools/test_windows.sh, tools/window_program.sh and tools/companions.sh. Local discovery matched the same 109 service assignments and 52 macOS package commands. The new tests cover Windows executable names, desktop build-only mode, profile separation, exact native harness selection, failed test propagation and incomplete transfers.

Hosted checks remain pending for all new profiles. Record hits and local fallbacks by platform, compare test names and failures, then sum the runner time of both Preflight and the full gate. Keep the five-minute relay check in main.

Local verification passed all 125 Python cases in the checks job and tests/compilers.py, plus API compatibility, package release checks, shell syntax and actionlint. A local macOS ARM companion build, bundle, install and restored test run passed 371 active cases with the same 17 ignored. Host installation requires exactly kscript for desktop and exactly kscript, kscript-fmt and kscript-css for packages and cost, with .exe on Windows. The compiler's ide feature enables both helper binaries.
