# Native test preparation and concurrent desktop checks

The Ubuntu x64 companion job took 222 seconds in run 52173701120. Preflight now builds its two release test harnesses separately from the Debian programs. The gate still runs each harness, all filtered database and TLS tests, and both Redis transports. Main and releases use Cargo.

On a verified native window hit, Windows and Apple silicon check the toolkit alongside application tests in separate Cargo homes. Application files run alongside window tests on both macOS targets. Fourteen service workers use the live command inventory. The Linux verifier checks receipts from all four native macOS package workers.

Local checks passed with actionlint, bash syntax checks, `python3 -B -m unittest discover -s tests -p 'test_pr_*.py'`, `python3 -B tests/test_package_schedule.py` and `python3 -B tests/test_list.py`. Hosted time and coverage comparison pending.
