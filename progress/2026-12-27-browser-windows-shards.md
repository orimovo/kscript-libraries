# Browser runtimes and Windows packages

Run 52163088701 spent about 62 seconds on each of two consecutive browser passes after setup. Full CI now runs those passes in parallel with Chromium, Firefox and WebKit on both the VM and standalone executable. The branch workflow still runs both passes together.

Windows package workers discover the current list and balance it against 52 timings from the same run. Each verifies its own receipts, including new tests without timing data. Release and main retain the single complete list. On a Preflight miss each benchmark or queue shard builds locally.

Local checks passed with `python3 -B tests/test_package_schedule.py` (four checks including all four simulated workers), `python3 -B tests/cut_release.py` (30 checks) and `actionlint`. Hosted timing and browser execution pending.
