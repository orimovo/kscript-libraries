# Preparing Windows desktop tests

In [the Windows x64 application job](https://github.com/orimovo/kscript-libraries/actions/runs/52558647281/job/162622844152),
the toolkit dependency cache was 546 MB. The runner spent 45 seconds
preparing the toolkit and display, including 24 seconds in Clippy. On x64
and ARM64 the MSVC toolkit can be checked while MSYS2 installs Mesa. Both
operations finish successfully before the worker waits for its own executable.

The Windows application workers omit debug symbols for their toolkit
dependencies and tests. They keep debug assertions, Clippy, Cargo unit,
integration and documentation tests, real windows, packaged app checks
and the host's separate Cargo home. The release builds retain their profile
and no application worker publishes binaries. Expect one cold cache fill.

The x64 Rust checks finished 53, 30 and 51 seconds into the final step on
runs 52558647281, 52560166587 and 52562028408. The GUI checks finished at
54, 38 and 51 seconds. Compiling tests before the wait would serialize
work already hidden by the GUI checks on a warm release.

Run `python3.15 -B tests/test_pr_native.py`, `python3.15 -B tests/test_pr_host.py`,
`python3.15 -B tests/test_list.py Windows`, `python3.15 -B tests/cut_release.py`
and `actionlint .github/workflows/ci-desktop.yml`. Local checks passed.
The overlap regression failed on x64 before the change. Hosted Windows
GUI execution, cache size and timings remain to be checked.
